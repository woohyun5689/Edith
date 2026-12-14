import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

pytest.importorskip("fastapi")
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.server import media_routes


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(media_routes.router)
    return TestClient(app)


def search_page(items):
    primary = {
        "sectionListRenderer": {
            "contents": [{"itemSectionRenderer": {"contents": items}}]
        }
    }
    data = {
        "contents": {"twoColumnSearchResultsRenderer": {"primaryContents": primary}}
    }
    return "<script>var ytInitialData = " + json.dumps(data) + ";</script>"


def serve_page(monkeypatch, body):
    def get(url, *, params, timeout):
        assert url == "https://www.youtube.com/results"
        assert params["search_query"] == "밤편지"
        return httpx.Response(200, text=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(media_routes.httpx, "get", get)


def test_returns_ranked_videos_skipping_ads_duplicates_and_premieres(
    client, monkeypatch
):
    video = {
        "videoId": "BzYnNdJhZQw",
        "title": {"runs": [{"text": "밤"}, {"text": "편지"}]},
    }
    items = [
        {"adSlotRenderer": {"videoRenderer": video}},
        {"videoRenderer": {**video, "videoId": "M7lc1UVf-VE", "upcomingEventData": {}}},
        {"videoRenderer": {**video, "videoId": "../invalid"}},
        {"videoRenderer": {**video, "ownerText": {"simpleText": "아이유"}}},
        {"videoRenderer": video},
    ]
    serve_page(monkeypatch, search_page(items))
    res = client.get("/v1/media/youtube/search", params={"q": "밤편지"})
    assert res.status_code == 200
    assert res.json() == [
        {"id": video["videoId"], "title": "밤편지", "channel": "아이유"}
    ]


def test_empty_results_are_distinct_from_an_unavailable_search(client, monkeypatch):
    serve_page(monkeypatch, search_page([{"backgroundPromoRenderer": {}}]))
    assert client.get("/v1/media/youtube/search", params={"q": "밤편지"}).json() == []
    serve_page(monkeypatch, "<html></html>")
    assert (
        client.get("/v1/media/youtube/search", params={"q": "밤편지"}).status_code
        == 502
    )
    assert client.get("/v1/media/youtube/search", params={"q": "  "}).status_code == 422


def test_search_page_returns_all_results_and_follows_continuation(client, monkeypatch):
    def video(number, channel="예시 채널"):
        return {"videoRenderer": {
            "videoId": f"{number:011}",
            "title": {"simpleText": f"영상 {number}"},
            "ownerText": {"simpleText": channel},
        }}

    cursor = {"continuationItemRenderer": {"continuationEndpoint": {
        "continuationCommand": {"token": "next-page-token"},
    }}}
    config = {"INNERTUBE_CONTEXT": {"client": {"clientName": "WEB", "clientVersion": "2.1"}}}
    first_page = (
        f"<script>ytcfg.set({json.dumps(config)});</script>"
        + search_page([*(video(index) for index in range(7)), cursor])
    )
    monkeypatch.setattr(media_routes, "_page", lambda path, **params: first_page)

    def post(url, *, params, json, timeout):
        assert url == "https://www.youtube.com/youtubei/v1/search"
        assert json["continuation"] == "next-page-token"
        assert json["context"]["client"]["clientVersion"] == "2.1"
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "onResponseReceivedCommands": [{
                "appendContinuationItemsAction": {"continuationItems": [
                    {"itemSectionRenderer": {"contents": [video(7), video(8, "다른 채널")]}},
                ]},
            }],
        })

    monkeypatch.setattr(media_routes.httpx, "post", post)
    first = client.get("/v1/media/youtube/search-page", params={"q": "예시 채널"}).json()
    assert len(first["videos"]) == 7 and first["next_cursor"]
    second = client.get("/v1/media/youtube/search-page", params={
        "q": "예시  채널", "after": first["next_cursor"],
    })
    assert second.status_code == 200
    assert [video["id"] for video in second.json()["videos"]] == ["00000000007"]
    assert second.json()["next_cursor"] is None
    wrong_query = client.get("/v1/media/youtube/search-page", params={
        "q": "다른 채널", "after": first["next_cursor"],
    })
    assert wrong_query.status_code == 422


def test_named_music_prefers_the_credited_performer(client, monkeypatch):
    unrelated = {"videoId": "unrelated01", "title": {"simpleText": "다른 사람의 싱크룸"}}
    credited = {"videoId": "performer01", "title": {"simpleText": "[커버] 예시 - 노래 제목"}}
    monkeypatch.setattr(
        media_routes, "_page", lambda path, **params: search_page([
            {"videoRenderer": unrelated}, {"videoRenderer": credited},
        ])
    )
    res = client.get("/v1/media/youtube/search", params={"q": "예시 노래"})
    assert res.status_code == 200
    assert [video["id"] for video in res.json()] == ["performer01"]


