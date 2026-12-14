"""Tests for Ollama runtime options and model residency."""

from __future__ import annotations

import json

import httpx
import pytest

from openjarvis.core.types import Message, Role
from openjarvis.engine.ollama import _chat_messages, _ollama_request_options, _role_name_hints, _thinking_options


@pytest.mark.asyncio
async def test_keep_alive_is_forwarded_for_all_chat_requests():
    from openjarvis.engine.ollama import OllamaEngine

    payloads = []

    def respond(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "ok"}, "done": True})

    engine = OllamaEngine(keep_alive="1m")
    transport = httpx.MockTransport(respond)
    engine._client.close()
    engine._async_transport = transport
    with httpx.Client(base_url=engine._host, transport=transport) as client:
        engine._client = client
        messages = [Message(role=Role.USER, content="Hello")]
        engine.generate(messages, model="test-model")
        assert [part async for part in engine.stream(messages, model="test-model")] == ["ok"]
        assert any([chunk.content async for chunk in engine.stream_full(messages, model="test-model")])
    assert [(p["stream"], p["keep_alive"]) for p in payloads] == [
        (False, "1m"), (True, "1m"), (True, "1m")
    ]


@pytest.mark.parametrize("model", ["jarvis-ko:gemma4-26b", "jarvis-ko:gemma4-12b"])
def test_local_reasoning_profile_leaves_fast_requests_and_overrides_alone(model):
    math = [Message(role=Role.USER, content="18분에 27분, 대기 8분이야. 몇 시에 나가?")]
    assert _thinking_options(model, math, 4096, {}) == {"think": True}
    assert _thinking_options(model, math, 6, {}) == {"think": False}
    assert _thinking_options(model, math, 4096, {"think": None}) == {}
    assert _thinking_options(model, math, 4096, {"think": False}) == {"think": False}
    assert _thinking_options("jarvis-ko:9b-v1", math, 4096, {}) == {"think": False}
    hello = [Message(role=Role.USER, content="안녕!")]
    assert _thinking_options(model, hello, 4096, {}) == {"think": False}


def test_term_for_direction_of_change_keeps_its_source_and_format():
    model = "jarvis-ko:gemma4-12b"
    question = "금속이 처음에는 액체였다가 고체가 됐어. 이 변화를 가리키는 표준 용어만 적어 줘."
    turns = [Message(role=Role.USER, content=question)]
    content = _chat_messages(model, turns)[-1]["content"]
    assert question in content and "처음 상태와 나중 상태" in content
    assert "응고" not in content and "융해" not in content
    assert _thinking_options(model, turns, 4096, {}) == {"think": True}
    assert _thinking_options(model, turns, 4096, {"think": False}) == {"think": False}
    for unrelated in ("구매 신청의 상태 변화 담당자 이름만.", "기체 실습 기록에 나온 조교 이름만."):
        messages = [Message(role=Role.USER, content=unrelated)]
        assert "처음 상태와 나중 상태" not in _chat_messages(model, messages)[-1]["content"]


def test_native_quantities_in_a_requested_calculation_preserve_the_record():
    model = "jarvis-ko:gemma4-12b"
    q = "예순 세 자루 중 여덟 자루를 빌려줬고 두 자루가 돌아왔어. 지금 있는 수를 숫자만 써 줘."
    turns = [Message(role=Role.USER, content=q)]
    message = _chat_messages(model, turns)[-1]["content"]
    assert q in message
    for reading in ("예순 세 자루 = 63자루", "여덟 자루 = 8자루", "두 자루 = 2자루"):
        assert reading in message
    assert "57자루" not in message
    for q in ("백 스물 세 자루 중 두 자루를 썼어. 숫자만.", "한 대학교에 세 개념이 등장해. 숫자만.",
              "발표 제목은 ‘쉰세 권과 두 장’이야. 제목만 써 줘."):
        assert "수량의 숫자 표기" not in _chat_messages(model, [Message(role=Role.USER, content=q)])[-1]["content"]


def test_with_explicit_runtime_kwargs() -> None:
    opts = _ollama_request_options(
        temperature=0.5,
        max_tokens=512,
        kwargs={"num_ctx": 64000, "num_gpu": 12},
    )
    assert opts["num_ctx"] == 64000
    assert opts["num_gpu"] == 12


def test_clock_format_only_repeats_a_time_that_the_draft_agrees_on():
    from openjarvis.engine.ollama import _checked_output

    model = "jarvis-ko:gemma4-12b"
    request = "공연 기록에는 21:40에 무대 정리를 시작했다고 적혀 있어.\n\n끝난 시각만 24시간제 HH:MM으로 써 줘."
    turns = [Message(role=Role.USER, content=request)]
    check = _checked_output(model, turns, {})
    payload = {"messages": [{"role": "user", "content": request}], "options": {"num_predict": 90}}
    echoed = "22:15\n" + request.split("\n")[0] + "\n22:15"
    revised = check.revision(payload, echoed, "stop", 40)
    assert revised["options"]["num_predict"] == 50 and revised["think"] is False
    assert check.prefer("22:15", "stop", echoed, "stop")
    assert not check.prefer("22:16", "stop", echoed, "stop")
    for draft in ("22:15", "22:15\n22:16", "22:15\n자료에 없는 두 번째 약속\n22:15", "30:99\n30:99"):
        assert check.revision(payload, draft, "stop", 40) is None
    assert check.revision(payload, echoed, "stop", 85) is None
    assert _checked_output(model, [Message(role=Role.USER, content="출발과 도착 시각만 HH:MM으로 써 줘.")], {}) is None
    assert _checked_output(model, turns, {"tools": [{}]}) is None


