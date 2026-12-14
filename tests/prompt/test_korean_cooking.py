from openjarvis.prompt.korean_cooking import _next_instruction, cooking_reference, with_cooking_reference


def test_recommendation_followed_by_one_serving():
    messages = [
        {"role":"assistant","content":"1. 된장국\n2. 콩나물국\n3. **소고기뭇국**"},
        {"role":"user","content":"세 번째는 어떻게 만들어? 혼자 먹을 양이야."},
    ]
    reference = cooking_reference(messages)
    assert "소고기 60g" in reference and "무 80g" in reference
    assert "콩나물" not in reference


def test_keeps_user_system_and_other_models_without_mutation():
    turns = [
        {"role":"system","content":"영어로 대답하세요."},
        {"role":"user","content":"시금치 한 손목이라는 표현을 고쳐줘."},
    ]
    with_facts = with_cooking_reference("jarvis-ko:9b-v1", turns)
    assert with_facts[0]["content"].startswith(turns[0]["content"])
    assert "한 줌" in with_facts[0]["content"]
    assert turns[0]["content"] == "영어로 대답하세요."
    assert with_cooking_reference("qwen3.5:2b", turns) is turns


def test_next_step_uses_last_dish_in_the_most_recent_list():
    question = {"role": "user", "content": "끝에 말한 걸 해볼래. 불에 올린 뒤에 뭘 하면 돼?"}
    previous = {"role": "assistant", "content": "1. 두부찌개\n2. 달걀말이"}
    assert "선택한 요리 달걀말이." in cooking_reference([previous, question])
    replacement = {"role": "assistant", "content": "1. 달걀말이\n2. 두부찌개"}
    assert "선택한 요리 두부찌개." in cooking_reference([previous, question, replacement, question])
    assert not cooking_reference([{"role": "assistant", "content": "1. 종이배\n2. 풍차"}, question])


def test_completed_action_returns_only_the_following_step_or_defers_if_ambiguous():
    method = "채소를 씻는다. 물을 냄비에 붓는다. 불을 줄여서 익힌다."
    assert _next_instruction("물을 넣은 ", method) == "불을 줄여서 익힌다."
    assert _next_instruction("채소를 헹군 ", method) == "물을 냄비에 붓는다."
    assert not _next_instruction("물을 넣은 ", method + " 나머지 물을 넣는다.")
    assert not _next_instruction("나머지 물을 넣은 ", method)


def test_skips_unrelated_tasks_and_unavailable_menu():
    previous = {"role":"assistant","content":"1. 미역국\n2. 수제비"}
    for question in (
        "3번 어떻게 만들어?", "점심시간에 읽을 책 추천해 줘.", "저녁 날씨에 맞는 옷차림 추천해줘.",
        "‘시금치 한 줌을 넣어요’를 번역해 줘.", "미역국과 콩나물국의 재료를 비교해 줘.",
    ):
        assert cooking_reference([previous, {"role":"user","content":question}]) == ""