@pytest.mark.parametrize(
    ("status", "body", "expected", "attempts"),
    [
        (200, 'var ytInitialData = {"responseContext":{}};', 200, 2),
        (503, "", 200, 2),
        (429, "", 502, 1),
    ],
)
def test_retry_only_transient_public_pages(
    client, monkeypatch, status, body, expected, attempts
):
    reads = []

    def get(url, *, params, timeout):
        reads.append(params)
        response, text = (status, body) if len(reads) == 1 else (200, search_page([]))
        return httpx.Response(response, text=text, request=httpx.Request("GET", url))

    monkeypatch.setattr(media_routes.httpx, "get", get)
    result = client.get("/v1/media/youtube/search", params={"q": "예시"})
    assert result.status_code == expected
    assert len(reads) == attempts


def channel_result(cid, handle, name="예시", verified=False):
    return {
        "channelRenderer": {
            "channelId": cid,
            "title": {"simpleText": name},
            "navigationEndpoint": {
                "browseEndpoint": {"canonicalBaseUrl": "/" + handle}
            },
            "ownerBadges": [
                {"metadataBadgeRenderer": {"style": "BADGE_STYLE_TYPE_VERIFIED"}}
            ]
            if verified
            else [],
        }
    }


def test_latest_uses_named_channels_own_newest_public_upload(client, monkeypatch):
    cid = "UC" + "A" * 22
    channels = [
        channel_result("UC" + "B" * 22, "@fan"),
        channel_result(cid, "@artist", verified=True),
    ]

    def card(vid, title, badge=""):
        return {
            "richItemRenderer": {
                "content": {
                    "lockupViewModel": {
                        "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
                        "contentId": vid,
                        "metadata": {
                            "lockupMetadataViewModel": {
                                "title": {"content": title},
                                "metadata": {
                                    "contentMetadataViewModel": {
                                        "metadataRows": [
                                            {
                                                "badges": [
                                                    {
                                                        "badgeViewModel": {
                                                            "badgeStyle": badge
                                                        }
                                                    }
                                                ]
                                            }
                                        ],
                                    }
                                },
                            }
                        },
                    }
                }
            }
        }

    def fetch(path, **params):
        if path == "results":
            assert params == {"search_query": "예시", "sp": "EgIQAg=="}
            return search_page(channels)
        assert path == f"channel/{cid}/videos" and params["sort"] == "dd"
        tab = {
            "selected": True,
            "endpoint": {
                "commandMetadata": {"webCommandMetadata": {"url": "/@artist/videos"}}
            },
            "content": {
                "richGridRenderer": {
                    "contents": [
                        card("aaaaaaaaaaa", "회원 우선", "BADGE_MEMBERS_ONLY"),
                        card("bbbbbbbbbbb", "방금 올라온 것"),
                        card("ccccccccccc", "이전 영상"),
                    ]
                }
            },
        }
        page = {
            "metadata": {"channelMetadataRenderer": {"externalId": cid}},
            "contents": {
                "twoColumnBrowseResultsRenderer": {"tabs": [{"tabRenderer": tab}]}
            },
        }
        return "var ytInitialData = " + json.dumps(page) + ";"

    monkeypatch.setattr(media_routes, "_page", fetch)
    rows = client.get("/v1/media/youtube/latest", params={"q": "예시"}).json()
    assert [(row["title"], row["channel"]) for row in rows] == [
        ("방금 올라온 것", "예시"),
        ("이전 영상", "예시"),
    ]
    monkeypatch.setattr(media_routes, "_publication_times", lambda cid: {
        "bbbbbbbbbbb": datetime.fromisoformat("2026-12-10T00:00:00+09:00"),
        "ccccccccccc": datetime.fromisoformat("2026-12-09T00:00:00+09:00"),
    })
    date_range = {
        "q": "예시",
        "published_from": "2026-12-08T15:00:00Z",
        "published_before": "2026-12-09T15:00:00Z",
    }
    dated = client.get("/v1/media/youtube/latest", params=date_range)
    assert dated.status_code == 200
    assert [row["id"] for row in dated.json()] == ["ccccccccccc"]
    mixed = client.get("/v1/media/youtube/latest", params={**date_range, "age": 1})
    assert mixed.status_code == 422