def test_single_field_revises_verbatim_source_echo_only_and_preserves_the_value():
    from openjarvis.engine.ollama import _checked_output

    model = "jarvis-ko:gemma4-12b"
    record = "야간 정비를 마치고 승인한 최종 작업 상태는 대기이다."
    request = "별도 보관한 검사 기록이다. " * 52 + "\n\n" + record + "\n\n장부에 있는 상태만 적어 줘."
    messages = [Message(role=Role.USER, content=request)]
    check = _checked_output(model, messages, {})
    payload = {"messages": [{"role": "user", "content": request}], "options": {"num_predict": 150}}
    for draft in ("대기\n\n"+record, "대기\n\n"+record+"\n대기", "대기\n대기"):
        assert check.revision(payload, draft, "stop", 60)
        assert check.prefer("대기", "stop", draft, "stop")
        assert not check.prefer("완료", "stop", draft, "stop")
    assert check.revision(payload, "대기\n\n"+record+"\n아직 승인을 받지 않았습니다.", "stop", 60) is None
    assert check.revision(payload, "대기\n완료", "stop", 60) is None
    assert check.revision(payload, "대기", "stop", 60) is None


@pytest.mark.parametrize("model", ["jarvis-ko:gemma4-26b", "jarvis-ko:gemma4-12b"])
def test_label_format_reminder_only_applies_to_explicit_final_requests(model):
    question = "녹음 담당 이름만."
    turns = [Message(role=Role.USER, content=question)]
    assert "입력 칸" in _chat_messages(model, turns)[-1]["content"]
    assert turns[-1].text == question
    assert _chat_messages("jarvis-ko:9b-v1", turns)[-1]["content"] == question
    city = [Message(role=Role.USER, content="이탈리아의 수도가 어디야? 도시 이름만 써 줘.")]
    assert "한국어 표기" in _chat_messages(model, city)[-1]["content"]
    mixed = "제목만 보면 뜻이 모호해. 두 문단으로 줄거리를 써 줘."
    prose = _chat_messages(model, [Message(role=Role.USER, content=mixed)])[-1]["content"]
    assert prose.startswith(mixed) and "본문을 끝까지" in prose and "입력 칸" not in prose
    clock = [Message(role=Role.USER, content="오후 2시부터 한 시간 동안이야. 끝 시각만 써줘.")]
    assert "24시간 표기" in _chat_messages(model, clock)[-1]["content"]
    names = "별명은 바다와 하루예요. 두 이름을 쉼표로 구분해서 적어 줘."
    encoded = _chat_messages(model, [Message(role=Role.USER, content=names)])
    assert encoded[-1]["content"].startswith(names) and "구분자" in encoded[-1]["content"]
    labeled = [Message(role=Role.USER, content="1일, 3일, 7일에 남긴 기록. " + names)]
    assert _thinking_options(model, labeled, 4096, {}) == {"think": False}


@pytest.mark.parametrize("model", ["jarvis-ko:gemma4-26b", "jarvis-ko:gemma4-12b"])
def test_long_korean_prose_checks_constraints_and_honors_explicit_thinking(model):
    numbers = "관찰한 사람은 36명 중 6명, 다음 주에는 48명 중 12명이야. "
    essay = [Message(role=Role.USER, content=numbers + "분석 결과를 네 문단으로 자세히 써 줘.")]
    assert _thinking_options(model, essay, 8192, {}) == {"think": True}
    assert _thinking_options(model, essay, 4096, {"think": True}) == {"think": True}
    assert _thinking_options(model, essay, 8192, {"think": False}) == {"think": False}
    costs = [Message(role=Role.USER, content="27권이 필요해. A는 최소 30권에 권당 1200원, B는 최소 20권에 권당 1500원이야. 실제 비용을 세 문단으로 비교해 줘.")]
    assert _thinking_options(model, costs, 8192, {}) == {"think": True}
    short = [Message(role=Role.USER, content="자료는 세 문단으로 나뉘어 있어. " + numbers + "합계만 써 줘.")]
    assert _thinking_options(model, short, 4096, {}) == {"think": True}
    words = [Message(role=Role.USER, content="서른 장에서 여섯 장을 빼고 두 장을 받았어. 숫자만 써 줘.")]
    assert _thinking_options(model, words, 4096, {}) == {"think": True}


def test_role_names_keep_their_last_syllable_and_ignore_unassigned_or_unrequested_roles():
    source = "담당자는 바다다. 작성자는 윤슬이다. 편집자는 미정이다. 진행자는 도담이다."
    hints = _role_name_hints(source + "\n\n담당자, 작성자, 편집자 이름을 쉼표로 구분해 줘.")
    assert "‘바다’" in hints and "‘윤슬’" in hints
    assert "미정" not in hints and "도담" not in hints


