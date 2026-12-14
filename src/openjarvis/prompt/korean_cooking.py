"""Supply the local Korean chat model with relevant home-cooking references."""

import re

# One serving. Aliases point to the same recipe instead of distinct menu items.
_RECIPES = {
    "소고기뭇국": ("소고기 60g, 무 80g, 물 400mL, 국간장 1작은술, 대파 조금", "무는 얇게 썰고 소고기는 한입 크기로 썬다. 냄비에 소고기를 볶다가 무와 물을 넣는다. 소고기가 속까지 익고 무가 부드러워지면 국간장과 대파를 넣는다."),
    "미역국": ("마른미역 3g, 물 400mL, 참기름 1작은술, 국간장 1작은술", "미역을 물에 불려 헹구고 먹기 좋게 자른다. 참기름에 잠깐 볶다가 물을 부어 끓인다. 미역이 부드러워지고 국물이 우러나면 국간장으로 간한다."),
    "두부미역국": ("마른미역 3g, 두부 80g, 물 400mL, 참기름 1작은술, 국간장 조금", "불린 미역을 씻고 잘라 참기름에 볶는다. 물을 부어 미역이 부드러워지도록 끓인다. 두부를 썰어 넣고 한소끔 끓여 국간장으로 간한다."),
    "콩나물국": ("콩나물 한 줌, 물 400mL, 대파 조금, 국간장 1작은술", "콩나물을 씻어 냄비에 물과 함께 담는다. 뚜껑을 연 채 콩나물이 익을 때까지 끓인다. 국간장으로 간을 맞추고 대파를 넣는다."),
    "김치콩나물국": ("콩나물 한 줌, 배추김치 1/3컵, 물 400mL, 대파 조금", "김치를 작게 썰어 물과 함께 먼저 끓인다. 씻은 콩나물을 넣고 뚜껑을 연 채 익힌 뒤 대파를 넣는다."),
    "배추된장국": ("알배추 잎 3장, 된장 2작은술, 물 400mL, 다진 마늘 조금", "배추를 씻어 한입 크기로 썬다. 끓는 물에 된장을 풀고 배추와 다진 마늘을 넣는다. 배추 줄기가 부드러워질 때까지 끓인다."),
    "시금치된장국": ("시금치 한 줌, 된장 2작은술, 물 400mL, 다진 마늘 조금", "시금치를 다듬고 잘 씻는다. 끓는 물에 된장을 풀고 시금치와 마늘을 넣는다. 시금치가 부드러워지면 불을 끈다."),
    "애호박된장국": ("애호박 1/4개, 양파 1/4개, 물 350mL, 된장 2작은술", "애호박과 양파를 먹기 좋게 썬다. 끓는 물에 된장을 풀고 채소를 넣는다. 애호박이 부드러워지면 불을 끈다."),
    "된장국": ("두부 80g, 대파 조금, 물 350mL, 된장 2작은술", "두부를 한입 크기로 썬다. 끓는 물에 된장을 풀고 두부를 넣어 끓인다. 대파를 송송 썰어 넣고 마무리한다."),
    "된장찌개": ("두부 100g, 애호박 1/4개, 양파 1/4개, 물 300mL, 된장 1큰술", "양파, 애호박, 두부를 썬다. 물에 된장을 풀고 양파와 애호박을 넣어 끓인다. 채소가 익으면 두부를 넣고 한소끔 더 끓인다."),
    "맑은두붓국": ("두부 100g, 무 50g, 물 400mL, 대파 조금, 소금 약간", "얇게 썬 무를 물에 넣고 끓인다. 깍둑썰기한 두부를 넣고 무가 부드러워질 때까지 끓인다. 대파를 넣고 소금으로 간한다."),
    "두부찌개": ("두부 150g, 양파 1/4개, 대파 조금, 물 300mL, 국간장 1작은술, 고춧가루 조금", "두부를 도톰하게 썰고 양파는 채 썬다. 냄비에 물, 국간장, 고춧가루와 양파를 넣고 끓인다. 두부와 대파를 넣어 양념 맛이 배도록 조금 더 끓인다."),
    "김치찌개": ("배추김치 1/2컵, 두부 80g, 양파 1/4개, 물 350mL, 식용유 조금", "김치를 썰어 기름을 조금 두른 냄비에서 볶는다. 양파와 물을 넣고 김치가 부드러워질 때까지 끓인다. 두부를 썰어 넣고 한소끔 더 끓인다."),
    "대파달걀국": ("달걀 1개, 대파 조금, 물 350mL, 국간장 1작은술", "달걀을 그릇에 깨서 풀고 대파는 얇게 썬다. 물에 국간장과 대파를 넣어 끓인다. 달걀물을 가늘게 부어 달걀이 익으면 불을 끈다."),
    "어묵국": ("어묵 1장, 무 50g, 물 400mL, 국간장 1작은술, 대파 조금", "무를 얇게 썰어 물과 함께 끓인다. 무가 반쯤 익으면 먹기 좋게 썬 어묵을 넣고 끓인다. 국간장으로 간하고 대파를 넣는다."),
    "버섯들깨탕": ("느타리버섯 한 줌, 양파 1/4개, 물 350mL, 들깻가루 1큰술, 국간장 조금", "버섯을 찢고 양파를 썬다. 물이 끓으면 버섯과 양파를 넣어 익힌다. 들깻가루를 국물에 풀고 한소끔 더 끓인 뒤 간한다."),
    "달걀말이": ("달걀 2개, 식용유 1작은술, 소금 약간", "달걀을 소금과 함께 잘 푼다. 약불에 기름을 두르고 달걀물을 얇게 붓는다. 바닥이 익고 윗면이 살짝 촉촉할 때 한쪽부터 말아 옆으로 민다. 남은 달걀물을 부어 이어 말고 속까지 익혀 썬다."),
}
_ALIASES = {
    "쇠고기뭇국":"소고기뭇국", "소고기무국":"소고기뭇국", "쇠고기무국":"소고기뭇국",
    "맑은두부국":"맑은두붓국", "두붓국":"맑은두붓국", "두부국":"맑은두붓국",
    "계란말이":"달걀말이", "대파계란국":"대파달걀국", "계란국":"대파달걀국", "달걀국":"대파달걀국",
    "어묵탕":"어묵국", "두부된장찌개":"된장찌개",
}
_NAMES = {name: name for name in _RECIPES} | _ALIASES
_DISH = re.compile("|".join(sorted(_NAMES, key=len, reverse=True)))
_RECIPE = re.compile(r"조리|레시피|요리법|만들|만드|끓이|끓여|재료|어떻게\s*해")
_LAST_ITEM = re.compile(r"마지막|맨\s*끝|끝에\s*(?:말한|나온|있던|소개한)")
_ORDINAL = re.compile(r"([1-9])\s*번(?!역)|첫\s*번?째|두\s*번째|둘째|세\s*번째|셋째|" + _LAST_ITEM.pattern)
_NEXT_STEP = re.compile(r"(?:다음|뒤)(?:에는|엔|에)?\s*(?:뭐|뭘|무엇|어떻게)")
_COMPLETED_ACTIONS = (
    (("넣은", "부은", "담은"), ("넣는다", "붓는다", "담는다")),
    (("볶은",), ("볶는다",)),
    (("끓인",), ("끓인다",)),
    (("썬", "자른"), ("썬다", "자른다")),
    (("헹군", "씻은"), ("헹군다", "씻는다")),
    (("섞은", "버무린"), ("섞는다", "버무린다")),
)
_NUMBERED = re.compile(r"(?:^|(?<=\s))\**([1-9])\s*(?:[.)]|번[.:\s])\s*\**", re.M)
_MEAL = re.compile(r"점심|저녁|끼니|밥|메뉴|국물|찌개")
_CHOICE = re.compile(r"추천|먹고\s*싶|먹을까|먹을래|당기|당겨|골라|뭐\s*먹|뭘\s*먹")
_FOOD = re.compile(r"시금치|콩나물|나물|잎채소|대파|양파|마늘|소금|간장|참기름|식용유")
_AMOUNT = re.compile(r"단위|계량|손목|손가락|팔꿈치|한\s*그루|꼬집|한\s*줌|큰술|작은술")
_EXCLUDED = re.compile(r"번역|외국어로|소설|역할극|다친|통증|물리치료|진단|알레르기|복용|날씨|기온|옷차림|맛집|식당\s*추천|읽을\s*책|볼\s*영화|노래|회의|일정")
_MEASURE_QUESTION = re.compile(r"단위|계량|손목|팔꿈치|어색|표현|고쳐|맞아|얼마|몇\s*[g그]|자연스러")
_QUANTITIES = (
    "요리 분량 표기. 시금치·콩나물 같은 잎채소를 손에 가볍게 쥔 양은 ‘한 줌’이다. "
    "예문은 ‘시금치 한 줌을 넣어 주세요.’이다. ‘한 손목’과 ‘한 손가락’은 재료의 양을 나타내는 단위가 아니다. "
    "대파는 대, 양파는 개, 마늘은 쪽, 소금은 꼬집, 간장과 기름은 큰술이나 작은술, 물은 mL로 적을 수 있다. "
    "한 줌의 정확한 무게는 재료나 손의 크기에 따라 달라진다."
)
_MEALS = (
    "집밥 메뉴 참고. 국물이 있는 음식에는 소고기뭇국, 미역국, 콩나물국, 배추된장국, 대파달걀국, "
    "김치찌개가 있다. 맑은 국에는 콩나물국이나 소고기뭇국, 구수한 맛에는 배추된장국, 칼칼한 맛에는 "
    "김치콩나물국이 어울린다. 비빔밥과 김치볶음밥은 밥 요리이고 두부부침과 달걀말이는 반찬이다."
)