def test_ambiguous_display_name_accepts_a_topic_without_requiring_a_handle(
    client, monkeypatch
):
    channels = [
        channel_result("UC" + "A" * 22, "@one"),
        channel_result("UC" + "B" * 22, "@two"),
    ]
    monkeypatch.setattr(
        media_routes, "_page", lambda path, **params: search_page(channels)
    )
    res = client.get("/v1/media/youtube/latest", params={"q": "예시"})
    assert res.status_code == 409 and "영상 제목이나 주제" in res.json()["detail"]
    assert "@" not in res.json()["detail"]
    assert media_routes._resolve_channel("@two")[0] == "UC" + "B" * 22
    assert (
        client.get("/v1/media/youtube/latest", params={"q": "예시 팬클럽"}).status_code
        == 409
    )


def test_display_name_and_topic_identify_the_uploader_from_video_results(monkeypatch):
    main, other = "UC" + "A" * 22, "UC" + "B" * 22
    channels = [channel_result(main, "@unrelated"), channel_result(other, "@other")]

    def video(vid, name, cid, title):
        return {
            "videoRenderer": {
                "videoId": vid,
                "title": {"simpleText": title},
                "ownerText": {
                    "runs": [
                        {
                            "text": name,
                            "navigationEndpoint": {"browseEndpoint": {"browseId": cid}},
                        }
                    ]
                },
            }
        }

    videos = [
        video("0" * 11, "팬 채널", other, "예시의 공포게임"),
        video("1" * 11, "예시", main, "공포게임 하이라이트"),
        video("2" * 11, "예시", main, "근황 이야기"),
    ]
    sent = []

    def fetch(path, **params):
        assert path == "results"
        sent.append(params["search_query"])
        return search_page(channels if params["sp"] == "EgIQAg==" else videos)

    monkeypatch.setattr(media_routes, "_page", fetch)
    assert media_routes._resolve_channel("예시") == (main, "예시")
    assert media_routes._resolve_channel("예시 공포게임") == (main, "예시")
    assert sent == ["예시", "예시", "예시 공포게임", "예시 공포게임"]
    videos.append(video("3" * 11, "예시", other, "공포게임 모음"))
    with pytest.raises(media_routes.HTTPException) as error:
        media_routes._resolve_channel("예시 공포게임")
    assert error.value.status_code == 409


@pytest.mark.parametrize(
    "query, channel, start, stop",
    [
        ("아무탈 영상 보여주는데 1시간전에 올라온걸로", "아무탈", 3600, 7200),
        ("아무탈이 한 시간 전에 올린", "아무탈", 3600, 7200),
        ("두 시간 전에 올라온 아무탈", "아무탈", 7200, 10800),
        ("한 시간 전에 아무탈이 올린", "아무탈", 3600, 7200),
        ("@amutal 채널에서 최근 한 시간 이내에 업로드된", "@amutal", 0, 3600),
        ("아무탈 채널 영상 중에서 한 시간 전 걸로", "아무탈", 3600, 7200),
        ("왈도쿤 4일 전 영상 틀어봐", "왈도쿤", 4 * 86400, 5 * 86400),
        ("푸른 숲 4일전", "푸른 숲", 4 * 86400, 5 * 86400),
        ("숲 소리 사일 전 영상 들어봐", "숲 소리", 4 * 86400, 5 * 86400),
        ("푸른 숲 십사 일 전 클립", "푸른 숲", 14 * 86400, 15 * 86400),
        ("푸른 숲 삼십 분 이내 영상", "푸른 숲", 0, 30 * 60),
        ("푸른 숲 나흘 전의 동영상으로", "푸른 숲", 4 * 86400, 5 * 86400),
        ("푸른 숲 최근 두 시간 이내 영상", "푸른 숲", 0, 7200),
    ],
)
def test_desktop_upload_phrasing(query, channel, start, stop):
    request = media_routes.parse_timed_upload(query)
    assert (request.channel, request.start, request.stop) == (channel, start, stop)


def test_time_window_uses_publication_not_duration_or_title():
    for text in (
        "아무탈 1시간짜리",
        "내가 4일 전에 봤던 영상",
        "우주 4일 전쟁 영상",
        "예시 사오일 전 영상",
    ):
        assert media_routes.parse_timed_upload(text) is None
    request = media_routes.parse_timed_upload("아무탈 1시간 전에 올린")
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    for seconds, expected in [(3599, False), (3600, True), (7199, True), (7200, False)]:
        assert request.matches(now - timedelta(seconds=seconds), [], now) is expected
    assert request.matches(None, ["조회수 1만회", "1시간 전"], now)
    assert not request.matches(None, ["1일 전"], now)
    assert not request.matches(None, [], now)