def test_first_unqualified_name_refers_to_assistant_but_a_follow_up_keeps_its_subject():
    model = "jarvis-ko:gemma4-12b"
    system = Message(role=Role.SYSTEM, content="당신의 이름은 솔비입니다.")
    bare = Message(role=Role.USER, content="이름만.")
    fresh = [system, bare]
    reminder = _chat_messages(model, fresh)[-1]["content"]
    assert "도우미 자신의 이름" in reminder and "솔비" not in reminder
    assert _thinking_options(model, fresh, 4096, {}) == {}
    assert _thinking_options(model, fresh, 4096, {"think": False}) == {"think": False}
    assert _thinking_options(model, fresh, 4096, {"tools": [{"type": "function"}]}) == {"think": False}
    prior = [system, Message(role=Role.USER, content="작품을 그린 사람의 필명은 하늬야."),
             Message(role=Role.ASSISTANT, content="확인했어요.")]
    assert "도우미 자신의 이름" not in _chat_messages(model, [*prior, bare])[-1]["content"]
    explicit = Message(role=Role.USER, content="너의 이름만 말해 줘.")
    assert "도우미 자신의 이름" in _chat_messages(model, [*prior, explicit])[-1]["content"]
    named = Message(role=Role.USER, content="포스터에 적힌 감독 이름만.")
    assert "도우미 자신의 이름" not in _chat_messages(model, [named])[-1]["content"]


@pytest.mark.parametrize("model", ["jarvis-ko:gemma4-26b", "jarvis-ko:gemma4-12b"])
def test_single_field_includes_short_source_and_final_correction(model):
    for source, expected in (
        ("서기는 바다다. 서기 이름만 적어 줘.", "바다"),
        ("결정문에 ‘낭독자는 새루다.’라고 썼어. 낭독자 이름만.", "새루"),
        ("교정자는 보라다.\n\n마지막 정정에서 교정자는 도담이다. 교정자 이름만.", "도담"),
    ):
        messages = _chat_messages(model, [Message(role=Role.USER, content=source)])
        assert f"의 이름은 ‘{expected}’" in messages[-1]["content"]
    assert not _role_name_hints("실제 필명은 세 글자 ‘미루다’야. 필명만.")


@pytest.mark.parametrize("model", ["jarvis-ko:gemma4-26b", "jarvis-ko:gemma4-12b"])
def test_comma_and_space_list_keeps_vowel_final_names_with_copula(model):
    text = "표제는 돌담이다. 교정자는 라다다. 보관함은 나무함이다.\n\n제목, 교정자 이름, 보관함 이름 순서로 쉼표와 공백으로 구분한 한 줄만 써 줘."
    turns = [Message(role=Role.USER, content=text)]
    result = _chat_messages(model, turns)[-1]["content"]
    assert "교정자의 이름은 ‘라다’" in result
    assert _thinking_options(model, turns, 8192, {}) == {"think": False}
    literal = "이름 칸에 세 글자 ‘라다다’라고 등록했어.\n\n등록된 이름만 써 줘."
    assert not _role_name_hints(literal)


@pytest.mark.parametrize("model", ["jarvis-ko:gemma4-26b", "jarvis-ko:gemma4-12b"])
def test_science_observation_uses_supplied_facts_for_short_and_long_answers(model):
    for question in ("이 관찰에서 어떤 결론을 낼 수 있을까?", "실험 결과를 두 문단으로 해석해 줘."):
        messages = _chat_messages(model, [Message(role=Role.USER, content=question)])
        assert "직접 재지 않은 값" in messages[-1]["content"]


