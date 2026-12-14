from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.agents.tool_resolver import ResolvedAgentTools
from openjarvis.server import desktop_assistant as assistant
from openjarvis.tools.calculator import CalculatorTool


def turn(observations=(), **kw):
    return assistant.DesktopTurn(
        model="local",
        messages=[{"role": "user", "content": "넷이 나눠 줘"}],
        observations=list(observations),
        **kw,
    )


def decide(
    request, name=None, args=None, *, answer="", allowed=("calculator",), services=(),
    short_player=False,
):
    result = {"content": answer}
    if name:
        result["tool_calls"] = [{"name": name, "arguments": args or {}}]
    engine = Mock()
    engine.generate.return_value = result
    state = SimpleNamespace(
        engine=engine,
        bus=None,
        agent_name="simple",
        capability_policy=None,
        rate_limiter=None,
    )
    with ResolvedAgentTools(instances=[CalculatorTool()]) as tools:
        reply = assistant._step(
            state, request, tools, set(allowed), services, short_player=short_player
        )
    return reply, engine.generate.call_args


def test_spoken_style_applies_to_results_without_changing_tool_selection():
    receipt = {"name": "calculator", "arguments": {"expression": "42/4"}, "content": "10.5"}
    assert "해요체" not in assistant._messages(turn(spoken=True))[0].text
    assert "해요체" not in assistant._messages(turn([receipt]))[0].text
    messages = assistant._messages(turn([receipt], spoken=True))
    assert "해요체" in messages[0].text
    assert "계산해 보니" in messages[0].text
    assert messages[-1].text == receipt["content"]
    other = turn([{**receipt, "name": "get_weather"}], spoken=True)
    assert "계산해 보니" not in assistant._messages(other)[0].text


def test_private_observation_can_feed_calculator_and_ground_final_answer():
    mail = {
        "name": "gmail",
        "arguments": {"view": "recent"},
        "content": "테스트 영수증 금액 84,000원",
    }
    step, call = decide(
        turn([mail], player=True), "calculator", {"expression": "84000 / 4"}
    )
    assert step["kind"] == "observed" and "21000" in step["content"]
    messages = call.args[0]
    assert messages[-1].role == "tool" and messages[-1].content == mail["content"]
    assert messages[-2].tool_calls[0].id == messages[-1].tool_call_id
    offered = {s["function"]["name"] for s in call.kwargs["tools"]}
    assert not offered & {
        "web_search",
        "youtube_player",
        "memory_store",
        "regular_chat",
    }
    observation = {k: step[k] for k in ("name", "arguments", "content")}
    response, _ = decide(turn([mail, observation]), answer="한 명당 21,000원이에요.")
    assert response == {"kind": "answer", "content": "한 명당 21,000원이에요."}


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("calculator", {"expression": "1+1", "other": 3}),
        ("calculator", {"expression": 42}),
        ("record_decision", {"decision": "approve"}),
        ("shell_exec", {"command": "unused"}),
        ("gmail", {"view": "today"}),
        ("discord_draft", {"recipient": "예시", "content": "예시"}),
    ],
)
def test_only_offered_tools_and_declared_arguments_can_run(tool, args):
    reply, _ = decide(turn(), tool, args)
    assert reply["kind"] == "answer" and "조건" in reply["content"]


def test_only_advertise_connected_services_and_validate_upload_window():
    args = {
        "operation": "channel_upload",
        "subject": "아무탈",
        "age": 1,
        "unit": "hours",
        "window": "ago",
    }
    reply, call = decide(
        turn(player=True), "youtube_player", args, services=["gcalendar"]
    )
    assert reply == {"kind": "host", "name": "youtube_player", "arguments": args}
    names = {s["function"]["name"] for s in call.kwargs["tools"]}
    assert "gcalendar" in names and not {"gmail", "gdrive", "discord_draft"} & names
    del args["unit"]
    reply, _ = decide(turn(player=True), "youtube_player", args)
    assert reply["kind"] == "answer"


def test_player_failure_survives_an_incorrect_model_summary_or_repeat():
    obs = {
        "name": "youtube_player",
        "arguments": {"operation": "replay"},
        "content": "사용 가능한 영상이 없어요.",
    }
    for name in (None, "youtube_player"):
        reply, _ = decide(
            turn([obs], player=True),
            name,
            obs["arguments"],
            answer="영상을 재생했어요.",
        )
        assert reply == {"kind": "answer", "content": obs["content"]}


