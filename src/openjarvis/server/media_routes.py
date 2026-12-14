"""Video search for the secondary display. Playback stays in YouTube's player."""

from __future__ import annotations

import json
import re
import unicodedata
from base64 import b64decode, urlsafe_b64encode
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import islice
from typing import Annotated, Literal
from urllib.parse import unquote
from xml.etree import ElementTree

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, Field

router = APIRouter(prefix="/v1/media")


class YouTubeVideo(BaseModel):
    id: str
    title: str
    channel: str


class YouTubeSearchPage(BaseModel):
    videos: list[YouTubeVideo]
    next_cursor: str | None = None
    reusable: bool = True


class _SearchCursor(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    token: str = Field(min_length=1, max_length=4096)
    version: str = Field(pattern=r"^[\d.]+$", max_length=32)
    exact_channel: bool = False


_COUNT = {
    "한": 1,
    "두": 2,
    "세": 3,
    "네": 4,
    "다섯": 5,
    "여섯": 6,
    "일곱": 7,
    "여덟": 8,
    "아홉": 9,
    "열": 10,
}
_DIGITS = "일이삼사오육칠팔구"
_DIGIT_VALUES = {digit: value for value, digit in enumerate(_DIGITS, 1)}
_SPOKEN_NUMBER = re.compile(
    rf"(?:([{_DIGITS}]?)천)?(?:([{_DIGITS}]?)백)?(?:([{_DIGITS}]?)십)?([{_DIGITS}])?"
)
_DAYS = {
    "하루": 1,
    "이틀": 2,
    "사흘": 3,
    "나흘": 4,
    "닷새": 5,
    "엿새": 6,
    "이레": 7,
    "여드레": 8,
    "아흐레": 9,
    "열흘": 10,
}
_SECONDS = {
    "초": 1,
    "분": 60,
    "시간": 3600,
    "일": 86400,
    "주": 604800,
    "second": 1,
    "minute": 60,
    "hour": 3600,
    "day": 86400,
    "week": 604800,
}
_UPLOAD_TIME = re.compile(
    rf"(?:최근\s*|지난\s*)?(?:(?P<count>\d+|{'|'.join(_COUNT)}|"
    rf"(?<![가-힣])[{_DIGITS}십백천]+)\s*(?P<unit>분|시간|일)"
    rf"|(?P<day>{'|'.join(_DAYS)}))\s*"
    r"(?P<when>전|이내|안|내)(?:에|의)?\s*"
    r"(?:(?P<actor>[@\w. -]+?)(?:이|가|에서)\s+)?"
    r"(?:새로\s*)?(?P<verb>올라\s*온|올린|업로드\s*(?:된|한)|게시\s*(?:된|한)"
    r"|(?=(?:동?영상|비디오|쇼츠|클립|방송|편|거|것|걸)(?:으로|로|을|를|만)?"
    r"(?:\s|[.,!?。！？]|$)|[.!?。！？]*$))"
)
_CARD_TIME = re.compile(
    r"(\d+)\s*(초|분|시간|일|주|seconds?|minutes?|hours?|days?|weeks?)\s*(?:전|ago)",
    re.I,
)


@dataclass(frozen=True)
class _TimedUpload:
    channel: str
    label: str
    start: int
    stop: int

    def matches(
        self, published: datetime | None, labels: list[str], now: datetime
    ) -> bool:
        if published is not None:
            return self.start <= (now - published).total_seconds() < self.stop
        # A rounded card label is sufficient only if its entire interval fits.
        for label in labels:
            if label.strip() in ("방금", "방금 전", "just now"):
                return self.start == 0 and self.stop >= 60
            if match := _CARD_TIME.fullmatch(label.strip()):
                unit = _SECONDS[match[2].lower().removesuffix("s")]
                lower = int(match[1]) * unit
                return self.start <= lower and lower + unit <= self.stop
        return False


@dataclass(frozen=True)
class _CalendarUpload:
    start: datetime
    stop: datetime
    label: str = "요청한 날짜"

    def matches(
        self, published: datetime | None, _labels: list[str], _now: datetime
    ) -> bool:
        return published is not None and self.start <= published < self.stop


def youtube_upload_time(query: str) -> tuple[re.Match, int, str, str] | None:
    match = _UPLOAD_TIME.search(query)
    if not match:
        return None
    window = "ago" if match["when"] == "전" else "within"
    if match["day"]:
        return match, _DAYS[match["day"]], "days", window
    count = match["count"]
    if count.isdecimal():
        number = int(count)
    elif count in _COUNT:
        number = _COUNT[count]
    else:
        # Transcription can spell the quantity as 사일 or 십사 일.
        spoken = _SPOKEN_NUMBER.fullmatch(count)
        if not spoken:
            return None
        number = sum(
            _DIGIT_VALUES.get(digit, 1) * scale
            for digit, scale in zip(spoken.groups(), (1000, 100, 10, 1), strict=True)
            if digit is not None
        )
    unit = {"분": "minutes", "시간": "hours", "일": "days"}[match["unit"]]
    return match, number, unit, window


def parse_timed_upload(query: str) -> _TimedUpload | None:
    timing = youtube_upload_time(query)
    if not timing:
        return None
    match, number, _, window = timing
    label_unit = match["unit"] or "일"
    unit = _SECONDS[label_unit]
    within = window == "within"
    before = query[: match.start()].strip(" ,.，")
    before = re.sub(
        r"(?:좀\s*)?(?:보여|틀어|들려|재생\s*해)\s*"
        r"(?:주는데(?:요)?|주되|줘요?|주세요)$",
        "",
        before,
    ).strip()
    before = re.sub(
        r"(?:^|\s)(?:동?영상|비디오)(?:을|를)?(?:\s*중(?:에서|에)?)?$", "", before
    )
    if not before.startswith("@") and match["verb"].replace(" ", "") in (
        "올린",
        "업로드한",
        "게시한",
    ):
        before = re.sub(r"[이가]$", "", before)
    after = query[match.end() :].strip(" ,.，!?。！？")
    after = re.sub(
        r"(?:^|\s)(?:틀어|들어|보여|재생\s*해)(?:\s*(?:봐|줘요?|주세요|줄래요?))?$",
        "",
        after,
    ).strip()
    after = re.sub(r"^(?:걸로|거로|것으로|거|것|걸)(?:\s+|$)", "", after)
    parts = (before.strip(), (match["actor"] or "").strip(), after.strip())
    channel = " ".join(part for part in parts if part)
    channel = re.sub(
        r"(?:^|\s)(?:동?영상|비디오|쇼츠|클립|방송)(?:으로|로|을|를|만)?$", "", channel
    ).strip()
    channel = re.sub(r"\s*(?:채널(?:에서|의|에)?|에서|의)$", "", channel).strip()
    label = f"{number}{label_unit} {'이내' if within else '전'}"
    return _TimedUpload(
        channel,
        label,
        0 if within else number * unit,
        (number if within else number + 1) * unit,
    )


def _publication_times(cid: str) -> dict[str, datetime]:
    # The channel's public Atom feed gives exact times for recent uploads.
    atom = "{http://www.w3.org/2005/Atom}"
    yt = "{http://www.youtube.com/xml/schemas/2015}"
    try:
        feed = ElementTree.fromstring(_page("feeds/videos.xml", channel_id=cid))
    except (httpx.HTTPError, ElementTree.ParseError):
        return {}
    times = {}
    for entry in feed.findall(atom + "entry"):
        if entry.findtext(yt + "channelId") != cid:
            continue
        vid = entry.findtext(yt + "videoId")
        try:
            stamp = entry.findtext(atom + "published") or ""
            published = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            continue
        if vid and published.tzinfo is not None:
            times[vid] = published
    return times


def _text(field: dict) -> str:
    return field.get("simpleText") or "".join(
        run.get("text", "") for run in field.get("runs", [])
    )


def _initial_data(page: str) -> dict:
    marker = re.search(r"\bvar\s+ytInitialData\s*=\s*", page)
    if not marker:
        raise ValueError("Missing YouTube page data")
    data, _ = json.JSONDecoder().raw_decode(page, marker.end())
    return data


def _page_payload(path: str, **params: str) -> tuple[dict, str]:
    # YouTube occasionally returns only the response envelope for a public page.
    # Retry that read once. Preserve service errors, rate limits and notices.
    try:
        page = _page(path, **params)
        data = _initial_data(page)
    except (httpx.TimeoutException, httpx.NetworkError):
        pass
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in (502, 503, 504):
            raise
    else:
        if data.keys() - {"responseContext", "trackingParams"}:
            return data, page
    page = _page(path, **params)
    return _initial_data(page), page


def _page_data(path: str, **params: str) -> dict:
    return _page_payload(path, **params)[0]


def _section_items(sections: Iterable[dict]):
    for section in sections:
        yield from section.get("itemSectionRenderer", {}).get("contents", [section])


def _primary_results(data: dict):
    primary = data["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]
    return _section_items(primary["sectionListRenderer"]["contents"])


def _ranked_videos(items: Iterable[dict]):
    # Only inspect primary video results, excluding ads, shelves and recommendations.
    seen = set()
    for item in items:
        video = item.get("videoRenderer", {})
        video_id = video.get("videoId", "")
        title = _text(video.get("title", {})).strip()
        if (
            not title
            or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id)
            or video_id in seen
            or "upcomingEventData" in video
        ):
            continue
        seen.add(video_id)
        byline = video.get("ownerText") or video.get("longBylineText") or {}
        yield (
            YouTubeVideo(id=video_id, title=title, channel=_text(byline)),
            byline.get("runs", []),
            _verified(video.get("ownerBadges", [])),
        )


def _search_results(
    items: Iterable[dict], query: str, limit: int | None = 5
) -> list[YouTubeVideo]:
    music = re.fullmatch(r"(.+)\s+(?:노래|음악)", query)
    scan_limit = max(limit, 15) if music and limit is not None else limit
    videos = [video for video, _, _ in islice(_ranked_videos(items), scan_limit)]
    if music:
        # A performer credit is stronger evidence than appearing in a collaboration.
        artist = _channel_key(music[1])
        matching = []
        for video in videos:
            title = re.sub(r"^(?:\s*\[[^\]]+\]\s*)+", "", video.title)
            credit = re.split(r"\s+[-–—|:]\s+", title, maxsplit=1)
            if artist == _channel_key(video.channel) or (
                len(credit) == 2 and artist == _channel_key(credit[0])
            ):
                matching.append(video)
        if matching:
            return matching[:limit]
    return videos[:limit]


def _web_client_version(page: str) -> str | None:
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\bytcfg\.set\(\s*(?=\{)", page):
        try:
            config, _ = decoder.raw_decode(page, match.end())
        except ValueError:
            continue
        client = config.get("INNERTUBE_CONTEXT", {}).get("client", {})
        version = client.get("clientVersion")
        if client.get("clientName") == "WEB" and isinstance(version, str):
            return version
    return None


def _continuation_token(items: Iterable[dict]) -> str | None:
    for item in items:
        endpoint = item.get("continuationItemRenderer", {}).get(
            "continuationEndpoint", {}
        )
        token = endpoint.get("continuationCommand", {}).get("token")
        if isinstance(token, str) and token:
            return token
    return None


def _continued_search(cursor: _SearchCursor) -> list[dict]:
    response = httpx.post(
        "https://www.youtube.com/youtubei/v1/search",
        params={"prettyPrint": "false"},
        json={
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": cursor.version,
                    "hl": "ko",
                    "gl": "KR",
                }
            },
            "continuation": cursor.token,
        },
        timeout=8,
    )
    if response.status_code in (400, 404, 410):
        raise HTTPException(410, "검색이 만료되어 다음 페이지를 다시 찾아야 해요.")
    response.raise_for_status()
    data = response.json()
    sections = []
    found = False
    for key in (
        "onResponseReceivedCommands",
        "onResponseReceivedActions",
        "onResponseReceivedEndpoints",
    ):
        for command in data.get(key, []):
            for action in ("appendContinuationItemsAction", "reloadContinuationItemsCommand"):
                if action in command:
                    found = True
                    sections.extend(command[action].get("continuationItems", []))
    if not found:
        raise ValueError("Missing YouTube continuation results")
    return list(_section_items(sections))


def _page(path: str, **params: str) -> str:
    response = httpx.get(
        "https://www.youtube.com/" + path,
        params={**params, "hl": "ko", "gl": "KR"},
        timeout=8,
    )
    response.raise_for_status()
    return response.text


def _channel_key(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def _search_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _verified(badges: list) -> bool:
    return any(
        b.get("metadataBadgeRenderer", {}).get("style")
        in ("BADGE_STYLE_TYPE_VERIFIED", "BADGE_STYLE_TYPE_VERIFIED_ARTIST")
        for b in badges
    )


def _channel_result(item: dict) -> tuple[str, str, str, bool]:
    channel = item.get("channelRenderer")
    if channel:
        endpoint = channel.get("navigationEndpoint", {}).get("browseEndpoint", {})
        return (
            channel.get("channelId", ""),
            _text(channel.get("title", {})).strip(),
            endpoint.get("canonicalBaseUrl", ""),
            _verified(channel.get("ownerBadges", [])),
        )

    card = item.get("lockupViewModel", {})
    if card.get("contentType") != "LOCKUP_CONTENT_TYPE_CHANNEL":
        return "", "", "", False
    avatar = card.get("contentImage", {}).get("decoratedAvatarViewModel", {})
    context = avatar.get("rendererContext") or card.get("rendererContext", {})
    command = (
        context.get("commandContext", {}).get("onTap", {}).get("innertubeCommand", {})
    )
    endpoint = command.get("browseEndpoint", {})
    path = endpoint.get("canonicalBaseUrl") or (
        command.get("commandMetadata", {}).get("webCommandMetadata", {}).get("url", "")
    )
    info = card.get("metadata", {}).get("lockupMetadataViewModel", {})
    return (
        endpoint.get("browseId") or card.get("contentId", ""),
        info.get("title", {}).get("content", "").strip(),
        path,
        False,
    )


def _video_owner(query: str, candidates: dict[str, str]) -> tuple[str, str] | None:
    """Corroborate a display name using actual uploaders on the video results page."""
    data = _page_data("results", search_query=query, sp="EgIQAQ==")
    owners: dict[str, str] = {}
    evidence: dict[str, set[str]] = {}
    verified = set()
    with_topic = set()
    words = unicodedata.normalize("NFKC", query).casefold().split()
    for video, byline, is_verified in _ranked_videos(_primary_results(data)):
        for run in byline:
            cid = (
                run.get("navigationEndpoint", {})
                .get("browseEndpoint", {})
                .get("browseId", "")
            )
            name = run.get("text", "").strip()
            if not name or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", cid):
                continue
            if candidates and cid not in candidates:
                continue
            # A topic supplied alongside an ambiguous name must occur in the video
            # title. A mention of the creator in someone else's title is insufficient.
            key = _channel_key(name)
            matched = next(
                (i for i in range(1, len(words) + 1) if "".join(words[:i]) == key), None
            )
            if matched is None:
                continue
            topic = words[matched:]
            title = _channel_key(video.title)
            if any(word not in title for word in topic):
                continue
            owners[cid] = name
            evidence.setdefault(cid, set()).add(video.id)
            if topic:
                with_topic.add(cid)
            if is_verified:
                verified.add(cid)
    if len(verified) == 1:
        cid = next(iter(verified))
    elif len(owners) == 1:
        cid = next(iter(owners))
        if cid not in with_topic and len(evidence[cid]) < 2:
            return None
    else:
        return None
    return cid, owners[cid]


def _resolve_channel(query: str) -> tuple[str, str]:
    matches = {}
    verified = {}
    key = _channel_key(query)
    by_handle = key.startswith("@")
    for item in _primary_results(
        _page_data("results", search_query=query, sp="EgIQAg==")
    ):
        cid, name, path, is_verified = _channel_result(item)
        if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", cid):
            continue
        handle = unquote(path).removeprefix("/")
        if key == _channel_key(handle if by_handle else name):
            matches[cid] = name
            if is_verified:
                verified[cid] = name
    if len(matches) > 1 and len(verified) == 1 and not by_handle:
        matches = verified
    if len(matches) == 1:
        return next(iter(matches.items()))
    if not by_handle:
        try:
            owner = _video_owner(query, matches)
        except (httpx.HTTPError, ValueError, KeyError):
            if not matches:
                raise
            owner = None
        if owner:
            return owner
    if matches:
        raise HTTPException(
            409,
            f"‘{query}’ 이름의 채널이 여러 개예요. "
            "이름과 함께 영상 제목이나 주제를 말씀해 주세요.",
        )
    raise HTTPException(
        409,
        f"‘{query}’로 채널을 확인하지 못했어요. 유튜브에 보이는 이름을 말씀해 주세요.",
    )


def _public_uploads(
    data: dict, cid: str, name: str, requested: _TimedUpload | _CalendarUpload | None = None
) -> list[YouTubeVideo]:
    metadata = data["metadata"]["channelMetadataRenderer"]
    if metadata.get("externalId") != cid:
        raise ValueError("Channel mismatch")
    tabs = data["contents"]["twoColumnBrowseResultsRenderer"]["tabs"]
    for entry in tabs:
        tab = entry.get("tabRenderer", {})
        path = (
            tab.get("endpoint", {})
            .get("commandMetadata", {})
            .get("webCommandMetadata", {})
            .get("url", "")
        )
        if tab.get("selected") and path.rstrip("/").endswith("/videos"):
            break
    else:
        return []
    grid = tab.get("content", {}).get("richGridRenderer", {})
    times = _publication_times(cid) if requested else {}
    now = datetime.now(timezone.utc)
    videos = []
    for row in grid.get("contents", []):
        card = row.get("richItemRenderer", {}).get("content", {})
        lockup = card.get("lockupViewModel", {})
        if lockup:
            if lockup.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO":
                continue
            info = lockup.get("metadata", {}).get("lockupMetadataViewModel", {})
            vid = lockup.get("contentId", "")
            title = info.get("title", {}).get("content", "")
            meta_rows = (
                info.get("metadata", {})
                .get("contentMetadataViewModel", {})
                .get("metadataRows", [])
            )
            labels = [
                part.get("text", {}).get("content", "")
                for group in meta_rows
                for part in group.get("metadataParts", [])
            ]
            badges = [
                b.get("badgeViewModel", {}).get("badgeStyle", "")
                for group in meta_rows
                for b in group.get("badges", [])
            ]
            overlays = (
                lockup.get("contentImage", {})
                .get("thumbnailViewModel", {})
                .get("overlays", [])
            )
            if "BADGE_MEMBERS_ONLY" in badges or any(
                "thumbnailOverlayTimeStatusRenderer" in overlay
                and overlay["thumbnailOverlayTimeStatusRenderer"].get("style")
                in ("UPCOMING", "LIVE")
                for overlay in overlays
            ):
                continue
            # Upcoming and live cards use a different thumbnail badge from a recording.
            if any(
                b.get("thumbnailBadgeViewModel", {}).get("badgeStyle")
                in (
                    "THUMBNAIL_OVERLAY_BADGE_STYLE_UPCOMING",
                    "THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE",
                )
                for o in overlays
                for b in o.get("thumbnailBottomOverlayViewModel", {}).get("badges", [])
            ):
                continue
        else:
            video = card.get("videoRenderer", {})
            if "upcomingEventData" in video or any(
                b.get("metadataBadgeRenderer", {}).get("style")
                in ("BADGE_STYLE_TYPE_MEMBERS_ONLY", "BADGE_STYLE_TYPE_LIVE_NOW")
                for b in video.get("badges", [])
            ):
                continue
            vid = video.get("videoId", "")
            title = _text(video.get("title", {}))
            labels = [_text(video.get("publishedTimeText", {}))]
        if requested and not requested.matches(times.get(vid), labels, now):
            continue
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) and title:
            videos.append(YouTubeVideo(id=vid, title=title, channel=name))
            if len(videos) == 5:
                break
    return videos


def _channel_uploads(
    channel: str, requested: _TimedUpload | _CalendarUpload | None = None
) -> list[YouTubeVideo]:
    if not channel:
        raise HTTPException(422, "어느 채널의 영상인지 이름을 알려 주세요.")
    cid, name = _resolve_channel(channel)
    videos = _public_uploads(
        _page_data(f"channel/{cid}/videos", view="0", sort="dd", flow="grid"),
        cid,
        name,
        requested,
    )
    if requested and not videos:
        raise HTTPException(
            404,
            f"‘{name}’ 채널의 최근 공개 영상에서 "
            f"‘{requested.label}’에 해당하는 영상을 찾지 못했어요.",
        )
    return videos


@router.get("/youtube/search")
def search_youtube(q: str = Query(min_length=1, max_length=200)) -> list[YouTubeVideo]:
    query = q.strip()
    if not query:
        raise HTTPException(422, "영상 제목을 입력해 주세요.")
    try:
        if requested := parse_timed_upload(query):
            return _channel_uploads(requested.channel, requested)
        return _search_results(
            _primary_results(_page_data("results", search_query=query, sp="EgIQAQ==")), query
        )
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(
            502, "유튜브 검색에 연결하지 못했어요. 다시 시도해 주세요."
        ) from exc


@router.get("/youtube/search-page")
def search_youtube_page(
    q: str = Query(min_length=1, max_length=200),
    after: Annotated[str | None, Query(min_length=1, max_length=8192)] = None,
) -> YouTubeSearchPage:
    query = q.strip()
    if not query:
        raise HTTPException(422, "영상 제목을 입력해 주세요.")
    cursor = None
    if after:
        try:
            cursor = _SearchCursor.model_validate_json(
                b64decode(after, altchars=b"-_", validate=True)
            )
            if _search_key(cursor.query) != _search_key(query):
                raise ValueError("Search query mismatch")
        except ValueError as exc:
            raise HTTPException(422, "다음 검색 페이지 정보가 올바르지 않아요.") from exc
    try:
        if cursor:
            items = _continued_search(cursor)
            version = cursor.version
        else:
            if requested := parse_timed_upload(query):
                return YouTubeSearchPage(
                    videos=_channel_uploads(requested.channel, requested), reusable=False
                )
            data, page = _page_payload("results", search_query=query, sp="EgIQAQ==")
            items = list(_primary_results(data))
            version = _web_client_version(page)
        videos = _search_results(items, query, limit=None)
        channel_key = _channel_key(query)
        exact_channel = cursor.exact_channel if cursor else len(videos) > 1 and all(
            _channel_key(video.channel) == channel_key for video in videos
        )
        if exact_channel:
            videos = [video for video in videos if _channel_key(video.channel) == channel_key]
        token = _continuation_token(items)
        next_cursor = None
        if version and token and (not cursor or token != cursor.token):
            next_page = _SearchCursor(
                query=query, token=token, version=version, exact_channel=exact_channel
            )
            next_cursor = urlsafe_b64encode(next_page.model_dump_json().encode()).decode()
        return YouTubeSearchPage(videos=videos, next_cursor=next_cursor)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(502, "유튜브 검색 결과를 불러오지 못했어요.") from exc


@router.get("/youtube/latest")
def latest_youtube(
    q: str = Query(min_length=1, max_length=200),
    age: Annotated[int | None, Query(ge=1, le=10000)] = None,
    unit: Literal["minutes", "hours", "days"] | None = None,
    window: Literal["ago", "within"] | None = None,
    published_from: AwareDatetime | None = None,
    published_before: AwareDatetime | None = None,
) -> list[YouTubeVideo]:
    if not q.strip() or len(q) > 200:
        raise HTTPException(422, "유튜브에 보이는 채널 이름을 입력해 주세요.")
    try:
        has_age = age is not None or unit is not None or window is not None
        if published_from is not None or published_before is not None:
            if (
                published_from is None
                or published_before is None
                or published_from >= published_before
                or has_age
            ):
                raise HTTPException(422, "업로드 날짜의 시작과 끝을 확인해 주세요.")
            return _channel_uploads(q.strip(), _CalendarUpload(published_from, published_before))
        if has_age:
            if age is None or unit is None or window is None:
                raise HTTPException(422, "업로드 시점의 수치와 단위, 범위가 필요해요.")
            label = {"minutes": "분", "hours": "시간", "days": "일"}[unit]
            span = _SECONDS[label]
            within = window == "within"
            requested = _TimedUpload(
                q.strip(),
                f"{age}{label} {'이내' if within else '전'}",
                0 if within else age * span,
                (age if within else age + 1) * span,
            )
            return _channel_uploads(requested.channel, requested)
        if requested := parse_timed_upload(q):
            return _channel_uploads(requested.channel, requested)
        return _channel_uploads(q.strip())
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise HTTPException(
            502, "이 채널의 최신 영상을 확인하지 못했어요. 다시 시도해 주세요."
        ) from exc


if __name__ == "__main__":
    import sys

    try:
        result = {"videos": [v.model_dump() for v in latest_youtube(sys.argv[1])]}
    except HTTPException as error:
        result = {"error": error.detail}
    print(json.dumps(result, ensure_ascii=True))