def test_default_num_ctx_when_omitted(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("JARVIS_NUM_CTX", "24576")
    opts = _ollama_request_options(
        temperature=0.7,
        max_tokens=1024,
        kwargs={},
    )
    assert opts["num_ctx"] == 24576
    assert "num_gpu" not in opts


def test_single_comparison_uses_source_objects_and_tracks_the_questioned_factor():
    model = "jarvis-ko:gemma4-12b"
    observation = "과학 시간에 필름 두 장을 겹쳐 보았어. 한 번 해 본 이 결과에서 어디까지 말할 수 있을까?"
    text = _chat_messages(model, [Message(role=Role.USER, content=observation)])[-1]["content"]
    assert "도구 이름을 그대로" in text and "중간 과정" in text
    assert "두 수준으로 바꾸고" not in text
    question = "실험에서 종이 다리 두 개를 비교했어. 주름의 폭 때문이라고 봐도 될까? 다음 실험 방법도 알려 줘."
    text = _chat_messages(model, [Message(role=Role.USER, content=question)])[-1]["content"]
    assert "‘주름의 폭 때문이라고 봐도 될까’" in text and "두 수준으로 바꾸고" in text
    definition = "과학 시간에 배운 진동수의 단위는 뭐야?"
    assert _chat_messages(model, [Message(role=Role.USER, content=definition)])[-1]["content"] == definition


@pytest.mark.parametrize("claim", ["코일의 간격 때문이라는 의견이 있어", "전선의 길이가 원인이라는 의견이 있어"])
def test_reported_scientific_hypothesis_keeps_the_named_factor(claim):
    model = "jarvis-ko:gemma4-12b"
    question = f"코일 간격과 전선 길이가 다른 장치를 비교했어. {claim}. 다음 실험을 제안해 줘."
    message = _chat_messages(model, [Message(role=Role.USER, content=question)])[-1]["content"]
    assert f"‘{claim}’" in message and "두 수준으로 바꾸고" in message


@pytest.mark.parametrize("question", ["당신의 이름이 뭔가요?", "너 이름이 뭐야?", "혹시 이름은 무엇입니까?", "이름?"])
def test_casual_identity_question_uses_the_trained_native_mode(question):
    model = "jarvis-ko:gemma4-12b"
    messages = [Message(role=Role.USER, content=question)]
    assert "도우미 자신의 이름" in _chat_messages(model, messages)[-1]["content"]
    assert _thinking_options(model, messages, 4096, {}) == {}


def test_casual_name_question_preserves_the_subject_in_history_and_other_people():
    model = "jarvis-ko:gemma4-12b"
    prior = [Message(role=Role.ASSISTANT, content="이 우편물은 대현 씨 앞으로 왔어요.")]
    for question in ("이름?", "글쓴이 이름이 뭔가요?", "당신의 고양이 이름이 뭐야?"):
        messages = [*prior, Message(role=Role.USER, content=question)]
        assert "도우미 자신의 이름" not in _chat_messages(model, messages)[-1]["content"]
    explicit = [*prior, Message(role=Role.USER, content="네 이름이 뭐야?")]
    assert _thinking_options(model, explicit, 4096, {}) == {}


def test_faithful_style_edit_and_action_clarification_preserve_the_source():
    model = "jarvis-ko:gemma4-12b"
    for question, instruction in (
        ("‘덮개를 올려’를 손님용 존댓말 한 문장으로 고쳐 줘.", "원문에 쓰인 물건 이름"),
        ("‘천으로 닦아 줘’가 천 대신 붓으로 칠하라는 뜻이야?", "실제로 사용하는 대상"),
    ):
        text = _chat_messages(model, [Message(role=Role.USER, content=question)])[-1]["content"]
        assert text.startswith(question) and instruction in text
    plain = "존댓말이라는 단어의 뜻은 뭐야?"
    assert _chat_messages(model, [Message(role=Role.USER, content=plain)])[-1]["content"] == plain


def test_long_notice_keeps_each_requested_time_material_and_next_action():
    model = "jarvis-ko:gemma4-12b"
    notice = "다음 기록을 안내문 세 문단으로 정리해 줘. 일시와 준비물, 보관 한도와 가득 찼을 때의 처리를 담아."
    text = _chat_messages(model, [Message(role=Role.USER, content=notice)])[-1]["content"]
    assert all(term in text for term in ("최종 날짜와 시작 시각", "물건 이름을 각각", "구체적인 다음 행동"))
    story = "겨울 산책을 세 문단으로 써 줘."
    assert "추가 준비물" not in _chat_messages(model, [Message(role=Role.USER, content=story)])[-1]["content"]


def test_lengthy_literal_field_ignores_numeric_distractors_and_keeps_ranking_reasoning():
    model = "jarvis-ko:gemma4-12b"
    records = "13쪽에서 27장과 46장을 다시 확인했고 담당자는 노주다. " * 27
    exact = [Message(role=Role.USER, content=records + "\n\n현재 담당자 이름만 써 줘.")]
    calculated = [Message(role=Role.USER, content=records + "\n\n합계를 계산해 점수가 가장 높은 사람 이름만 써 줘.")]
    assert _thinking_options(model, exact, 4096, {}) == {"think": False}
    assert _thinking_options(model, calculated, 4096, {}) == {"think": True}
    assert _thinking_options(model, exact, 4096, {"think": True}) == {"think": True}
    assert _thinking_options("jarvis-ko:gemma4-26b", exact, 4096, {}) == {"think": True}


def test_choice_wording_enables_reasoning_but_preserves_recorded_selections():
    model = "jarvis-ko:gemma4-12b"
    records = ("공방의 달력과 사용 가능 시간을 확인한 기록이다. " * 42) + "\n\n"
    for task in ("조건을 모두 충족하는 공방 이름만 써 줘.", "이 기준으로 고를 공방 이름만."):
        turns = [Message(role=Role.USER, content=records + task)]
        assert _thinking_options(model, turns, 4096, {}) == {"think": True}
        assert "각 후보" in _chat_messages(model, turns)[-1]["content"]
        assert _thinking_options(model, turns, 4096, {"think": False}) == {"think": False}
    recorded = [Message(role=Role.USER, content=records + "이미 선택한 공방 이름만 알려 줘.")]
    assert _thinking_options(model, recorded, 4096, {}) == {"think": False}
    assert "각 후보" not in _chat_messages(model, recorded)[-1]["content"]


def test_source_notice_drafts_one_sentence_and_keeps_requested_values():
    from openjarvis.engine.ollama import _single_sentence_rewrite

    model = "jarvis-ko:gemma4-12b"
    task = "작업장 입구 안내문을 한 문장, 120자 이상으로 써 줘. 기록에 나온 시간도 담아 줘."
    messages = [Message(role=Role.USER, content="바닥에 칠한 풀이 마르려면 7분 기다려야 한다.\n\n" + task)]
    assert _thinking_options(model, messages, 4096, {}) == {"think": False}
    assert _thinking_options(model, messages, 4096, {"think": True}) == {"think": True}
    enriched = _chat_messages(model, messages)[-1]["content"]
    assert "내용에 필요한 수치와 단위" in enriched and "접속 어미" in enriched
    for question in ("창구별 요금을 계산해서 공지 한 문장으로 써 줘.",
                     "실험 원인을 분석해 연결된 한 문장으로 적어 줘.",
                     "안내문을 열한 문장으로 써 줘.", "안내문을 11문장으로 써 줘.",
                     "청중별로 안내 문구를 한 문장씩 써 줘."):
        assert not _single_sentence_rewrite(question)


def test_scoped_source_quotes_only_when_the_writer_distinguishes_other_cases():
    from openjarvis.engine.ollama import _scoped_source_passages

    opening = "두 연습실의 조율 일지입니다. 별첨은 다른 공연장의 사례입니다."
    one, two = "첫 조율은 오후 네 시에 끝났다.", "마지막 조율은 같은 날 오후 여섯 시에 끝났다."
    unrelated = "대기실에서 확인한 바닥과 커튼 색상을 따로 기록했다. " * 16
    sections = [opening, "별첨 1. " + unrelated, one, "별첨 2. " + unrelated, two, "두 조율 시간을 알려 줘."]
    source = "\n\n".join(sections)
    assert _scoped_source_passages(source) == one + "\n\n" + two
    assert not _scoped_source_passages(source.replace(sections[-1], "별첨과 본문의 차이를 알려 줘."))
    assert not _scoped_source_passages(source.replace(opening, "별첨은 참고용이 아니며 반드시 반영해야 한다."))
    assert not _scoped_source_passages(source.replace(opening, "아래는 조율 일지입니다."))
    turn = [Message(role=Role.USER, content=source)]
    sent = _chat_messages("jarvis-ko:gemma4-12b", turn)[-1]["content"]
    assert sent.startswith(source) and one + "\n\n" + two in sent[len(source):]
    assert _chat_messages("qwen3:8b", turn)[-1]["content"] == source


def test_minimum_length_revision_honors_upper_limit_spaces_and_total_budget():
    from openjarvis.engine.ollama import _notice_revision, _requested_length

    limits = _requested_length("공백 제외 55자 이상 최대 76자로 안내문을 한 문장 써 줘.")
    assert limits.minimum == 55 and limits.maximum == 76 and limits.count("초록 띠") == 3
    payload = {"messages": [{"role":"user","content":"초록 띠 앞에서 기다려 주세요."}],
               "options":{"num_predict":150, "temperature":.7}, "think":False}
    short = "앞에서 기다려 주세요."
    revised = _notice_revision(payload, limits, short, "stop", 36)
    assert short in revised["messages"][-1]["content"] and "55자 이상 76자 이하" in revised["messages"][-1]["content"]
    assert revised["options"] == {"num_predict":114, "temperature":.7} and revised["think"] is False
    assert payload["options"]["num_predict"] == 150 and short != payload["messages"][-1]["content"]
    assert _notice_revision(payload, limits, "가"*59 + ".", "stop", 36) is None
    assert _notice_revision(payload, limits, "", "length", 149) is None


@pytest.mark.asyncio
async def test_checked_notice_keeps_only_one_draft_in_sync_plain_and_rich_streams():
    import json
    import httpx
    from openjarvis.engine.ollama import OllamaEngine

    model = "jarvis-ko:gemma4-12b"
    question = "자료를 바탕으로 55자 이상인 전시 안내문 한 문장을 써 줘."
    turns = [Message(role=Role.USER, content=question)]
    original = "낮은 문 앞에서 기다려 주세요."
    corrected = "가구를 옮기는 동안 통로가 좁아지므로 방문객은 낮은 문 앞의 파란 선에서 기다리다가 직원이 초록 천을 들어 보이면 한 사람씩 들어와 주세요."
    assert len(corrected) >= 55
    queries = []

    def handle(request):
        payload = json.loads(request.content)
        queries.append(payload)
        revision = len(queries) % 2 == 0
        answer = corrected if revision else original
        count = 22 if revision else 12
        data = dict(model=model, message=dict(role="assistant",content=answer),
                    done=True, done_reason="stop", prompt_eval_count=40, eval_count=count)
        return httpx.Response(200, text=json.dumps(data,ensure_ascii=False)+"\n")

    engine = OllamaEngine(host="http://notice.local:11434")
    engine._client.close()
    engine._client = httpx.Client(transport=httpx.MockTransport(handle),base_url="http://notice.local:11434")
    async_client = httpx.AsyncClient(transport=httpx.MockTransport(handle),base_url="http://notice.local:11434")
    try:
        engine._get_async_client = lambda: async_client
        result = engine.generate(turns,model=model,max_tokens=512)
        assert result["content"] == corrected and result["usage"]["completion_tokens"] == 34
        text = "".join([s async for s in engine.stream(turns,model=model,max_tokens=512)])
        assert text == corrected
        rich = [c async for c in engine.stream_full(turns,model=model,max_tokens=512)]
        assert "".join(c.content or "" for c in rich) == corrected and rich[-1].finish_reason == "stop"
        assert rich[-1].usage["completion_tokens"] == 34
        assert len(queries)==6
        for i in (1,3,5):
            assert queries[i]["options"]["num_predict"] == 500 and original in queries[i]["messages"][-1]["content"]
    finally:
        await async_client.aclose()
        engine.close()


def test_ordered_procedure_distinguishes_precedence_from_a_plain_list():
    model = "jarvis-ko:gemma4-12b"
    procedure = "점검한 뒤 봉인하고 나서 운송해. 작업 이름을 수행 순서대로 쉼표로 구분해 줘."
    messages = [Message(role=Role.USER, content=procedure)]
    assert _thinking_options(model, messages, 4096, {}) == {"think": True}
    assert "딱 한 번" in _chat_messages(model, messages)[-1]["content"]
    assert _thinking_options(model, messages, 4096, {"think": False}) == {"think": False}
    assert _thinking_options(model, messages, 4096, {"tools": ["search"]}) == {"think": False}


def test_document_names_read_the_complete_instruction_for_prose():
    model = "jarvis-ko:gemma4-12b"
    source = "인계 기록. 최종 확인자는 가온라다이다. 작성자는 현선이다."
    task = "세 문단, 240자 이상으로 써. 셋째 문단에는 확인자와 점검 절차를 담아. 제목은 빼 줘."
    message = _chat_messages(model, [Message(role=Role.USER, content=source + "\n\n" + task)])[-1]["content"]
    assert "인명 철자는 ‘가온라다’" in message and "인명 철자는 ‘현선’" not in message


def test_multiple_clock_values_and_unordered_labels_keep_the_requested_output():
    model = "jarvis-ko:gemma4-12b"
    context = "각 열에는 실제 진행 기록만 남겼다. " * 45
    question = context + "\n\n시작 시각과 종료 시각을 24시간제 HH:MM으로 표시한 표를 써 줘."
    encoded = _chat_messages(model, [Message(role=Role.USER, content=question)])[-1]["content"]
    assert "최종 시각만" not in encoded
    question = context + "\n\n작업 순서와 관계없이 담당자 이름을 쉼표로 구분해 줘."
    encoded = _chat_messages(model, [Message(role=Role.USER, content=question)])[-1]["content"]
    assert "구분자" in encoded and "시작부터 마지막 동작까지" not in encoded


def test_long_document_budget_requires_a_requested_prose_answer():
    from openjarvis.learning.routing.complexity import adjust_tokens_for_model

    passage = "회의 때 안내문을 세 문단으로 썼다고 보고했다. " * 40
    q = passage + "\n\n다음 교대자가 읽게 네 문단, 320자 이상으로 써 줘."
    model = "jarvis-ko:gemma4-12b"
    assert adjust_tokens_for_model(4096, model, query=q) == 8192
    assert adjust_tokens_for_model(4096, model, query=passage + "\n\n현재 장소 이름만 적어 줘.") == 4096
    assert adjust_tokens_for_model(4096, "jarvis-ko:gemma4-26b", query=q) == 4096
    assert adjust_tokens_for_model(16384, model, query=q) == 16384


def test_requested_output_length_also_applies_to_short_prompts():
    from openjarvis.learning.routing.complexity import adjust_tokens_for_model

    model = "jarvis-ko:gemma4-12b"
    for query in ("안내 문구를 서로 연결된 긴 문장 하나로, 90자 이상으로 써 줘.",
                  "오래된 지도를 돌려준 이야기를 네 문단으로 써 줘."):
        assert adjust_tokens_for_model(4096, model, query=query) == 8192
    assert adjust_tokens_for_model(4096, model, query="그 책 제목만 알려 줘.") == 4096


def test_labels_distinguish_korean_copula_from_literal_name_fields():
    model = "jarvis-ko:gemma4-12b"
    source = "  명부의 낭독자는 라무다다. 원고 제목은 별잠이다. 별명 칸 = 토라다다."
    task = "원고 제목, 낭독자 이름, 별명을 쉼표와 공백으로 구분해 줘."
    message = Message(role=Role.USER, content=source+"\n\n"+task)
    result = _chat_messages(model, [message])[-1]["content"]
    assert "낭독자는 “라무다”입니다." in result and "별명 칸 = 토라다다." in result
    assert "라 · 무 · 다" in result and task in result
    quote = Message(role=Role.USER, content=source+"\n\n낭독자를 소개하는 문장 전체를 그대로 인용해 줘.")
    assert _chat_messages(model, [quote])[-1]["content"].startswith(source)


def test_last_turn_explicit_replacement_keeps_particles_outside_the_name():
    model = "jarvis-ko:gemma4-12b"
    history = [Message(role=Role.USER, content="무대 감독은 이해민이에요."),
               Message(role=Role.ASSISTANT, content="무대 감독을 확인했어요.")]
    for change, name in (("세로미로 바꿔.", "세로미"), ("별솔로 정정해.", "별솔"),
                         ("‘가루다’로 변경해.", "가루다"), ("미담으로 교체해.", "미담")):
        message = Message(role=Role.USER, content=f"감독을 {change} 변경된 감독 이름만 알려 줘.")
        result = _chat_messages(model, [*history,message])[-1]["content"]
        assert f"새 값 | {name} |" in result
    retained = Message(role=Role.USER, content="감독을 보라로 바꾸지 마. 기존 감독 이름만 알려 줘.")
    assert "새 값 |" not in _chat_messages(model,[*history,retained])[-1]["content"]


def test_counts_and_proportions_keep_the_requested_denominators():
    query = "첫 문단에는 각 날의 실제 인원, 다음 문단에는 비율을 적어 줘."
    result = _chat_messages("jarvis-ko:gemma4-12b", [Message(role=Role.USER, content=query)])[-1]["content"]
    assert "전체 수와 그중에 해당한 수" in result


def test_a_single_measurement_requests_evidence_even_without_science_vocabulary():
    model = "jarvis-ko:gemma4-12b"
    prompt = ("종이 두 장에 동전을 한 번씩 떨어뜨렸어. 하나는 2초, 다른 하나는 3초 동안 흔들렸어. "
              "이 기록에서 어떤 결론을 낼 수 있을까? 두 문단으로 알려 줘.")
    answer = _chat_messages(model,[Message(role=Role.USER,content=prompt)])[-1]["content"]
    assert "직접 재지 않은 값" in answer and "직접 확인하지 않은 물리적 조건" in answer
    prompt = "서기의 회의 기록에서 어떤 결론을 냈는지 알려 줘."
    assert "물리적 조건" not in _chat_messages(model,[Message(role=Role.USER,content=prompt)])[-1]["content"]


def test_26b_uses_the_visible_answer_budget_for_a_small_empirical_record():
    model = "jarvis-ko:gemma4-26b"
    source = ("손수레 두 대를 한 번씩 밀었더니 둘째가 더 멀리 갔어. 미는 힘은 재지 않았어. "
              "이 기록에서 어떤 결론을 낼 수 있을까? 두 문단으로 써 줘.")
    messages = [Message(role=Role.USER,content=source)]
    assert _thinking_options(model,messages,4096,{}) == {"think": False}
    assert _thinking_options(model,messages,4096,{"think": True}) == {"think": True}
    assert "직접 재지 않은 값" in _chat_messages(model,messages)[-1]["content"]
    statistics = [Message(role=Role.USER,content=source+" 신뢰 구간도 계산해 줘.")]
    assert _thinking_options(model,statistics,4096,{}) == {"think": True}


def test_experiment_keeps_the_proposed_factor_and_unknown_control_separate():
    model = "jarvis-ko:gemma4-12b"
    prompt = ("둘째 날만 천을 덮었고 방의 온도는 기록하지 않았어. 천을 덮은 게 차이의 원인이라고 "
              "볼 수 있을까? 다음 관찰 방법도 알려 줘.")
    message = _chat_messages(model,[Message(role=Role.USER,content=prompt)])[-1]["content"]
    assert "바꿀 조건은 ‘천을 덮은 것’" in message
    assert "재지 않은 항목은 ‘방의 온도’" in message
    assert "|" not in message


def test_interpretation_keeps_multiple_explicitly_unmeasured_conditions():
    prompt = ("두 수레를 한 번씩 굴렸더니 둘째 수레가 더 멀리 갔어. "
              "바퀴의 공기압과 수레에 실린 무게는 재지 않았어. "
              "이 기록에서 어떤 결론을 낼 수 있을까? 두 문단으로 써 줘.")
    messages = [Message(role=Role.USER, content=prompt)]
    result = _chat_messages("jarvis-ko:gemma4-12b", messages)[-1]["content"]
    assert "자료에서 직접 재지 않았다고 밝힌 조건 | 바퀴의 공기압과 수레에 실린 무게 |" in result


def test_switching_the_hypothesis_swaps_the_control():
    for conditions in ("막대의 길이와 받침대의 높이가 둘 다 달랐어.",
                       "막대의 길이가 달랐고, 받침대의 높이도 달랐어."):
        for vary, hold in (("막대의 길이", "받침대의 높이"), ("받침대의 높이", "막대의 길이")):
            prompt = (f"두 번 실험했어. {conditions} {vary} 때문이라는 의견이 있어. "
                      "지금 내릴 수 있는 결론과 이 의견을 확인할 다음 실험 한 가지를 알려 줘.")
            messages = [Message(role=Role.USER, content=prompt)]
            result = _chat_messages("jarvis-ko:gemma4-12b", messages)[-1]["content"]
            assert f"바꿀 조건은 ‘{vary}’" in result
            assert f"‘{hold}’ 조건은 두 경우에서 같게 유지" in result


def test_local_12b_formats_explicit_unit_results_and_reuses_numbered_instructions():
    model = "jarvis-ko:gemma4-12b"
    price = [Message(role=Role.USER, content="인쇄한 엽서 아홉 장의 총액만 원 단위로 적어 줘.")]
    assert "최종 수치와 요청한 단위만" in _chat_messages(model, price)[-1]["content"]
    question = Message(role=Role.USER, content="2번 어떻게 만들어? 두 사람이 사용할 거야.")
    exchange = [Message(role=Role.ASSISTANT, content="1. 천 주머니\n2. 종이 등"), question]
    assert _thinking_options(model, exchange, 4096, {}) == {"think": True}
    assert _thinking_options(model, exchange, 4096, {"think": False}) == {"think": False}
    assert "최종 수치와 요청한 단위만" not in _chat_messages("qwen3:8b", price)[-1]["content"]


def test_surface_measurements_stay_conditional_and_cite_the_reported_observation():
    model = "jarvis-ko:gemma4-12b"
    q = ("창밖에 있던 렌즈를 안에 들인 뒤 한 번 살폈더니 차가운 렌즈에서만 김이 서린 것이 보였어. "
         "이 기록에서 어떤 결론을 낼 수 있을까? 두 문단으로 써 줘.")
    messages = [Message(role=Role.USER, content=q)]
    content = _chat_messages(model,messages)[-1]["content"]
    assert "이슬점은 주변 공기의 수증기가 포화되는 온도 기준" in content
    assert "첫 문단에서 직접 본 결과는 원문의" in content
    assert _thinking_options(model,messages,4096,{}) == {"think":False}
    unrelated = [Message(role=Role.USER,content="공연이 끝나고 창문에 김이 서린 장면을 묘사해 줘.")]
    assert "온도 기준" not in _chat_messages(model,unrelated)[-1]["content"]


def test_length_plan_respects_ranges_and_individual_paragraph_requests():
    from openjarvis.engine.ollama import _prose_length_guidance
    ranged = _prose_length_guidance("세 문단, 300자 이상 320자 이하로 써 줘.")
    assert "약 310자" in ranged and "3개 문단" in ranged
    assert "하나당 약 120자" in _prose_length_guidance("각 문단마다 최소 100자로 써 줘.")
    assert not _prose_length_guidance("150자 이상으로 적지 마.")
    assert not _prose_length_guidance("200자 이내로 써 줘.")


def test_factual_revision_preserves_the_requested_length_and_requires_a_revision_request():
    model = "jarvis-ko:gemma4-12b"
    for instruction, expected in (
        ("주판은 시계라는 말을 사실에 맞는 설명 한 문장으로 고쳐 줘.", "정확한 한 문장"),
        ("주판은 시계라는 말을 사실에 맞게 두 문단으로 바꿔 줘.", "요청한 분량과 형식"),
    ):
        messages = [Message(role=Role.USER, content=instruction)]
        assert expected in _chat_messages(model, messages)[-1]["content"]
        assert _thinking_options(model, messages, 4096, {}) == {"think": True}
        assert _thinking_options(model, messages, 4096, {"think": False}) == {"think": False}
    ordinary = "사실에 맞게 기록하는 사람도 있어."
    assert _chat_messages(model, [Message(role=Role.USER, content=ordinary)])[-1]["content"] == ordinary
    fiction = "이 소설 속 묘사를 일부러 사실에 맞지 않게 바꿔 줘."
    assert _chat_messages(model, [Message(role=Role.USER, content=fiction)])[-1]["content"] == fiction


def test_spelling_clarification_obeys_the_requested_number_of_questions():
    model = "jarvis-ko:gemma4-12b"
    source = "물건 이름에 오타가 있는 것 같아. "
    for ending, expected in (("확인 질문 하나만 해 줘.", "의문문 한 개"),
                             ("확인 질문 두 개를 해 줘.", "요청한 질문 개수")):
        messages = [Message(role=Role.USER, content=source + ending)]
        assert expected in _chat_messages(model, messages)[-1]["content"]
    ordinary = source + "수정하기 전에 글 전체를 읽어 줘."
    assert "가까우면서" not in _chat_messages(model, [Message(role=Role.USER, content=ordinary)])[-1]["content"]


def test_profile_context_defaults_preserve_other_models(monkeypatch):
    monkeypatch.delenv("JARVIS_NUM_CTX", raising=False)
    for model, context in (("jarvis-ko:gemma4-12b", 20480), ("jarvis-ko:gemma4-26b", 16384), ("qwen3:8b", 16384)):
        opts = _ollama_request_options(model=model, temperature=.35, max_tokens=12288, kwargs={})
        assert opts["num_ctx"] == context
        assert opts["num_predict"] == 12288


def test_quote_subtotals_keep_units_fees_and_eligibility_separate():
    from openjarvis.engine.ollama import _quote_subtotals
    first = "갈대상회는 개당 2,400원, 최소 30개이고 배송비는 4000원이다."
    second = "모과상회는 1개에 3,000원이며 최소 주문량은 10개이다."
    source = "필요 수량은 21개다.\n\n" + first + "\n\n" + second
    request = "납기와 배송비를 고려해 업체를 선택해 줘."
    details = _quote_subtotals(source, request)
    assert "30개 × 2,400원 = 72,000원" in details
    assert "21개 × 3,000원 = 63,000원" in details
    assert "배송비" in details and "갈대상회" not in details and "모과상회" not in details
    message = Message(role=Role.USER, content=source + "\n\n" + request)
    actual = _chat_messages("jarvis-ko:gemma4-12b", [message])[-1]["content"]
    assert actual.startswith(message.content) and details in actual
    assert details not in _chat_messages("qwen3:8b", [message])[-1]["content"]
    assert not _quote_subtotals(source, "가게 이름의 표기만 확인해 줘.")
    for ambiguous in (source + " 다음 날은 8개가 필요하다.", source.replace("최소 30개", "최소 30상자"),
                      source + " 구간별 요금이 별도로 적용된다.", source.replace("2,400원", "2,400원부터"),
                      source.replace("최소 30개", "최소 20~30개"), source.replace("1개에", "1상자에")):
        assert not _quote_subtotals(ambiguous, request)


def test_profile_context_honors_environment_and_request_overrides(monkeypatch):
    monkeypatch.setenv("JARVIS_NUM_CTX", "24576")
    opts = _ollama_request_options(model="jarvis-ko:gemma4-12b", temperature=.35, max_tokens=12288, kwargs={})
    assert opts["num_ctx"] == 24576
    explicit = _ollama_request_options(model="jarvis-ko:gemma4-12b", temperature=.35, max_tokens=12288, kwargs={"num_ctx": 32768})
    assert explicit["num_ctx"] == 32768
    monkeypatch.setenv("JARVIS_NUM_CTX", "invalid")
    fallback = _ollama_request_options(model="jarvis-ko:gemma4-12b", temperature=.35, max_tokens=12288, kwargs={})
    assert fallback["num_ctx"] == 20480
