import json
import unicodedata
from importlib.resources import files

from openjarvis.server import desktop_assistant, intent_examples
from openjarvis.server.chat_weather import explicit_forecast_place


def test_corpus_contains_2000_distinct_examples_for_desktop_actions():
    path = files("openjarvis.server").joinpath("data", "desktop_intent_examples.json")
    samples = json.loads(path.read_text(encoding="utf-8"))
    expected_tools = (
        desktop_assistant.DAILY_TOOLS
        | set(desktop_assistant.GOOGLE)
        | {
            "ask_user",
            "discord_draft",
            "regular_chat",
            "youtube_player",
        }
    )
    normalized = {
        "".join(
            char
            for char in unicodedata.normalize("NFKC", sample["text"]).casefold()
            if char.isalnum()
        )
        for sample in samples
    }
    assert len(samples) == len(normalized) == 2000
    assert {sample["tool"] for sample in samples} == expected_tools
    assert all(
        sample.get("context", sample["tool"]) in expected_tools for sample in samples
    )


def test_followup_example_requires_the_previous_tool_result():
    text = "그다음 순서 영상 부탁해."
    tools = {"youtube_player"}
    guidance = intent_examples.example_guidance(text, tools, {"youtube_player"})
    assert "operation=next" in guidance
    assert "operation=next" not in intent_examples.example_guidance(text, tools)
    assert intent_examples.example_guidance(text, set(), {"youtube_player"}) == ""


def test_retrieval_adds_only_a_bounded_number_of_relevant_examples():
    guidance = intent_examples.example_guidance(
        "오늘 날짜에 도착했지만 아직 못 읽은 메일을 확인해 줘.",
        {"gmail", "gcalendar", "regular_chat"},
    )
    assert "gmail (view=today-unread)" in guidance
    assert guidance.count("\n- ") <= intent_examples.MAX_EXAMPLES
    assert len(guidance) <= intent_examples.MAX_GUIDANCE_LENGTH
    assert intent_examples.example_guidance("가" * 1000, {"gmail"}) == ""


def test_spoken_won_values_are_available_to_the_calculator_planner():
    request = "칠만 이천 원에서 만 이천 원 빼고 나눠 줘."
    guidance = intent_examples.example_guidance(request, {"calculator", "regular_chat"})
    assert "칠만 이천 원 = 72000원" in guidance
    assert "만 이천 원 = 12000원" in guidance
    assert "72000원" not in intent_examples.example_guidance(request, {"regular_chat"})


def test_explicit_forecast_place_preserves_the_named_city():
    request = "메일은 열지 말고 내일 광명에 비 올 가능성만 예보로 알아봐."
    assert explicit_forecast_place(request) == "광명"
    assert explicit_forecast_place("내일 서울에 비 올까, 내일 부산에 비 올까?") is None
    assert explicit_forecast_place("오늘 걸어서 갈 건데 목포에 비 소식 있어?") is None
