"""Public search feeds and readable excerpts for the desktop's web search."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx
from lxml import etree, html

from openjarvis.core.types import ToolResult

KST = timezone(timedelta(hours=9))
_HEADERS = {
    "User-Agent": "OpenJarvis/1.0",
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.5",
}


def _rss_items(url: str, params: dict[str, str]):
    response = httpx.get(url, params=params, headers=_HEADERS, timeout=6)
    response.raise_for_status()
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    return etree.fromstring(response.content, parser=parser).findall("./channel/item")


def web_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return bool(
            parsed.scheme in {"https", "http"}
            and parsed.hostname
            and not re.search(r"[\s<>]", value)
            and parsed.username is None
        )
    except (ValueError, TypeError):
        return False


def bing_rss(query: str, limit: int) -> tuple[str, list[str]]:
    """An independent keyless fallback when localized metasearch returns nothing."""
    items = _rss_items(
        "https://www.bing.com/search",
        {"q": query, "format": "rss", "setlang": "ko", "mkt": "ko-KR"},
    )
    blocks, urls = [], []
    for item in items:
        url = item.findtext("link") or ""
        if web_url(url) and url not in urls:
            urls.append(url)
            blocks.append(
                f"### {item.findtext('title')}\nSource: {url}\n"
                f"Summary: {item.findtext('description') or ''}"
            )
        if len(urls) == limit:
            break
    return "\n\n---\n\n".join(blocks), urls


@dataclass(frozen=True)
class NewsHeadline:
    title: str
    publisher: str
    published: datetime
    url: str


def headline_items(
    topic: str,
    start: date,
    end: date,
    limit: int,
    *,
    section_feed: tuple[str, str] | None = None,
) -> list[NewsHeadline] | None:
    """Read Korean headlines from RSS. None means no feed could be reached."""
    feeds: list[tuple[str, dict[str, str], str]] = []
    if section_feed is not None:
        url, publisher = section_feed
        feeds.append((url, {}, publisher))
    else:
        end_exclusive = end + timedelta(days=1)
        locale = {"hl": "ko", "gl": "KR", "ceid": "KR:ko"}
        if not topic:
            feeds.append(("https://news.google.com/rss", locale, ""))
        query = f"{topic or '대한민국'} after:{start} before:{end_exclusive}"
        feeds.append(("https://news.google.com/rss/search", {**locale, "q": query}, ""))
        if not topic:
            feeds.append(("https://www.yna.co.kr/rss/news.xml", {}, "연합뉴스"))
    rows: list[NewsHeadline] = []
    titles = set()
    links = set()
    connected = False
    for url, params, feed_publisher in feeds:
        try:
            items = _rss_items(url, params)
        except (httpx.HTTPError, etree.XMLSyntaxError, ValueError):
            continue
        connected = True
        for item in items:
            try:
                stamp = parsedate_to_datetime(
                    item.findtext("pubDate") or ""
                ).astimezone(KST)
            except (TypeError, ValueError, OverflowError):
                continue
            link = item.findtext("link") or ""
            title = " ".join((item.findtext("title") or "").split())
            if not (
                start <= stamp.date() <= end
                and web_url(link)
                and title
                and link not in links
            ):
                continue
            publisher = item.findtext("source") or feed_publisher
            if publisher:
                title = title.removesuffix(" - " + publisher)
            if not title or title in titles:
                continue
            titles.add(title)
            links.add(link)
            rows.append(NewsHeadline(title, publisher, stamp, link))
            if len(rows) == limit:
                return rows
    return rows if connected else None


def news_headlines(topic: str, start: date, end: date, limit: int) -> ToolResult:
    """Return Korean news headlines with publishers and publication times."""
    rows, urls, labels = [], [], []
    for index, item in enumerate(headline_items(topic, start, end, limit) or [], 1):
        credit = f"{item.publisher}, " if item.publisher else ""
        rows.append(f"{index}. {item.title} ({credit}{item.published:%m월 %d일 %H:%M})")
        urls.append(item.url)
        labels.append(f"{index}번 기사 · {item.publisher}" if item.publisher else f"{index}번 기사")
    if rows:
        content = "한국 시간 기준으로 발행된 기사입니다.\n" + "\n".join(rows)
    else:
        period = str(start) if start == end else f"{start} ~ {end}"
        content = (
            f"조회한 뉴스 피드에서 {period}(한국 시간)에 발행된 기사를 "
            "확인하지 못했습니다."
        )
    return ToolResult(
        tool_name="web_search",
        success=True,
        content=content,
        metadata={
            "engine": "news_rss",
            "source_urls": urls,
            "source_labels": labels,
            "num_results": len(rows),
        },
    )


def page_passages(source: str, focus: str, limit: int) -> str:
    """Read the main text, retaining nearby context for matching terms and headings."""
    try:
        doc = html.fromstring(source)
    except (etree.ParserError, ValueError):
        return ""
    for node in doc.xpath(
        "//script|//style|//nav|//footer|//header|//aside|//noscript|//form"
    ):
        node.drop_tree()
    main = doc.xpath("//main|//article|//*[@role='main']")
    root = main[0] if main else doc
    for node in root.xpath(
        ".//p|.//li|.//dt|.//dd|.//tr|.//h1|.//h2|.//h3|.//div|.//br"
    ):
        node.tail = "\n" + (node.tail or "")
    lines = [
        " ".join(s.split())
        for s in etree.tostring(root, method="text", encoding="unicode").splitlines()
    ]
    lines = [s[:1200] for s in lines if len(s) > 1]
    title = " ".join(doc.xpath("string(//title)").split())
    if title:
        lines.insert(0, title)
    if not lines:
        return ""
    words = {w.casefold() for w in re.findall(r"[\w.+-]{2,}", focus)}
    if re.search(r"관람|운영|영업|마감|몇\s*시|문을", focus):
        words.update(("시간", "휴관", "운영", "평일", "요일", "입장"))
    if re.search(r"버전|version|release", focus, re.I):
        words.update(("stable", "latest", "release", "버전", "안정"))

    def rank(i):
        line = lines[i].casefold()
        points = sum(1 for w in words if w in line)
        if (
            "stable" in words
            and re.search(r"\b\d+\.\d+\.\d+\b", line)
            and len(line) < 90
        ):
            points += 3
        return points

    chosen = set(range(min(len(lines), 3)))
    if focus:
        for i in sorted(range(len(lines)), key=rank, reverse=True):
            if not rank(i) or len(chosen) >= 45:
                break
            chosen.update(range(max(0, i - 1), min(len(lines), i + 4)))
    if len(chosen) <= 3:
        return "\n".join(lines)[:limit]
    return "\n".join(lines[i] for i in sorted(chosen))[:limit]
