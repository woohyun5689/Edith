"""Keyless city geocoding and current/hourly weather from Open-Meteo."""

from __future__ import annotations

import httpx

# The geocoder indexes several Korean cities by their romanized short name.
KOREAN_CITIES = {
    "서울": "Seoul",
    "부산": "Busan",
    "대구": "Daegu",
    "인천": "Incheon",
    "광주": "Gwangju",
    "대전": "Daejeon",
    "울산": "Ulsan",
    "세종": "Sejong",
    "제주": "Jeju City",
    "수원": "Suwon",
    "춘천": "Chuncheon",
    "청주": "Cheongju",
    "전주": "Jeonju",
    "목포": "Mokpo",
    "창원": "Changwon",
    "강릉": "Gangneung",
    "여수": "Yeosu",
    "포항": "Pohang",
    "성남": "Seongnam",
    "고양": "Goyang",
}

# City centres from the Open-Meteo geocoder. One forecast request covers all
# six points, including the east coast, southwest and Jeju.
_NATIONAL_CITIES = (
    ("서울", 37.566, 126.9784),
    ("강릉", 37.75266, 128.87239),
    ("대전", 36.35022, 127.3848),
    ("광주", 35.15472, 126.91556),
    ("부산", 35.10168, 129.03004),
    ("제주", 33.50972, 126.52194),
)


def is_south_korea(location: str) -> bool:
    return "".join(location.casefold().split()) in {
        "한국",
        "대한민국",
        "남한",
        "우리나라",
        "국내",
        "전국",
        "한국전국",
        "대한민국전국",
        "우리나라전국",
        "한국전체",
        "대한민국전체",
        "전국각지",
        "southkorea",
        "republicofkorea",
        "kr",
    }


def _find_city(client: httpx.Client, location: str, language: str) -> dict:
    city, _, country = location.partition(",")
    city = city.strip()
    name = KOREAN_CITIES.get(city, city)
    query = {"name": name, "count": 1, "language": language.split("_")[0]}
    if country.strip() or city in KOREAN_CITIES:
        query["countryCode"] = (country.strip() or "KR").upper()
    geocode = client.get("https://geocoding-api.open-meteo.com/v1/search", params=query)
    geocode.raise_for_status()
    cities = geocode.json().get("results")
    if not cities:
        raise ValueError(
            f"도시를 찾을 수 없습니다 ({location}). 영문 이름도 사용해 보세요."
        )
    return cities[0]


def forecast(
    location: str,
    units: str,
    language: str,
    hours: int,
    *,
    forecast_day: int | None = None,
) -> dict:
    national = is_south_korea(location)
    fields = (
        "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,weather_code"
    )
    try:
        with httpx.Client(timeout=15.0) as client:
            places = (
                [
                    {
                        "name": name,
                        "latitude": lat,
                        "longitude": lon,
                        "country_code": "KR",
                    }
                    for name, lat, lon in _NATIONAL_CITIES
                ]
                if national
                else [_find_city(client, location, language)]
            )
            params = {
                "latitude": ",".join(str(p["latitude"]) for p in places),
                "longitude": ",".join(str(p["longitude"]) for p in places),
                "current": fields,
                "timezone": "Asia/Seoul" if national else "auto",
                "temperature_unit": "fahrenheit" if units == "imperial" else "celsius",
                "wind_speed_unit": "mph" if units == "imperial" else "ms",
                "precipitation_unit": "inch" if units == "imperial" else "mm",
            }
            if hours:
                params.update(hourly=fields, forecast_hours=hours)
            if forecast_day is not None:
                params.update(
                    daily="weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max",
                    forecast_days=forecast_day + 1,
                )
            response = client.get(
                "https://api.open-meteo.com/v1/forecast", params=params
            )
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPError as exc:
        raise RuntimeError(
            "날씨 자료를 가져오지 못했습니다. 잠시 후 다시 조회해 주세요."
        ) from exc
    records = payload if national else [payload]
    if not isinstance(records, list) or len(records) != len(places):
        raise ValueError("요청한 지역의 날씨 자료를 모두 받지 못했습니다.")
    locations = []
    for place, data in zip(places, records, strict=True):
        if not isinstance(data, dict) or data.get("location_id", len(locations)) != len(
            locations
        ):
            raise ValueError("지역과 날씨 자료를 연결할 수 없습니다.")
        item = {
            "location": {
                "requested": place["name"] if national else location,
                "name": place["name"],
                "country": place.get("country_code"),
                "latitude": place["latitude"],
                "longitude": place["longitude"],
            },
            "timezone": data["timezone"],
            "current": data["current"],
            "current_units": data["current_units"],
        }
        if hours:
            item.update(hourly=data["hourly"], hourly_units=data["hourly_units"])
        if forecast_day is not None:
            item.update(daily=data["daily"], daily_units=data["daily_units"])
        locations.append(item)
    return {
        "provider": "open-meteo",
        "attribution": "Weather data by Open-Meteo (https://open-meteo.com/)",
        **({"scope": "대한민국", "locations": locations} if national else locations[0]),
    }
