import httpx
import pytest

from openjarvis.tools import open_meteo


def test_city_forecast_in_local_time(monkeypatch):
    calls = []

    def respond(request):
        calls.append(request.url)
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "name": "서울",
                            "latitude": 37.5,
                            "longitude": 127.0,
                            "country_code": "KR",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "timezone": "Asia/Seoul",
                "current": {},
                "current_units": {},
                "hourly": {"temperature_2m": [10, 11]},
                "hourly_units": {"temperature_2m": "°C"},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(open_meteo.httpx, "Client", lambda **kwargs: client)
    result = open_meteo.forecast("서울", "metric", "ko", 2)
    assert calls[0].params["name"] == "Seoul" and calls[0].params["countryCode"] == "KR"
    assert calls[1].params["forecast_hours"] == "2"
    assert result["hourly"]["temperature_2m"] == [10, 11]


def test_unknown_city_does_not_guess_a_forecast(monkeypatch):
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={}))
    client = httpx.Client(transport=transport)
    monkeypatch.setattr(open_meteo.httpx, "Client", lambda **kwargs: client)
    with pytest.raises(ValueError, match="찾을 수 없습니다"):
        open_meteo.forecast("Unknown city", "metric", "ko", 0)


def test_korean_overview_batches_cities_and_selects_the_local_forecast_date(
    monkeypatch,
):
    from openjarvis.server.chat_weather import describe_weather

    calls = []

    def respond(request):
        calls.append(request.url)
        assert request.url.host == "api.open-meteo.com"
        assert request.url.params["timezone"] == "Asia/Seoul"
        assert request.url.params["forecast_days"] == "2"
        size = len(request.url.params["latitude"].split(","))
        return httpx.Response(
            200,
            json=[
                {
                    "location_id": i,
                    "timezone": "Asia/Seoul",
                    "current": {
                        "time": "2026-11-26T23:45",
                        "temperature_2m": i,
                        "weather_code": 0,
                    },
                    "current_units": {"temperature_2m": "°C"},
                    "daily": {
                        "time": ["2026-11-26", "2026-11-27"],
                        "temperature_2m_min": [7, i],
                        "temperature_2m_max": [25, 12],
                        "precipitation_probability_max": [99, 0],
                        "weather_code": [63, 0],
                    },
                    "daily_units": {
                        "temperature_2m_min": "°C",
                        "temperature_2m_max": "°C",
                    },
                }
                for i in range(size)
            ],
        )

    client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(open_meteo.httpx, "Client", lambda **kwargs: client)
    result = open_meteo.forecast("한국", "metric", "ko", 0, forecast_day=1)
    assert len(calls) == 1
    assert [r["location"]["name"] for r in result["locations"]] == [
        "서울",
        "강릉",
        "대전",
        "광주",
        "부산",
        "제주",
    ]
    current = describe_weather(result, None)
    assert (
        "서울 0도" in current and "제주 5도" in current and "오후 11시 45분" in current
    )
    tomorrow = describe_weather(result, 1)
    assert (
        "11월 27일" in tomorrow
        and "최고 12도" in tomorrow
        and "강수 확률 0%" in tomorrow
    )
    assert "최고 25도" not in tomorrow and "99%" not in tomorrow


def test_incomplete_nationwide_data_is_not_presented_as_a_forecast(monkeypatch):
    client = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[]))
    )
    monkeypatch.setattr(open_meteo.httpx, "Client", lambda **kwargs: client)
    with pytest.raises(ValueError, match="모두 받지"):
        open_meteo.forecast("전국", "metric", "ko", 0)
