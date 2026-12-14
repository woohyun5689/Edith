from datetime import date, datetime
from unittest.mock import Mock

from openjarvis.server.models import ChatMessage
from openjarvis.tools.korean_flights import domestic_schedule, flight_query
from openjarvis.tools.public_web import KST

TODAY = date(2026, 11, 26)


def test_flight_followup_uses_route_and_asks_only_for_missing_date():
    first = "비행기표 알아 봐줄래?"
    route = "부산에서 서울 가는 비행기표 알아 봐줘"
    assert "출발 날짜" in flight_query(first, [], TODAY).clarification()
    messages = [ChatMessage(role="user", content=first)]
    partial = flight_query(route, messages, TODAY)
    assert partial.origin == "PUS" and partial.destination == "GMP"
    assert "어느 날짜" in partial.clarification()
    messages.append(ChatMessage(role="user", content=route))
    full = flight_query("내일이야", messages, TODAY)
    assert full.day == date(2026, 11, 27) and not full.clarification()
    assert flight_query("부산에서 서울 가는 기차표", messages, TODAY) is None
    assert flight_query("부산에서 도쿄 가는 항공편 찾아봐", messages, TODAY) is None
    messages.append(ChatMessage(role="user", content="오늘 저녁은 뭐 먹지?"))
    assert flight_query("내일이야", messages, TODAY) is None


def test_official_schedule_checks_route_day_and_uses_gate_to_gate_times(monkeypatch):
    row = dict(
        DOMESTIC_START_CITY="PUS",
        DOMESTIC_ARRIVAL_CITY="GMP",
        DOMESTIC_THU="Y",
        DOMESTIC_STDT="2026.10.25",
        DOMESTIC_EDDT="2027.03.27",
        DOMESTIC_START_TIME="1655",
        DOMESTIC_ARRIVAL_TIME="1805",
        DOMESTIC_NUM="KE123",
    )
    response = Mock()
    response.json.return_value = {
        "data": {
            "outList": [
                row,
                dict(row, DOMESTIC_START_TIME="0720", DOMESTIC_NUM="PAST"),
                dict(row, DOMESTIC_START_CITY="GMP", DOMESTIC_NUM="REVERSE"),
                dict(row, DOMESTIC_THU="N", DOMESTIC_NUM="WRONGDAY"),
            ]
        }
    }
    post = Mock(return_value=response)
    monkeypatch.setattr("openjarvis.tools.korean_flights.httpx.post", post)
    result = domestic_schedule(
        "PUS", "GMP", TODAY, datetime(2026, 11, 26, 16, tzinfo=KST)
    )
    assert post.call_args.kwargs["data"]["pFindDate"] == "2026-11-26"
    assert "KE123" in result.content and "1시간 10분" in result.content
    assert all(name not in result.content for name in ("PAST", "REVERSE", "WRONGDAY"))
    assert result.metadata["source_urls"][0].startswith("https://www.airport.co.kr/")
