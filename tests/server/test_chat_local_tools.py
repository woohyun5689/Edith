import json
from types import SimpleNamespace

import pytest

from openjarvis.server.chat_local_tools import _parse, trusted_desktop_request
from openjarvis.skills.executor import SkillExecutor


@pytest.mark.parametrize(
    "client,origin,expected",
    [
        ("127.0.0.1", None, True),
        ("::1", "tauri://localhost", True),
        ("127.0.0.1", "http://tauri.localhost", True),
        ("127.0.0.1", "https://example.org", False),
        ("192.0.2.1", None, False),
    ],
)
def test_local_origin(client, origin, expected):
    request = SimpleNamespace(
        client=SimpleNamespace(host=client),
        headers={"origin": origin} if origin else {},
    )
    assert trusted_desktop_request(request) is expected


def test_commands_and_ordinary_conversation():
    assert _parse("오늘 서울 날씨 알려주세요.") == (
        "get_weather",
        {"location": "서울"},
        "",
    )
    assert _parse("/계산 5+4") == ("calculator", {"expression": "5+4"}, "")
    assert _parse("/도구 hash_compute []")[1] is None
    assert _parse("/스킬 backup-files")[0] == "skill_backup-files"
    assert _parse("어제 한 일을 정리하고 싶어요.") is None


def test_multiline_skill_input_stays_a_string():
    original = 'first "line"\nsecond line {other}'
    params = SkillExecutor._render_template(
        '{"prompt":"Summarize {doc}","retries":{retries}}',
        {"doc": original, "retries": 2},
    )
    assert json.loads(params) == {"prompt": "Summarize " + original, "retries": 2}


@pytest.mark.parametrize(
    "question",
    [
        "지금 한국 날씨 어떻게 되?",
        "지금 한국 날씨 어떻게 돼?",
        "한국 날씨를 좀 알려 주세요.",
        "자비스야, 대한민국의 현재 날씨는 어떤가요?",
        "이디스야. 대한민국의 현재 날씨는 어떤가요?",
        "우리 나라 날씨는?",
        "전국 날씨 어때?",
    ],
)
def test_nationwide_weather_in_conversational_korean(question):
    assert _parse(question) == ("get_weather", {"location": "대한민국"}, "")


def test_weather_uses_only_the_current_conversation_and_topic():
    def user(text):
        return SimpleNamespace(role="user", content=text)

    history = [user("지금 한국 날씨 어떻게 되?")]
    assert _parse("그럼 부산은?", history) == ("get_weather", {"location": "부산"}, "")
    history.append(user("그럼 부산은?"))
    assert _parse("내일은?", history) == (
        "get_weather",
        {"location": "부산", "forecast_day": 1},
        "",
    )
    assert _parse("몇 도야?", history) == ("get_weather", {"location": "부산"}, "")
    assert _parse("확실해?", history) == ("get_weather", {"location": "부산"}, "")
    assert _parse("부산은?", []) is None
    assert _parse("부산은?", history + [user("부산 맛집 이야기로 바꿔줘")]) is None
    assert (
        _parse(
            "그럼 부산은?",
            [SimpleNamespace(role="assistant", content="한국 날씨 어때?")],
        )
        is None
    )


def test_missing_location_is_a_clarification():
    topic = "내일 날씨가 어때요?"
    assert "어느 지역" in _parse(topic)[2]
    assert _parse("부산이요", [SimpleNamespace(role="user", content=topic)]) == (
        "get_weather",
        {"location": "부산", "forecast_day": 1},
        "",
    )


@pytest.mark.parametrize(
    "question",
    [
        "오늘 날씨 어때를 영어로 번역해 줘",
        "한국 날씨가 지역마다 다른 이유를 설명해 줘",
        "한국 날씨 관련 기사를 인터넷에서 검색해 줘",
        "어제 부산 날씨는 어땠어?",
        "전국 날씨 검색하는 방법 알려줘",
        "서울 오후 날씨 어때?",
    ],
)
def test_other_requests_do_not_receive_current_conditions(question):
    assert _parse(question) is None