def test_player_can_advance_without_a_new_search_subject():
    request = turn(player=True)
    request.messages[-1].content = "이미 본 편이니까 건너뛰자"
    args = {"operation": "next"}
    reply, _ = decide(request, "youtube_player", args)
    assert reply == {"kind": "host", "name": "youtube_player", "arguments": args}

    reply, _ = decide(turn(), "youtube_player", args)
    assert reply["kind"] == "answer"


def test_named_time_window_can_open_an_upload_on_the_first_request():
    request = turn(player=True)
    request.messages[-1].content = "겨울 지도에서 사흘 안에 새로 올린 편 하나 찾아서 틀어줘."
    reply, call = decide(request)
    assert call is None
    assert reply == {
        "kind": "host", "name": "youtube_player",
        "arguments": {
            "operation": "channel_upload", "subject": "겨울 지도",
            "age": 3, "unit": "days", "window": "within",
        },
    }


def test_generic_search_subject_clarifies_which_channel_to_open():
    request = turn(player=True)
    request.messages[-1].content = "이름이 아직 기억 안 나는데 최신 편 볼까?"
    args = {"operation": "search", "subject": "최신 영상"}
    reply, _ = decide(request, "youtube_player", args)
    assert reply["kind"] == "answer" and "채널 이름" in reply["content"]


@pytest.mark.parametrize("words", [
    "공유 드라이브와 로컬 저장 공간이 어떻게 달라?",
    "달력 사용 절차가 궁금해. 실제 일정은 조회하지 마.",
])
def test_concept_questions_stay_in_chat_without_opening_private_accounts(words):
    request = turn()
    request.messages[-1].content = words
    reply, call = decide(request, "gdrive", {"view": "recent"}, services=("gdrive",))
    assert reply == {"kind": "chat"}
    assert call is None


def test_explanation_request_can_still_include_an_explicit_lookup():
    request = turn()
    request.messages[-1].content = "내 드라이브 최근 파일 목록 보여 주고, 공유와 저장의 차이도 설명해 줘."
    args = {"view": "recent"}
    reply, _ = decide(request, "gdrive", args, services=("gdrive",))
    assert reply == {"kind": "host", "name": "gdrive", "arguments": args}


def test_explicitly_disabled_playback_leaves_the_requested_service_available():
    request = turn(player=True)
    request.messages[-1].content = "유튜브는 틀지 말고 내일 일정만 확인해 줘."
    args = {"view": "tomorrow"}
    reply, call = decide(request, "gcalendar", args, services=["gcalendar"])
    assert reply == {"kind": "host", "name": "gcalendar", "arguments": args}
    assert "youtube_player" not in {s["function"]["name"] for s in call.kwargs["tools"]}
    reply, _ = decide(request, "youtube_player_deluxe", {"query": "예시"})
    assert reply == {"kind": "chat"}


def test_game_mode_requests_only_the_player_tools_for_a_single_named_video():
    utterance = "유튜브에서 하렌 루베오스 노래 영상 틀어"
    request = turn(player=True, discord=True)
    request.messages = [
        assistant.TurnMessage(role="user", content="내 일정 확인해 줘"),
        assistant.TurnMessage(role="assistant", content="일정을 확인했어요."),
        assistant.TurnMessage(role="user", content=utterance),
    ]
    args = {"operation": "search", "subject": "하렌 루베오스 노래"}
    result, call = decide(
        request, "youtube_player", args, services=("gcalendar",), short_player=True
    )
    assert result == {"kind": "host", "name": "youtube_player", "arguments": args}
    assert [message.role for message in call.args[0]] == ["system", "user"]
    assert call.args[0][1].content == utterance
    assert {spec["function"]["name"] for spec in call.kwargs["tools"]} == {
        "youtube_player", "ask_user", "regular_chat",
    }


@pytest.mark.parametrize("status", ["재생기에 영상을 열었어요.", "사용 가능한 영상이 없어요."])
def test_game_mode_single_video_returns_the_actual_player_status(status):
    request = turn(
        [{
            "name": "youtube_player",
            "arguments": {"operation": "search", "subject": "하렌 루베오스 노래"},
            "content": status,
        }],
        player=True,
    )
    request.messages[-1].content = "유튜브에서 하렌 루베오스 노래 영상 틀어줘"
    result, call = decide(request, short_player=True)
    assert result == {"kind": "answer", "content": status}
    assert call is None