def test_timed_search_filters_channel_before_limiting_and_never_substitutes(
    client, monkeypatch
):
    cid = "UC" + "A" * 22
    channel_card = {
        "lockupViewModel": {
            "contentType": "LOCKUP_CONTENT_TYPE_CHANNEL",
            "contentId": cid,
            "metadata": {"lockupMetadataViewModel": {"title": {"content": "아무탈"}}},
            "contentImage": {
                "decoratedAvatarViewModel": {
                    "rendererContext": {
                        "commandContext": {
                            "onTap": {
                                "innertubeCommand": {
                                    "browseEndpoint": {
                                        "browseId": cid,
                                        "canonicalBaseUrl": "/@amutal",
                                    }
                                }
                            }
                        }
                    }
                }
            },
        }
    }
    stamp = (datetime.now(timezone.utc) - timedelta(minutes=83)).isoformat()
    feed = f"""<feed xmlns="http://www.w3.org/2005/Atom"
        xmlns:yt="http://www.youtube.com/xml/schemas/2015">
        <entry><yt:channelId>{cid}</yt:channelId><yt:videoId>targetvideo</yt:videoId>
        <published>{stamp}</published></entry></feed>"""
    cards = []
    for i in range(6):
        video = {
            "videoId": f"{i:011}",
            "title": {"simpleText": "1시간 전이라는 제목"},
            "publishedTimeText": {"simpleText": "5분 전"},
        }
        cards.append({"richItemRenderer": {"content": {"videoRenderer": video}}})
    cards.append(
        {
            "richItemRenderer": {
                "content": {
                    "videoRenderer": {
                        "videoId": "targetvideo",
                        "title": {"simpleText": "요청한 영상"},
                    }
                }
            }
        }
    )
    cards.append(
        {
            "richItemRenderer": {
                "content": {
                    "lockupViewModel": {
                        "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
                        "contentId": "roundedtime",
                        "metadata": {
                            "lockupMetadataViewModel": {
                                "title": {"content": "시간 표시가 있는 영상"},
                                "metadata": {
                                    "contentMetadataViewModel": {
                                        "metadataRows": [
                                            {
                                                "metadataParts": [
                                                    {"text": {"content": "1시간 전"}}
                                                ]
                                            }
                                        ]
                                    }
                                },
                            }
                        },
                    }
                }
            }
        }
    )
    tab = {
        "selected": True,
        "endpoint": {
            "commandMetadata": {"webCommandMetadata": {"url": "/@amutal/videos"}}
        },
        "content": {"richGridRenderer": {"contents": cards}},
    }
    page = {
        "metadata": {"channelMetadataRenderer": {"externalId": cid}},
        "contents": {
            "twoColumnBrowseResultsRenderer": {"tabs": [{"tabRenderer": tab}]}
        },
    }

    def fetch(path, **params):
        if path == "results":
            assert params["search_query"] == "아무탈" and params["sp"] == "EgIQAg=="
            return search_page([channel_card])
        if path == "feeds/videos.xml":
            assert params["channel_id"] == cid
            return feed
        assert path == f"channel/{cid}/videos"
        return "var ytInitialData = " + json.dumps(page)

    monkeypatch.setattr(media_routes, "_page", fetch)
    result = client.get(
        "/v1/media/youtube/search",
        params={"q": "아무탈 영상 보여주는데 1시간전에 올라온걸로"},
    )
    assert [row["id"] for row in result.json()] == ["targetvideo", "roundedtime"]
    timed_page = client.get(
        "/v1/media/youtube/search-page",
        params={"q": "아무탈 영상 보여주는데 1시간전에 올라온걸로"},
    ).json()
    assert timed_page == {"videos": result.json(), "next_cursor": None, "reusable": False}
    structured = {"q": "아무탈", "age": 1, "unit": "hours", "window": "ago"}
    assert (
        client.get("/v1/media/youtube/latest", params=structured).json()
        == result.json()
    )
    outside = client.get("/v1/media/youtube/latest", params={**structured, "age": 2})
    assert outside.status_code == 404
    partial = client.get("/v1/media/youtube/latest", params={"q": "아무탈", "age": 1})
    assert partial.status_code == 422
    missing = client.get(
        "/v1/media/youtube/search", params={"q": "아무탈 두 시간 전에 올라온"}
    )
    assert missing.status_code == 404 and "2시간 전" in missing.json()["detail"]
