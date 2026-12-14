"""Dated public rail timetables. Seat inventory is available on the operator's site."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from urllib.parse import quote, unquote

import httpx
from lxml import etree, html

from openjarvis.core.types import ToolResult

_INDEX = "https://train.asamaru.net"
KORAIL = "https://www.korail.com/ticket/main"
_TRAIN = re.compile(r"기차표|기차|열차|승차권|KTX|SRT|무궁화|새마을", re.I)
_PAIR = re.compile(
    r"(?P<src>[가-힣]{1,10}?)(?:역)?(?:에서|발|→|->|[-–])\s*"
    r"(?P<dst>[가-힣]{1,10}?)(?:역)?(?:까지|으로|행|로(?=\s)|에\s*가는|(?=\s|[?.!]|$))"
)
_HOUR = re.compile(
    r"(?:(오전|오후|저녁|밤|낮|새벽)\s*)?(\d{1,2})\s*시(?:\s*(반|\d{1,2}\s*분))?"
)
_DATE = re.compile(r"(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일")


@dataclass(frozen=True)
class RailQuery:
    origin: str
    destination: str
    day: date
    earliest: time
    latest: time
    service: str
    first: bool
    last: bool


def rail_query(text: str, now: datetime) -> RailQuery | None:
    """Recognize a specific trip. Leave other travel questions to general search."""
    if not _TRAIN.search(text) or re.search(
        r"취소|환불|규정|할인|분실|방법|요금|가격|얼마|예매해|예약해|결제해", text
    ):
        return None
    pair = _PAIR.search(text)
    if not pair:
        return None
    day = now.date()
    month_day = _DATE.search(text)
    iso_day = re.search(r"\b\d{4}-\d{2}-\d{2}\b", text)
    try:
        if month_day:
            year, month, number = month_day.groups()
            day = date(int(year or day.year), int(month), int(number))
        elif iso_day:
            day = date.fromisoformat(iso_day[0])
        elif "모레" in text:
            day += timedelta(days=2)
        elif "내일" in text:
            day += timedelta(days=1)
        elif re.search(
            r"주말|요일|이번\s*주|다음|어제|지난|글피|\d+\s*일\s*(?:후|뒤)", text
        ):
            return None
    except ValueError:
        return None
    first = "첫차" in text
    last = "막차" in text
    if first and last:
        return None
    earliest = (
        now.time().replace(tzinfo=None)
        if day == now.date() and not (first or last)
        else time.min
    )
    latest = time.max
    hour = _HOUR.search(text)
    if hour:
        period, raw_hour, raw_minute = hour.groups()
        h = int(raw_hour)
        if period in {"오후", "저녁", "밤", "낮"} and h < 12:
            h += 12
        elif period in {"오전", "새벽"} and h == 12:
            h = 0
        minute = (
            30 if raw_minute == "반" else int(re.sub(r"\D", "", raw_minute or "") or 0)
        )
        if h > 23 or minute > 59:
            return None
        if re.search(r"이전|전까지", text[hour.end() :]):
            latest = time(h, minute)
        else:
            earliest = max(earliest, time(h, minute))
    else:
        for expression, lower, upper in (
            ("오전|아침", 6, 12),
            ("오후", 12, 18),
            ("저녁", 18, 22),
            ("밤", 20, 24),
            ("새벽", 0, 6),
        ):
            if re.search(expression, text):
                earliest = max(earliest, time(lower))
                latest = time(upper - 1, 59, 59)
                break
    service = re.search(r"KTX|SRT|무궁화|새마을|ITX", text, re.I)
    return RailQuery(
        pair["src"],
        pair["dst"],
        day,
        earliest,
        latest,
        service[0].upper() if service else "",
        first,
        last,
    )


def _station_slugs(source: str) -> dict[str, str]:
    stations = {}
    for href in html.fromstring(source).xpath(
        "//a[starts-with(@href, '/열차역/')]/@href"
    ):
        slug = unquote(href).strip("/").split("/")[-1]
        if re.fullmatch(r"[\w가-힣()-]+(?:-[\w가-힣()-]+)+", slug):
            name = slug.split("-")[0].removesuffix("역")
            stations[name] = slug
    return stations


def timetable_rows(source: str, trip: RailQuery):
    rows = []
    for row in html.fromstring(source).xpath("//tr[td[@class='departure']]"):

        def cell(name):
            return " ".join(row.xpath(f"normalize-space(td[@class='{name}'])").split())

        try:
            dep = datetime.fromisoformat(cell("departure"))
            arr = datetime.fromisoformat(cell("arrival"))
        except ValueError:
            continue
        service = cell("train")
        if (
            dep.date() != trip.day
            or not trip.earliest <= dep.time() <= trip.latest
            or (trip.service and trip.service not in service.upper())
        ):
            continue
        rows.append((dep, arr, service))
    return sorted(set(rows))


def public_timetable(trip: RailQuery) -> ToolResult | None:
    try:
        with httpx.Client(
            timeout=6, headers={"User-Agent": "OpenJarvis/1.0"}
        ) as client:
            index = client.get(_INDEX + "/")
            index.raise_for_status()
            stations = _station_slugs(index.text)
            if trip.origin not in stations or trip.destination not in stations:
                return None
            path = (
                f"/시간표/{stations[trip.origin]}/출발/"
                f"{stations[trip.destination]}/도착/"
            )
            url = _INDEX + quote(path)
            response = client.get(url)
            response.raise_for_status()
        rows = timetable_rows(response.text, trip)
    except (httpx.HTTPError, etree.ParserError, ValueError):
        return None
    direction = (
        f"{trip.day.month}월 {trip.day.day}일 {trip.origin}역에서 "
        f"{trip.destination}역으로 가는 열차"
    )
    if rows:
        lines = [direction + "의 공개 운행 시간표입니다."]
        selected = rows[-1:] if trip.last else rows[:1] if trip.first else rows[:3]
        for dep, arr, train in selected:
            arrival = f"{'다음 날 ' if arr.date() > dep.date() else ''}{arr:%H:%M}"
            lines.append(f"• {train}호  {dep:%H:%M} 출발 → {arrival} 도착")
    else:
        lines = [
            direction
            + " 중 요청하신 시간대의 운행편을 공개 시간표에서 확인하지 못했습니다."
        ]
    lines.append("실시간 잔여석은 코레일 승차권 조회에서 확인할 수 있습니다.")
    return ToolResult(
        tool_name="web_search",
        success=True,
        content="\n".join(lines),
        metadata={
            "engine": "public_rail_timetable",
            "source_urls": [url, KORAIL],
            "source_labels": ["열차 운행 시간표", "코레일 승차권 조회"],
        },
    )