@pytest.mark.parametrize("words", [
    "유튜브에서 아까 그 영상 다시 틀어줘",
    "유튜브에서 두 시간 전에 올라온 아무탈 영상 틀어줘",
    "유튜브에서 메일 읽고 하렌 루베오스 노래 영상 틀어",
    "“유튜브에서 하렌 루베오스 노래 영상 틀어줘”를 영어로 해 줘",
    "유튜브에서 하렌 루베오스 노래 영상 틀어줘",
])
def test_game_mode_preserves_normal_path_for_other_turns(words):
    request = turn(player=True, discord=True)
    request.messages[-1].content = words
    short_player = not words.startswith("유튜브에서 하렌 루베오스")
    _, call = decide(
        request, "regular_chat", services=("gcalendar",), short_player=short_player
    )
    assert "gcalendar" in {spec["function"]["name"] for spec in call.kwargs["tools"]}


def test_game_mode_preserves_normal_planner_when_short_choice_needs_chat():
    request = turn(player=True)
    request.messages[-1].content = "유튜브에서 하렌 루베오스 노래 영상 틀어"
    engine = Mock()
    engine.generate.side_effect = [
        {"tool_calls": [{"name": "regular_chat"}]},
        {"tool_calls": [{"name": "youtube_player", "arguments": {
            "operation": "search", "subject": "하렌 루베오스 노래",
        }}]},
    ]
    state = SimpleNamespace(engine=engine)
    with ResolvedAgentTools(instances=[CalculatorTool()]) as resolved:
        result = assistant._step(
            state, request, resolved, {"calculator"}, [], short_player=True
        )
    assert result["name"] == "youtube_player"
    first, followup = engine.generate.call_args_list
    assert len(first.kwargs["tools"]) == 3
    assert "calculator" in {spec["function"]["name"] for spec in followup.kwargs["tools"]}


def test_ordinary_chat_and_explicit_clarification():
    assert decide(turn(), "regular_chat")[0] == {"kind": "chat"}
    assert decide(turn(), answer="번역할 문장이군요.")[0] == {"kind": "chat"}
    assert decide(turn(), "ask_user", {"message": "어느 도시인가요?"})[0] == {
        "kind": "answer",
        "content": "어느 도시인가요?",
    }


def test_won_subtraction_uses_the_full_spoken_amounts():
    request = turn()
    request.messages[-1].content = "7만 2천 원에서 교통비 만 이천 원 제하고 남는 건 얼마냐?"
    reply, _ = decide(request, "calculator", {"expression": "72000 - 2000"})
    assert reply["arguments"] == {"expression": "72000 - 12000"}
    assert float(reply["content"]) == 60000


def test_examples_are_added_with_the_previous_result_on_the_first_step():
    request = assistant.DesktopTurn(
        model="local",
        player=True,
        messages=[
            {"role": "assistant", "content": "영상을 열었어요.", "tools_used": [{
                "name": "youtube_player", "arguments": {}, "content": "영상을 열었어요.",
            }]},
            {"role": "user", "content": "그다음 순서 영상 부탁해."},
        ],
    )
    args = {"operation": "next"}
    _, selection = decide(request, "youtube_player", args)
    prompt = selection.args[0][0].content
    assert "[youtube_player 결과 직후]" in prompt and "operation=next" in prompt

    request.observations = [
        assistant.Observation(name="youtube_player", arguments=args, content="열었어요."),
    ]
    _, final_selection = decide(request, answer="열었어요.")
    assert "도구 선택 예시입니다" not in final_selection.args[0][0].content