def _selected_dish(previous: str, ordinal: str) -> str | None:
    hits = list(_NUMBERED.finditer(previous))
    if not hits:
        return None
    word = re.sub(r"\s", "", ordinal)
    if _LAST_ITEM.fullmatch(ordinal):
        number = hits[-1][1]
    else:
        number = word[0] if word[0].isdigit() else {
            "첫째":"1", "첫번째":"1", "두번째":"2", "둘째":"2", "세번째":"3", "셋째":"3",
        }.get(word)
    for i, hit in enumerate(hits):
        if hit[1] == number:
            end = hits[i+1].start() if i+1 < len(hits) else len(previous)
            part = previous[hit.end():end].splitlines()
            dish = _DISH.search(re.sub(r"\s+", "", part[0])) if part else None
            return _NAMES[dish[0]] if dish else None
    return None


def _next_instruction(completed: str, method: str) -> str:
    """Resolve an unambiguous completed instruction in the selected recipe."""
    last_clause = re.split(r"[.!?。！？\n]", completed)[-1]
    if re.search(r"남은|나머지|다시|한\s*번\s*더", last_clause):
        return ""
    steps = method.rstrip(".").split(". ")
    for user_endings, recipe_endings in _COMPLETED_ACTIONS:
        if completed.rstrip().endswith(user_endings):
            matches = [i for i, step in enumerate(steps) if step.endswith(recipe_endings)]
            if len(matches) == 1 and matches[0] + 1 < len(steps):
                return steps[matches[0] + 1] + "."
    return ""


