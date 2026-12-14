"""Korea Airports Corporation's public domestic schedule form."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import httpx

from openjarvis.core.types import ToolResult
from openjarvis.tools.public_web import web_url

SCHEDULE = "https://www.airport.co.kr/gimhae/cms/frCon/index.do?MENU_ID=120"
_FORM = "https://www.airport.co.kr/gimhae/ajaxf/frFlightSchSvc/getFilghtSchDomestic.do"
_AIRPORTS = {
    "GMP": "서울/김포",
    "PUS": "부산/김해",
    "CJU": "제주",
    "CJJ": "청주",
    "TAE": "대구",
    "MWX": "무안",
    "YNY": "양양",
    "KWJ": "광주",
    "USN": "울산",
    "RSU": "여수",
    "KPO": "포항/경주",
    "HIN": "사천",
    "KUV": "군산",
    "WJU": "횡성/원주",
}
_CODES = {name: k for k, names in _AIRPORTS.items() for name in [k, *names.split("/")]}
_AIRPORT = "(?:" + "|".join(_CODES) + r")(?:국제)?(?:공항)?"
_ROUTE = re.compile(
    rf"(?P<src>{_AIRPORT})\s*(?:에서|출발\s*[,→]|발|→|->|-)\s*(?P<dst>{_AIRPORT})", re.I
)
_TOPIC = re.compile(r"비행기\s*표|항공권|항공편|비행기\s*(?:시간표|스케줄)")
_LOOKUP = re.compile(r"알아|찾아|조회|검색|알려|보여|시간표|스케줄|있어|있나|몇\s*시")
_EXCLUDE = re.compile(
    r"수하물|수화물|환불|취소|규정|정책|연착|결항|왕복|경유|예매해|결제해|예약해"
)
_DATE = re.compile(
    r"(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일|\d{4}-\d{2}-\d{2}|오늘|내일|모레"
)
_SHORT_FOLLOW = re.compile(
    r"(?:그럼|그러면|날짜는)?[\s,]*(?:오늘|내일|모레|[\d\s년월일-]+)(?:이야|인데|이요|이에요|로|은|는|도|요|걸로|갈게|출발)?[\s.!?？]*"
)


@dataclass(frozen=True)
class FlightQuery:
    origin: str = ""
    destination: str = ""
    day: date | None = None

    def clarification(self) -> str:
        if not self.origin or not self.destination:
            return (
                "어디에서 어디로 가세요? 출발 날짜도 알려주세요."
                if self.day is None
                else "어디에서 어디로 가는 항공편을 찾으세요?"
            )
        if self.day is None:
            origin, dest = _airport_name(self.origin), _airport_name(self.destination)
            return f"{origin}에서 {dest}으로 가는 편은 어느 날짜로 찾아볼까요?"
        return ""


def _airport_name(code: str) -> str:
    if code == "KPO":
        return "포항경주공항"
    return _AIRPORTS[code].split("/")[-1] + "공항"


def flight_query(text: str, history, today: date) -> FlightQuery | None:
    """Carry trip details only across adjacent, related user turns."""
    trip = None
    turns = [m.content for m in history if m.role == "user" and m.content]
    for turn in [*turns[-4:], text]:
        route = _ROUTE.search(turn)
        starts = _TOPIC.search(turn) and (
            _LOOKUP.search(turn) or _TOPIC.fullmatch(turn.strip(" ?.!"))
        )
        follow = trip and (
            (
                route
                and route.start() < 6
                and not re.search(r"날씨|기차|버스|숙소|택시|열차|배편", turn)
            )
            or _SHORT_FOLLOW.fullmatch(turn.strip())
            or re.fullmatch(r"(?:비행기인데\s*)?그\s*정도\s*걸린다고[?？. ]*", turn)
        )
        if not (starts or follow) or _EXCLUDE.search(turn):
            trip = None
            continue
        # Unrecognized destinations or time windows belong to general search.
        if (not route and re.search(r"에서|가는|행\s|도착|출발지", turn)) or re.search(
            r"오전|오후|저녁|새벽|\d\s*시|주말|요일|다음\s*주|지난|글피|\d+\s*일\s*(?:후|뒤)",
            turn,
        ):
            trip = None
            continue
        previous = trip or FlightQuery()
        origin, destination = previous.origin, previous.destination
        if route:
            origin, destination = (
                _CODES[re.sub(r"(?:국제)?공항$", "", item).upper()]
                for item in route.groups()
            )
        day = previous.day
        if stamp := _DATE.search(turn):
            value = stamp[0]
            try:
                if value in ("오늘", "내일", "모레"):
                    day = today + timedelta(days=("오늘", "내일", "모레").index(value))
                elif "-" in value:
                    day = date.fromisoformat(value)
                else:
                    day = date(
                        int(stamp[1] or today.year), int(stamp[2]), int(stamp[3])
                    )
            except ValueError:
                trip = None
                continue
        trip = FlightQuery(origin, destination, day)
    return trip


def domestic_schedule(
    origin: str, destination: str, day: date, now: datetime
) -> ToolResult:
    meta = {
        "engine": "kac_domestic_schedule",
        "source_urls": [SCHEDULE],
        "source_labels": ["한국공항공사 국내선 운항스케줄"],
    }
    if origin not in _AIRPORTS or destination not in _AIRPORTS:
        return ToolResult(
            tool_name="web_search",
            success=False,
            content="국내선 공항을 확인할 수 없어요.",
        )
    route = f"{_airport_name(origin)} → {_airport_name(destination)}"
    heading = f"{day.month}월 {day.day}일 {route}"
    try:
        response = httpx.post(
            _FORM,
            data={
                "pSelType": "sel",
                "pFindDate": day.isoformat(),
                "pAirport": origin,
                "pAirline": destination,
                "pIotype": "OUT",
                "pAgent": "",
                "pFightNum": "",
            },
            timeout=8,
        )
        response.raise_for_status()
        rows = response.json()["data"]["outList"]
        if not isinstance(rows, list):
            raise ValueError("Unexpected schedule response")
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return ToolResult(
            tool_name="web_search",
            success=True,
            metadata=meta,
            content=f"{heading} 항공편의 공항공사 시간표를 지금 확인할 수 없어요.",
        )

    weekday = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")[day.weekday()]
    flights = {}
    for row in rows:
        try:
            if (
                row["DOMESTIC_START_CITY"] != origin
                or row["DOMESTIC_ARRIVAL_CITY"] != destination
                or row["DOMESTIC_" + weekday] != "Y"
                or not row["DOMESTIC_STDT"]
                <= day.strftime("%Y.%m.%d")
                <= row["DOMESTIC_EDDT"]
            ):
                continue
            dep, arr = (
                datetime.strptime(row[k], "%H%M")
                for k in ("DOMESTIC_START_TIME", "DOMESTIC_ARRIVAL_TIME")
            )
            if day == now.date() and dep.time() < now.time().replace(tzinfo=None):
                continue
            minutes = int((arr - dep).seconds // 60)
            key = (
                dep.strftime("%H:%M"),
                arr.strftime("%H:%M"),
                row["DOMESTIC_NUM"],
                minutes,
            )
            flights[key] = (row.get("AIRLINE_KOREAN"), row.get("AIRLINE_HOMEPAGE_URL"))
        except (KeyError, TypeError, ValueError):
            continue
    if flights:
        lines = [f"{heading} 예정편입니다."]
        for key in sorted(flights)[:3]:
            dep, arr, number, minutes = key
            duration = (f"{minutes // 60}시간 " if minutes >= 60 else "") + (
                f"{minutes % 60}분" if minutes % 60 else ""
            )
            lines.append(f"• {number}  {dep} 출발 → {arr} 도착 ({duration.strip()})")
            airline, url = flights[key]
            if (
                airline
                and isinstance(url, str)
                and web_url(url)
                and url not in meta["source_urls"]
                and len(meta["source_urls"]) < 3
            ):
                meta["source_urls"].append(url)
                meta["source_labels"].append(f"{airline} 공식 홈페이지")
        lines.append("운임과 남은 좌석은 항공사 예매 화면에서 확인할 수 있어요.")
    else:
        lines = [f"{heading} 조건에 맞는 예정편을 공항공사 시간표에서 찾지 못했어요."]
    return ToolResult(
        tool_name="web_search", success=True, content="\n".join(lines), metadata=meta
    )