@pytest.mark.parametrize("first_calls", [[], [{"name": "regular_chat"}]])
def test_playback_request_retries_without_previous_unverified_reply(first_calls):
    utterance = "왈도쿤 후열의 밤1 틀어줘"
    args = {"operation": "search", "subject": "왈도쿤 후열의 밤1"}
    request = assistant.DesktopTurn(
        model="local",
        player=True,
        messages=[
            {"role": "user", "content": utterance},
            {"role": "assistant", "content": "개구리 영상을 열었어요."},
            {"role": "user", "content": utterance},
        ],
    )
    state = SimpleNamespace(engine=Mock())
    state.engine.generate.side_effect = [
        {"tool_calls": first_calls},
        {"tool_calls": [{"name": "youtube_player", "arguments": args}]},
    ]
    with ResolvedAgentTools() as resolved:
        step = assistant._step(state, request, resolved, set(), [])

    assert step == {"kind": "host", "name": "youtube_player", "arguments": args}
    first, retry = state.engine.generate.call_args_list
    assert retry.args[0] == [first.args[0][0], first.args[0][-1]]


def test_route_checks_local_origin_before_opening_tools():
    app = FastAPI()
    app.include_router(assistant.router)
    client = TestClient(app, client=("127.0.0.1", 3210))
    r = client.post(
        "/v1/desktop/assistant/step",
        headers={"Origin": "https://other.example"},
        json=turn().model_dump(),
    )
    assert r.status_code == 403


def test_running_desktop_reports_the_loaded_example_count_to_local_clients():
    app = FastAPI()
    app.state.config = SimpleNamespace(server=SimpleNamespace(chat_local_tools=True))
    app.include_router(assistant.router)
    client = TestClient(app, client=("127.0.0.1", 3210))
    path = "/v1/desktop/assistant/examples/status"
    assert client.get(path).json() == {
        "enabled": True,
        "loaded_examples": 2000,
        "max_examples_per_request": 2,
    }
    assert client.get(path, headers={"Origin": "https://other.example"}).status_code == 403


def test_follow_up_carries_the_previous_real_call_as_native_history():
    used = {
        "name": "calculator",
        "arguments": {"expression": "18600 / 3"},
        "content": "6200.0",
    }
    request = assistant.DesktopTurn(
        model="local",
        messages=[
            {"role": "user", "content": "18,600원을 셋이 나눠 줘"},
            {
                "role": "assistant",
                "content": "한 명당 6,200원이에요.",
                "tools_used": [used],
            },
            {"role": "user", "content": "그럼 다섯 명이면?"},
        ],
    )
    step, call = decide(request, "calculator", {"expression": "18600 / 5"})
    assert step["content"] == "3720.0"
    assert [m.role.value for m in call.args[0]] == [
        "system",
        "user",
        "assistant",
        "tool",
        "assistant",
        "user",
    ]
    assert call.args[0][3].content == "6200.0"


def test_missing_channel_upload_cannot_be_replaced_with_a_newer_one():
    first = {
        "name": "youtube_player",
        "arguments": {
            "subject": "아무탈",
            "operation": "channel_upload",
            "age": 1,
            "unit": "hours",
            "window": "ago",
        },
        "content": "해당 시점의 영상을 찾지 못했어요.",
    }
    step, _ = decide(
        turn([first], player=True),
        "youtube_player",
        {"subject": "아무탈", "operation": "channel_upload"},
    )
    assert step == {"kind": "answer", "content": first["content"]}


def test_player_replaces_a_generated_handle_with_user_words_and_keeps_upload_time():
    args = {
        "subject": "@10dokun",
        "operation": "channel_upload",
        "age": 1,
        "unit": "hours",
        "window": "ago",
    }
    state = SimpleNamespace(engine=Mock())
    state.engine.generate.side_effect = [
        {"tool_calls": [{"name": "youtube_player", "arguments": args}]},
        {"content": "왈도쿤 다시보기"},
    ]
    request = assistant.DesktopTurn(
        model="local",
        player=True,
        messages=[
            {"role": "user", "content": "지난번에는 @10dokun 영상을 틀었어."},
            {
                "role": "user",
                "content": "이번엔 왈도쿤 다시보기에서 1시간 전에 올린 걸로.",
            },
        ],
    )
    with ResolvedAgentTools() as resolved:
        result = assistant._step(state, request, resolved, set(), [])
    assert result == {
        "kind": "host",
        "name": "youtube_player",
        "arguments": {
            "subject": "왈도쿤 다시보기",
            "operation": "channel_upload",
            "age": 1,
            "unit": "hours",
            "window": "ago",
        },
    }
    state.engine.generate.side_effect = None
    state.engine.generate.return_value = {"content": "@10dokun"}
    assert assistant._player_subject(state, request, "@10dokun") is None


