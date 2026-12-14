"""Resolve Korean weather questions against user turns in the same conversation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from openjarvis.tools.open_meteo import KOREAN_CITIES, is_south_korea

_LEADING = re.compile(
    r"^(?:이디스(?:야|아)?(?=$|[\s,，.!?。！？])[\s,，.!?。！？]*"
    r"|(?:자비스|자비서)(?:야|아)?[\s,，]*|(?:그러면|그럼|혹시|아니|그런데)[\s,，]+)+"
)
_TIME = re.compile(
    r"(?<![가-힣A-Za-z])(지금|현재|오늘|내일|모레)(?:은|는|의)?(?=\s|날씨|기온|예보|$)"
)
_EXPLICIT_FORECAST_PLACE = re.compile(
    r"(?<![가-힣A-Za-z])(?:오늘|내일|모레|지금|현재)\s+"
    r"(?:(?:새벽|오전|아침|낮|오후|저녁|밤)\s+)?"
    r"(?P<place>[가-힣]{2,12}?)에(?:서는|서|는)?\s+"
    r"(?=비|눈|날씨|기온|바람|예보|강수)"
)
_OTHER_PERIOD = re.compile(
    r"어제|그제|지난|작년|예년|매년|평소|평년|다음\s*주|이번\s*주|주말|"
    r"새벽|아침|오전|오후|저녁|밤|계절|[봄여름가을겨울]철|\d\s*[년월일시]"
)
# Anchor the whole request so that translations, weather-related explanations
# and instructions explicitly asking for a website stay on their own routes.
_ENDING = (
    r"\s*(?:[은는이가을를도])?\s*(?:(?:좀|한\s*번)\s*)?"
    r"(?:(?:어때|어떻|어떠|어떤|얼마|몇\s*도)[가-힣]*"
    r"(?:\s*(?:되|돼|될|인가|인지)[가-힣]*)?\s*)?"
    r"(?:(?:좀\s*)?(?:알려|보여|말해|확인해|찾아봐|궁금해|부탁)[가-힣]*"
    r"(?:\s*(?:줘|주|줄|해|드|봐)[가-힣]*)?)?"
)
_QUESTION = re.compile(
    r"(?P<place>[A-Za-z가-힣 .'’\-]*?)(?P<topic>날씨(?:\s*예보)?|기온|일기\s*예보)"
    + _ENDING
)
_RAIN = re.compile(
    r"(?P<place>[A-Za-z가-힣 .'’\-]*?)"
    r"(?:비|눈)(?:가|이)?\s*(?:와(?:요)?|오(?:니|나요|냐|겠어)|올(?:까요|까|지))"
)
_PARTICLE = re.compile(r"(?:에서의|에서는|에는|에서|의|은|는|에)$")
_FOLLOWUP = re.compile(
    r"(?P<place>[가-힣A-Za-z][가-힣A-Za-z '\-]{0,35}?)"
    r"(?:은요|는요|이요|요|은|는|도)?(?:\s+어때(?:요)?)?"
)
_TEMPERATURE = re.compile(
    r"(?P<place>[가-힣A-Za-z ]*?)몇\s*도(?:야|예요|에요|인가요|지|니|래)?"
)
_RECHECK = re.compile(
    r"(?:정말(?:이야|이에요)?|확실해(?:요)?|다시\s*(?:확인해|알려)\s*(?:줘|주세요))"
)
ASK_LOCATION = (
    "어느 지역 날씨를 알려드릴까요? 도시 이름이나 ‘전국’이라고 말씀해 주세요."
)


@dataclass(frozen=True)
class WeatherQuestion:
    location: str
    day: int | None = None

    def arguments(self):
        args = {"location": self.location}
        if self.day is not None:
            args["forecast_day"] = self.day
        return args


def _place(text: str) -> str:
    place = _PARTICLE.sub("", text.strip())
    if is_south_korea(place):
        return "대한민국"
    base = re.sub(r"(?:특별자치시|특별시|광역시|시)$", "", place)
    return base if base in KOREAN_CITIES else place


def explicit_forecast_place(text: str) -> str | None:
    places = {_place(match["place"]) for match in _EXPLICIT_FORECAST_PLACE.finditer(text)}
    if len(places) != 1:
        return None
    place = places.pop()
    if place in {"여기", "이곳", "그곳", "거기"}:
        return None
    return place


def _turn(text: str, previous: WeatherQuestion | None):
    text = _LEADING.sub("", text.strip().strip(" .?!~。？！")).strip()
    if text.startswith("/날씨 "):
        return WeatherQuestion(_place(text[4:]))
    if text.startswith("/") or _OTHER_PERIOD.search(text):
        return None
    periods = {m[1] for m in _TIME.finditer(text)}
    if len(periods & {"오늘", "내일", "모레"}) > 1:
        return None
    day = 2 if "모레" in periods else 1 if "내일" in periods else None
    core = _TIME.sub(" ", text).strip()
    match = _QUESTION.fullmatch(core) or _RAIN.fullmatch(core)
    if match:
        place = _place(match["place"])
        if len(place.split()) > 3:
            return None
        if place in {"", "거기", "그곳"}:
            place = previous.location if previous else ""
        elif place in {"여기", "우리 동네", "우리동네", "내 지역", "내 위치"}:
            place = ""
        if day is None and ("예보" in core or "올까" in core):
            day = 0
        return WeatherQuestion(place, day)
    if previous is None:
        return None
    if _RECHECK.fullmatch(core):
        return previous
    temperature = _TEMPERATURE.fullmatch(core)
    if temperature:
        place = _place(temperature["place"])
        if not place or place in KOREAN_CITIES or is_south_korea(place):
            return WeatherQuestion(
                place or previous.location, day if periods else previous.day
            )
    if periods and core in {"", "어때", "어때요", "날씨는", "알려줘"}:
        return WeatherQuestion(previous.location, day)
    # A brief city reply can also answer our request for a missing location.
    # Other topics clear this context, even if an older turn discussed weather.
    followup = _FOLLOWUP.fullmatch(core)
    if followup:
        place = _place(followup["place"])
        if (
            place in KOREAN_CITIES
            or is_south_korea(place)
            or place == previous.location
        ):
            return WeatherQuestion(place, day if periods else previous.day)
    return None


def weather_question(text: str, history=()) -> WeatherQuestion | None:
    previous = None
    for message in history:
        if message.role == "user" and isinstance(message.content, str):
            previous = _turn(message.content, previous)
    return _turn(text, previous)


_SKY = {
    0: "맑음",
    1: "대체로 맑음",
    2: "구름 조금",
    3: "흐림",
    45: "안개",
    48: "착빙 안개",
    51: "약한 이슬비",
    53: "이슬비",
    55: "강한 이슬비",
    56: "어는 이슬비",
    57: "어는 이슬비",
    61: "약한 비",
    63: "비",
    65: "강한 비",
    66: "어는 비",
    67: "어는 비",
    71: "약한 눈",
    73: "눈",
    75: "강한 눈",
    77: "싸락눈",
    80: "약한 소나기",
    81: "소나기",
    82: "강한 소나기",
    85: "약한 소낙눈",
    86: "강한 소낙눈",
    95: "뇌우",
    96: "우박을 동반한 뇌우",
    99: "우박을 동반한 뇌우",
}


def _reading(value, unit, label=""):
    if value is None:
        return ""
    number = f"{value:g}"
    if unit == "°F":
        return f"{label}화씨 {number}도"
    unit = {"°C": "도", "mm": "밀리미터", "inch": "인치"}.get(unit, unit)
    return f"{label}{number}{unit}"


def _conditions(record: dict, day: int | None, detailed: bool) -> str:
    current = record["current"]
    if day is None:
        units = record["current_units"]
        parts = [
            _reading(current.get("temperature_2m"), units.get("temperature_2m", "")),
            _SKY.get(current.get("weather_code")),
        ]
        if detailed:
            parts.extend(
                (
                    _reading(current.get("relative_humidity_2m"), "%", "습도 "),
                    _reading(
                        current.get("precipitation"),
                        units.get("precipitation", ""),
                        "강수량 ",
                    ),
                )
            )
    else:
        daily, units = record["daily"], record["daily_units"]
        target = date.fromisoformat(current["time"][:10]) + timedelta(days=day)
        if target.isoformat() not in daily["time"]:
            return "해당 날짜의 예보 자료가 없습니다."
        index = daily["time"].index(target.isoformat())
        parts = [
            _reading(
                daily["temperature_2m_min"][index], units["temperature_2m_min"], "최저 "
            ),
            _reading(
                daily["temperature_2m_max"][index], units["temperature_2m_max"], "최고 "
            ),
            _SKY.get(daily["weather_code"][index]),
            _reading(
                daily["precipitation_probability_max"][index], "%", "최대 강수 확률 "
            ),
        ]
    return ", ".join(p for p in parts if p) or "날씨 자료가 없습니다."


def describe_weather(data: dict, day: int | None) -> str:
    locations = data.get("locations", [data])
    national = "locations" in data
    first = locations[0]
    local = datetime.fromisoformat(first["current"]["time"])
    zone = "한국시간" if first["timezone"] == "Asia/Seoul" else first["timezone"]
    title = (
        f"전국 주요 {len(locations)}개 도시" if national else first["location"]["name"]
    )
    if day is None:
        period = "오전" if local.hour < 12 else "오후"
        clock = f"{period} {local.hour % 12 or 12}시"
        if local.minute:
            clock += f" {local.minute}분"
        heading = (
            f"{title} 날씨입니다. "
            f"{zone} {local.month}월 {local.day}일 {clock} 기준입니다."
        )
    else:
        target = local.date() + timedelta(days=day)
        heading = f"{title}의 {target.month}월 {target.day}일 예보입니다 ({zone})."
    lines = [heading]
    for place in locations:
        description = _conditions(place, day, detailed=not national)
        name = place["location"]["name"]
        lines.append(f"{name} {description}" if national else description)
    lines.append("자료 제공 [오픈메테오](https://open-meteo.com/)")
    return "\n".join(lines)