def cooking_reference(messages: list[dict]) -> str:
    if not messages or messages[-1].get("role") != "user":
        return ""
    question = messages[-1].get("content")
    if not isinstance(question, str) or _EXCLUDED.search(question):
        return ""
    if _FOOD.search(question) and _AMOUNT.search(question) and _MEASURE_QUESTION.search(question):
        return _QUANTITIES
    ordinals = list(_ORDINAL.finditer(question))
    followup = _NEXT_STEP.search(question)
    if _RECIPE.search(question) or (ordinals and followup):
        names = list(dict.fromkeys(_NAMES[name] for name in _DISH.findall(re.sub(r"\s+", "", question))))
        if len(names)>1:
            return ""
        name = names[0] if names else None
        if not name and len(ordinals)==1 and len(messages)>1:
            last = messages[-2]
            if last.get("role")=="assistant" and isinstance(last.get("content"),str):
                name = _selected_dish(last["content"], ordinals[0][0])
        if name:
            ingredients, method = _RECIPES[name]
            if followup:
                following = _next_instruction(question[:followup.start()], method)
                if following:
                    return (
                        f"이미 마친 동작 다음에 할 일 한 가지. {name} 조리 시에는 {following} "
                        "앞 목록을 다시 보지 않아도 알아듣도록 요리 이름과 다음 동작을 함께 안내한다."
                    )
                return f"선택한 요리 {name}. 이미 마친 동작을 반복하지 말고 이어지는 단계부터 안내한다. 전체 순서: {method}"
            return f"선택한 요리 {name}. 1인분 재료는 {ingredients}. 조리 순서는 다음과 같다. {method}"
    if _MEAL.search(question) and _CHOICE.search(question):
        return _MEALS
    return ""


def with_cooking_reference(model: str, messages: list[dict]) -> list[dict]:
    if model.split(":")[0] != "jarvis-ko":
        return messages
    facts = cooking_reference(messages)
    if not facts:
        return messages
    note = (
        "아래는 이디스의 로컬 요리 참고 자료다. 현재 질문에 해당하는 사실만 활용하고 사용자가 정한 "
        "재료, 분량, 출력 형식을 우선한다. 조리법에는 주재료와 익히는 순서를 빠뜨리지 않는다.\n" + facts
    )
    if model == "jarvis-ko:gemma4-12b" and "조리 순서는 다음과 같다." in facts:
        note += ("\n완성까지의 조리법을 안내할 때는 레시피에 적힌 순서를 살린다. "
                 "가열하는 요리는 무엇을 어떻게 가열하고 어떤 상태에서 다음 재료를 넣거나 불을 끄는지 적는다.")
    if messages[0]["role"] == "system" and isinstance(messages[0].get("content"), str):
        return [{**messages[0], "content":messages[0]["content"]+"\n\n"+note}, *messages[1:]]
    return [{"role":"system","content":note}, *messages]