def test_explicit_handle_or_literal_display_name_needs_no_repair():
    state = SimpleNamespace(engine=Mock())
    request = assistant.DesktopTurn(
        model="local",
        messages=[
            {"role": "user", "content": "유튜브에서 @10dokun 최신 영상 틀어줘."},
        ],
    )
    assert assistant._player_subject(state, request, "@10dokun") == "@10dokun"
    assert (
        assistant._player_subject(state, turn(), "왈도쿤 공포게임") == "왈도쿤 공포게임"
    )
    state.engine.generate.assert_not_called()


@pytest.mark.parametrize(
    ("utterance", "proposal", "expected"),
    [
        (
            "푸른 숲 아카이브 최신 영상 틀어줘",
            {"operation": "search", "subject": "푸른 숲"},
            {"operation": "channel_upload", "subject": "푸른 숲 아카이브"},
        ),
        (
            "별빛산책 새로 올라온 편 있으면 하나 볼까?",
            {"operation": "search", "subject": "별빛산책"},
            {"operation": "channel_upload", "subject": "별빛산책"},
        ),
        (
            "왈도쿤 다시보기 최신 영상 틀어줘",
            {"operation": "channel_upload", "subject": "왈도쿤"},
            {"operation": "channel_upload", "subject": "왈도쿤 다시보기"},
        ),
        (
            "유튜브에서 @별빛 채널의 최근 30일 이내에 올라온 영상 틀어줘",
            {"operation": "search", "subject": "@별빛", "age": 30},
            {
                "operation": "channel_upload",
                "subject": "@별빛",
                "age": 30,
                "unit": "days",
                "window": "within",
            },
        ),
        (
            "푸른 숲 ‘최신 영상 편집법’ 찾아줘",
            {"operation": "search", "subject": "푸른 숲 편집법"},
            {"operation": "search", "subject": "푸른 숲 편집법"},
        ),
        (
            "푸른 숲 최신 영상 말고 공포게임 틀어줘",
            {"operation": "search", "subject": "푸른 숲 공포게임"},
            {"operation": "search", "subject": "푸른 숲 공포게임"},
        ),
    ],
)
def test_upload_request_preserves_literal_names_and_time(utterance, proposal, expected):
    request = assistant.DesktopTurn(
        model="local", player=True, messages=[{"role": "user", "content": utterance}]
    )
    step, _ = decide(request, "youtube_player", proposal)
    assert step == {"kind": "host", "name": "youtube_player", "arguments": expected}


@pytest.mark.parametrize(
    ("words", "proposal"),
    [
        (
            "왈도쿤 4일 전 영상 틀어봐",
            {
                "operation": "channel_upload",
                "subject": "왈도쿤",
                "unit": "days",
                "window": "ago",
            },
        ),
        (
            "왈도쿤 4일전 영상 틀어줘",
            {"operation": "search", "subject": "왈도쿤 4일전 영상"},
        ),
        ("그럼 나흘 전 걸로", {"operation": "search", "subject": "왈도쿤"}),
        (
            "자비스. 왈도쿤 사일 전 영상 들어봐.",
            {"operation": "channel_upload", "subject": "왈도쿤", "unit": "days"},
        ),
        (
            "자비스. 왈도쿤 사일 전 영상 들어봐.",
            {"operation": "search", "subject": "왈도쿤 사일"},
        ),
    ],
)
def test_time_only_change_after_latest_channel_upload(words, proposal):
    request = assistant.DesktopTurn(
        model="local",
        player=True,
        messages=[
            {"role": "user", "content": "왈도쿤 최신 영상 틀어봐"},
            {
                "role": "assistant",
                "content": "왈도쿤 채널의 최신 영상을 열었어요.",
                "tools_used": [
                    {
                        "name": "youtube_player",
                        "arguments": {},
                        "content": "왈도쿤 채널의 최신 영상을 열었어요.",
                    }
                ],
            },
            {"role": "user", "content": words},
        ],
    )
    step, _ = decide(request, "youtube_player", proposal)
    assert step == {
        "kind": "host",
        "name": "youtube_player",
        "arguments": {
            "subject": "왈도쿤",
            "operation": "channel_upload",
            "age": 4,
            "unit": "days",
            "window": "ago",
        },
    }
