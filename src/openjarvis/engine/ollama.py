"""Ollama inference engine backend."""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace
from time import monotonic
from typing import Any, Dict, List

import httpx

from openjarvis.core.registry import EngineRegistry
from openjarvis.core.types import Message
from openjarvis.engine._base import (
    EngineConnectionError,
    InferenceEngine,
    estimate_prompt_tokens,
    messages_to_dicts,
)
from openjarvis.engine._http_async import (
    STREAM_TRANSPORT_ERRORS,
    AsyncHTTPEngineMixin,
)
from openjarvis.engine._stubs import ResponseFormat, StreamChunk
from openjarvis.engine.ollama_game_mode import game_mode
from openjarvis.prompt import KOREAN_FIELD_ONLY, asks_assistant_name
from openjarvis.prompt.korean_cooking import with_cooking_reference

logger = logging.getLogger(__name__)

# Qwen3 treats ``/think`` and ``/no_think`` as soft-switch control tokens that
# toggle reasoning mode. Small models (e.g. qwen3:14b) fed a multi-line prompt
# sometimes emit one of these as the sole tool argument, e.g.
# ``{"command": "/no_think"}`` instead of the real command. Ollama parses that
# into a fully-formed tool_call via the model's chat template, so we have to
# drop it on our side before the agent executes garbage.
_QWEN_CONTROL_TOKENS = frozenset({"/think", "/no_think"})
_QWEN_REASONING_LIMIT = "추론 중 응답 한도에 도달했어요. 질문을 작은 단계로 나눠 다시 물어봐 주세요."
_KOREAN_CHAT_CONTEXTS = {
    "jarvis-ko:gemma4-26b": 16384,
    "jarvis-ko:gemma4-12b": 20480,
}
_KOREAN_FINAL_VALUE = re.compile(
    r"(?:숫자(?:로)?만|(?:합계|총액|금액|수량|결과|답)만)[^.!?。！？\n]{0,30}[.!?。！？]*\s*$"
)
_KOREAN_QUANTITY = re.compile(
    r"(?<![가-힣])(?:스무|(?:열|스물|서른|마흔|쉰|예순|일흔|여든|아흔)?"
    r"(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉)|열|스물|서른|마흔|쉰|예순|일흔|여든|아흔|"
    r"[일이삼사오육칠팔구십백천]+)\s*(?:개|권|장|병|명|대|상자|봉지|마리|시간|분|원)"
)
_NATIVE_TENS = {"열": 10, "스무": 20, "스물": 20, "서른": 30, "마흔": 40, "쉰": 50,
                "예순": 60, "일흔": 70, "여든": 80, "아흔": 90}
_NATIVE_ONES = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5,
                "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}
_NATIVE_COUNT = re.compile(
    rf"(?<!\w)(?:(?P<tens>{'|'.join(_NATIVE_TENS)})(?:[ \t]*(?P<ones>{'|'.join(_NATIVE_ONES)}))?"
    rf"|(?P<single>{'|'.join(_NATIVE_ONES)}))[ \t]*(?P<unit>자루|켤레|묶음|상자|마리|세트|봉지|시간|"
    r"인분|사람|개|권|장|병|명|대|통|벌|잔|채|알|줄|단|칸|쪽|건|판)"
    r"(?=$|[\s.,!?。！？:;’”'\")\]]|[이가을를은는과와의도만씩에뿐였]|보다|밖에|으로|로|까지|부터|중)"
)
_KOREAN_DERIVED_FIELD = re.compile(
    r"계산|비교|합계|평균|최소|최대|가장|초과|미만|이상인|이하인|순위|점수|납기|선정|우승|추론|복합 조건"
)
_KOREAN_CHOOSE_FIELD = re.compile(
    r"조건(?:들)?(?:에|을|과)?\s*(?:모두\s*)?(?:맞(?:게|는|춰)|만족하(?:는|도록)|충족하(?:는|도록))|"
    r"(?:선택할|선택해야|골라야|골라낼|뽑아야|뽑을|고를|택할)\s+"
)
_KOREAN_SUPPLEMENT = re.compile(
    r"(?P<label>부록|별첨|붙임)(?:은|는|에는|의\s*내용은)\s*"
    r"[^.!?。！？\n]{0,45}?(?:다른\s*[^.!?。！？\n]{0,14}(?:활동|사례|기록|자료|예시|안건)|"
    r"참고용|연습용|별개|무관|제외)"
)
_KOREAN_LABEL_LIST = re.compile(
    r"(?:이름|제목|표제|명칭)[^.!?。！？\n]{0,60}(?:쉼표|콤마)(?:와\s*공백)?(?:으)?로\s*(?:구분|나[눠누]|분리)"
)
_KOREAN_PROCEDURE_ORDER = re.compile(
    r"(?:수행|작업|실행|절차|단계의?)\s*순서(?:대로|로|에\s*(?:따|맞)|를\s*(?:따라|재구성))|"
    r"선후\s*관계(?:에\s*(?:따|맞)|를\s*(?:고려|반영|따라))"
)
_KOREAN_CLOCK_ONLY = re.compile(r"(?:시각|시간)(?:\s*하나)?만(?:을)?(?=[\s.!?。！？]|$)")
_KOREAN_UNIT_ANSWER = re.compile(
    r"(?:[가-힣]+만(?:을)?\s+[가-힣A-Za-z%㎏㎝]{1,10}\s*단위로|"
    r"(?:수치|숫자)와?\s*단위만)(?=[\s.!?。！？]|$)"
)
_KOREAN_NAME_CHANGE = re.compile(
    r"(?<![가-힣])(?:[‘“\"'](?P<quoted>[^’”\"'\n]{1,35})[’”\"']|(?P<name>[가-힣]{2,8}?))"
    r"(?:으로|로)\s*(?:바꿔|바꾸세요|변경해|정정해|교체해|수정해)(?:요)?(?=[.!?。！？\s]|$)"
)
_KOREAN_ROLE_PREDICATE = re.compile(
    r"(?<![가-힣])(?P<role>[가-힣]{1,6}(?:자|장|원)|서기|간사|총무)[은는]\s+"
    r"(?P<name>[가-힣]{2,4}?)(?P<ending>입니다|이에요|예요|이다|다)(?=[.!?。！？]|$)"
)
_LAST_REQUEST = re.compile(r"(?:^|(?<=[.!?。！？])\s+|\n+)([^.!?。！？\n]+[.!?。！？]*\s*)\Z")
_KOREAN_OBSERVATION = re.compile(
    r"관찰|실험|가설|인과관계|측정|이슬점|과학\s*(?:시간|수업)|"
    r"한\s*(?:번|차례)(?:씩)?\s*(?:해\s*본|비교|재\s*본)"
)
_KOREAN_RECORD_CONCLUSION = re.compile(
    r"(?:기록|측정값|결과)(?:만으로|으로는?|에서는?|로는?)\s*"
    r"(?:어떤\s*결론|어디까지|원인|무엇을\s*(?:알|말|판단))"
)
_KOREAN_MEASURED_SAMPLE = re.compile(
    r"한\s*(?:번|차례)(?:씩)?(?:만)?|(?:재지|재지는|기록하지|측정하지)\s*않|"
    r"\d+\s*(?:초|분|시간|cm|mm|그램|럭스|데시벨|%)"
)
_KOREAN_SURFACE_MOISTURE = re.compile(r"이슬점|결로|응결|물방울|김이\s*서|이슬이\s*맺|뿌[옇옜]|흐릿한\s*막")
_KOREAN_THERMAL_CONTEXT = re.compile(r"온도|차가[운웠워]|찬\s|차갑|서늘|선선|냉장|추운|김이\s*서|이슬점")
_KOREAN_PHASE_CONTEXT = re.compile(r"물질의\s*상태|상태\s*변화|상전이|고체|액체|기체")
_KOREAN_CHANGE_TERM = re.compile(
    r"(?:변화|현상|과정|상전이)(?:의|를|을|이|가|은|는)?\s*"
    r"(?:(?:가리키는|일컫는|부르는|어떤|한\s*단어로|정확한|표준|과학)\s*){0,3}"
    r"(?:이름|명칭|용어|뭐라고|무엇이라고)"
)
_NUMBERED_PROCEDURE = re.compile(
    r"(?:[1-9]\s*번|(?:첫|두|세)\s*번째|첫째|둘째|셋째|마지막)[^?!.。！？\n]{0,60}"
    r"(?:어떻게\s*(?:만들|만드|조리|조립)|(?:조리|제작|조립)(?:법|\s*방법)|레시피)"
)
_KOREAN_HYPOTHESIS = re.compile(r"(?:원인|때문)(?:이라[고는]|인지|일까)")
_KOREAN_INTERPRETATION = re.compile(
    r"결론|원리|해석|단정|인과관계|(?:관찰|확인)\s*(?:하는\s*)?방법|"
    rf"어디까지\s*(?:말할|알|판단할)\s*수|{_KOREAN_HYPOTHESIS.pattern}"
)
_KOREAN_NEXT_COMPARISON = re.compile(
    r"(?:다음|다시|어떻게)[^.!?。！？\n]{0,30}(?:관찰|실험|비교|확인|측정)|"
    r"(?:검증|확인)\s*(?:하는\s*)?방법"
)
_KOREAN_TONE_EDIT = re.compile(
    r"(?:존댓말|높임말|공손한\s*(?:말|문장|표현))[^.!?。！？\n]{0,45}(?:고쳐|바[꿔꾸]|다듬|적어|써)"
)
_KOREAN_ACTION_MEANING = re.compile(r"(?:대신|말고)[^.!?。！？\n]{0,60}(?: 뜻| 말)(?:이야|인가|이에요|인가요)")
_KOREAN_FACT_EDIT = re.compile(
    r"(?:사실에\s*맞(?:는|게|도록|춰)|잘못된\s*(?:설명|정의)|틀린\s*(?:설명|정의))"
    r"[^.!?。！？\n]{0,65}(?:고쳐|바[꿔꾸]|다시\s*(?:써|적어)|수정)"
)
_KOREAN_TYPO = re.compile(r"오타|철자(?:를|가)?\s*(?:틀|잘못)|잘못\s*(?:적|쓰|쓴|입력)")
_KOREAN_CLARIFY = re.compile(r"확인\s*질문|되물어|되묻|다시\s*물어")


@dataclass(frozen=True)
class _RequestedLength:
    minimum: int
    maximum: int | None
    start: int
    exclude_spaces: bool

    def count(self, text: str) -> int:
        return len(re.sub(r"\s", "", text) if self.exclude_spaces else text.strip())

    def sentence_errors(self, text: str, finish: str) -> tuple[int, int, int, int]:
        size = self.count(text)
        stops = len(re.findall(r"[.!?。！？]+(?=\s|$)", text.strip()))
        excess = max(0, size - self.maximum) if self.maximum is not None else 0
        return (int(not text.strip()), int(finish != "stop"), max(0, stops-1), max(0, self.minimum-size) + excess)

    def revision(self, payload: dict, text: str, finish: str, tokens: int) -> dict | None:
        return _notice_revision(payload, self, text, finish, tokens)

    def prefer(self, new: str, new_finish: str, old: str, old_finish: str) -> bool:
        return self.sentence_errors(new, new_finish) <= self.sentence_errors(old, old_finish)


def _requested_length(task: str) -> _RequestedLength | None:
    count = r"(?<![\d,])(\d{1,3}(?:,\d{3})+|\d{2,5})"
    if re.search(r"자\s*이상(?:으로|은|을)?\s*(?:쓰지|적지|작성하지|넘기지|쓰면\s*안)", task):
        return None
    lower = re.search(count + r"\s*자\s*이상|최소\s*" + count + r"\s*자", task)
    if not lower:
        return None
    minimum = int(next(value for value in lower.groups() if value).replace(",", ""))
    upper = re.search(count + r"\s*자\s*(?:이하|이내)|최대\s*" + count + r"\s*자", task)
    maximum = int(next(value for value in upper.groups() if value).replace(",", "")) if upper else None
    if minimum < 40 or (maximum is not None and maximum < minimum):
        return None
    return _RequestedLength(minimum, maximum, lower.start(), bool(re.search(r"공백\s*(?:을\s*)?(?:제외|빼)", task)))


def _prose_length_guidance(task: str) -> str:
    """Plan toward an explicitly requested length, respecting both ends of a range."""
    requested = _requested_length(task)
    if requested is None:
        return ""
    minimum, maximum = requested.minimum, requested.maximum
    target = minimum + (minimum + 4) // 5
    if maximum is not None:
        target = min(target, (minimum + maximum) // 2)
    per_item = re.search(r"(문단|문장|항목|단락)(?:마다|당|별로)\s*(?:공백\s*(?:포함|제외)\s*)?(?:최소\s*)?$", task[:requested.start])
    if per_item:
        return f"각 {per_item[1]}의 요청 분량에 맞게 하나당 약 {target}자를 목표로 쓰세요. 분량 계획은 본문에 쓰지 마세요."
    guidance = f"요청한 분량에 맞게 완성된 본문은 약 {target}자를 목표로 쓰세요."
    paragraphs = re.search(r"(한|두|세|네|다섯|여섯|일곱|여덟|\d{1,2})\s*문단", task)
    if paragraphs:
        word = paragraphs[1]
        number = int(word) if word.isdigit() else ("한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟").index(word) + 1
        if 1 < number <= 20:
            guidance += f" 요청한 {number}개 문단에 내용을 나누면 문단마다 평균 {round(target/number)}자 정도예요."
    return guidance + (" 목표 글자 수나 분량 계획에 대한 설명은 생략하세요. 내용에 필요한 수치와 단위를 살리고, "
                       "자료에 있는 이유나 행동 사이의 관계를 구체적으로 풀어 주세요.")


def _single_sentence_rewrite(task: str) -> bool:
    """A source-based notice can be drafted directly when it needs no calculation or inference."""
    one = re.search(r"(?<![가-힣\d])(?:한|1)\s*문장(?!\s*(?:씩|마다|당))|문장\s*(?:하나|한\s*개)(?!\s*씩)", task)
    if not one or not re.search(r"안내|공지|문구|(?:이어|연결)(?:서|해|된)", task):
        return False
    return not re.search(r"계산|산출|검산|추론|논증|증명|검증|분석|인과|원인|비교|판단|코드|"
                         r"각각|문단|(?:두|세|네|여러)\s*문장|표\s*(?:까지|로도)", task)


@dataclass(frozen=True)
class _SingleValue:
    time_only: bool
    clock = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d|24:00")
    short_value = re.compile(r"[\w][\w .:/%+·,-]{0,47}")

    def revision(self, payload: dict, text: str, finish: str, tokens: int) -> dict | None:
        lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
        if finish != "stop" or len(lines) < 2:
            return None
        source = payload["messages"]
        original = source[-1]["content"]
        value = lines[0]
        shape = self.clock if self.time_only else self.short_value
        if not shape.fullmatch(value):
            return None
        # A differing second value or a new explanation is not a source echo.
        # Long copied lines must match whole input lines, including punctuation.
        source_lines = {line.strip() for line in original.splitlines() if len(line.strip()) >= 16}
        if any(line != value and line not in source_lines for line in lines[1:]):
            return None
        remaining = payload["options"]["num_predict"] - tokens
        if remaining < 12:
            return None
        form = "HH:MM 형식" if self.time_only else "원래 표기"
        feedback = (f"초안 첫 줄에서 답한 값은 「{value}」입니다. 그 뒤에는 값이나 원자료를 되풀이했어요. "
                    f"사용자가 입력할 수 있도록 이 값을 {form} 그대로 한 줄로 한 번만 적으세요.")
        return {**payload, "messages": [*source[:-1], {**source[-1], "content": original+"\n\n"+feedback}],
                "think": False, "options": {**payload["options"], "num_predict": min(remaining, 64)}}

    def prefer(self, new: str, new_finish: str, old: str, old_finish: str) -> bool:
        return new_finish == "stop" and new.strip() == old.strip().splitlines()[0].strip()


def _checked_output(model: str, messages: Sequence[Message], kwargs: dict) -> _RequestedLength | _SingleValue | None:
    if (model != "jarvis-ko:gemma4-12b" or kwargs.get("tools") or kwargs.get("response_format")
            or not messages or messages[-1].role != "user" or messages[-1].images):
        return None
    content = messages[-1].text
    task = content.rsplit("\n\n", 1)[-1].strip()
    is_clock = bool(_KOREAN_CLOCK_ONLY.search(task) and "HH:MM" in task.upper())
    field_only = re.search(r"(?:이름|제목|필명|명칭|코드|번호|상태|값|숫자|한\s*단어|(?:한|두|세|네|\d+)\s*글자)"
                           r"(?:로|으로)?만(?:을)?(?=[\s.!?。！？]|$)", task[-160:])
    if ((is_clock or (len(content) > 640 and field_only)) and not kwargs.get("think")
            and not re.search(r"각각|순서대로|쉼표|목록|(?:두|세|여러)\s*(?:개|시각|시간)|"
                              r"(?:과|와|및|하고)\s+[^.!?\n]{1,14}(?:시각|시간)만|표를|표로|문단", task)):
        return _SingleValue(is_clock)
    return _requested_length(task) if _single_sentence_rewrite(task) else None


def _notice_revision(payload: dict, requested: _RequestedLength, text: str, finish: str, tokens: int) -> dict | None:
    if not any(requested.sentence_errors(text, finish)):
        return None
    options = payload["options"]
    remaining = options["num_predict"] - tokens
    if remaining < 40:
        return None
    size = requested.count(text)
    measure = "공백 제외" if requested.exclude_spaces else "공백 포함"
    bounds = f"{requested.minimum}자 이상"
    if requested.maximum is not None:
        bounds += f" {requested.maximum}자 이하"
    target = ((requested.minimum + requested.maximum) // 2 if requested.maximum is not None
              else requested.minimum + max(16, requested.minimum // 3))
    if size < requested.minimum:
        change = (f"초안에 약 {target-size}자를 보태세요. 자료에서 이유를 설명하는 절과 행동을 설명하는 절을 찾아 "
                  "누가 어디에서 무엇을 확인하는지, 그 행동이 왜 필요한지 원문으로 뒷받침되는 내용을 풀어 두 대목을 모두 늘리세요.")
    elif requested.maximum is not None and size > requested.maximum:
        change = "같은 뜻을 되풀이한 구절을 덜어 내고 자료에 필요한 내용은 남기세요."
    else:
        change = "각 대목을 접속 어미로 이어 하나의 완결된 문장으로 쓰세요."
    feedback = (f"앞선 초안의 실제 길이는 {measure} {size}자입니다. 사용자가 정한 범위는 {bounds}이고 "
                f"이번 원고의 목표 길이는 {target}자입니다. {change} "
                "고쳐 쓴 한 문장 전체를 처음부터 끝까지 적어 주세요.")
    source = payload["messages"]
    draft = "\n검토할 초안\n" + text.strip() if text.strip() and len(text) <= 2500 else ""
    last = {**source[-1], "content": source[-1]["content"] + draft + "\n\n" + feedback}
    return {**payload, "messages": [*source[:-1], last], "options": {**options, "num_predict": remaining}}


def _bounded_observation(task: str, source: str) -> bool:
    """A short empirical record can be interpreted directly without numerical modelling."""
    return bool(
        len(source) <= 900 and _KOREAN_MEASURED_SAMPLE.search(source)
        and (_KOREAN_RECORD_CONCLUSION.search(task) or _KOREAN_HYPOTHESIS.search(task))
        and not re.search(r"계산|산출|추정치|신뢰\s*구간|회귀|통계\s*검정|유의\s*확률|코드", task)
    )


def _scoped_source_passages(content: str) -> str:
    """Requote primary evidence when the writer explicitly set aside labelled annexes."""
    if not 900 <= len(content) <= 10000:
        return ""
    sections = [part.strip() for part in re.split(r"\n[ \t]*\n", content) if part.strip()]
    if len(sections) < 6 or len(sections[-1]) > 600:
        return ""
    scope = _KOREAN_SUPPLEMENT.search(sections[0])
    if not scope or re.search(r"부록|별첨|붙임|모든\s*문단|전체\s*구성", sections[-1]):
        return ""
    declaration = re.split(r"[.!?。！？\n]", sections[0][scope.start():], maxsplit=1)[0]
    if re.search(r"아니|아닌|제외하지|포함|반영|함께\s*(?:사용|참조|비교)", declaration):
        return ""
    heading = re.compile(r"^[\s#*\[(【]*(?:참고\s*)?" + scope["label"] + r"(?=[\s\d#.:：)\]】]|$)")
    body = sections[1:-1]
    evidence = [section for section in body if not heading.match(section)]
    if not evidence or len(body) - len(evidence) < 2:
        return ""
    excerpt = "\n\n".join(evidence)
    return excerpt if len(excerpt) <= min(1400, len(content) // 3) else ""


def _unmeasured_conditions(source: str) -> str:
    """Quote conditions that the speaker explicitly says they did not record."""
    clauses = re.split(r"[.!?。！？\n,，]|(?:았|었|였|했)고\s+|지만\s+", source)
    missing = []
    for clause in clauses:
        match = re.fullmatch(
            r"\s*(?P<item>[^.!?。！？\n]{1,65}?)(?:은|는|을|를)\s*(?:따로\s*)?"
            r"(?:기록하지|측정하지|재지|확인하지|적지)\s*않[가-힣]*\s*", clause,
        )
        if match and "고 " not in match["item"] and match["item"] not in missing:
            missing.append(match["item"])
    return ", ".join(missing) if 0 < len(missing) <= 2 else ""


def _comparison_factors(question: str, source: str, *, as_prose: bool = False) -> str:
    """Keep the proposed cause separate from conditions the observation did not measure."""
    clause = re.split(r"[,，:：]|하지만\s+|그런데\s+", question)[-1].strip()
    proposed = re.match(
        r"(?P<factor>[^.!?。！？\n]{1,65}?)\s+(?:(?P<verb>게|것이|것은)\s+"
        r"[^.!?。！？\n]{0,22}?원인|때문(?:이라|인지))", clause,
    )
    if not proposed:
        proposed = re.match(r"(?P<factor>[^.!?。！？\n]{1,65}?)(?:이|가|은|는)\s+원인(?:이라|인지)", clause)
    if not proposed:
        return ""
    factor = proposed["factor"].strip(" ‘“”’")
    if proposed.groupdict().get("verb"):
        factor += " 것"
    lines = ([f"다음 실험에서 바꿀 조건은 ‘{factor}’입니다. 이 조건을 두 수준으로 바꾸고 양쪽 결과를 비교하세요."]
             if as_prose else [f"비교에서 직접 바꿀 요인 | {factor} | 이 요인이 다른 두 경우에서 같은 결과를 재세요."])
    if missing := _unmeasured_conditions(source):
        if as_prose:
            lines.append(f"원문에서 재지 않은 항목은 ‘{missing}’입니다. 다음 비교에서는 시험할 조건을 측정하고 "
                         "그 밖의 조건은 두 경우에 같게 맞추세요.")
        else:
            lines.append("기록하지 않은 조건 | " + missing
                         + " | 직접 바꿀 요인과 다른 조건은 두 경우에서 같은 값으로 맞추세요.")
    conditions = []
    for clause in re.split(r"[.!?。！？\n,，]|(?<=달랐고)\s+", source):
        changed = re.fullmatch(r"\s*([^.!?。！？\n]{1,65}?)(?:이|가|도|은|는)\s*"
                               r"(?:(?:둘\s*다|모두|서로)\s*)?(?:달랐|달라졌)[가-힣]*\s*", clause)
        if changed:
            conditions.extend(re.split(r"(?:과|와)\s+", changed[1], maxsplit=1))
    if len(conditions) == 2:
        # Two differently worded phrases can end in the same source noun.
        # Assign a control only when that noun identifies exactly one factor.
        head = factor.split()[-1]
        matches = [condition.split()[-1] == head for condition in conditions]
        if sum(matches) == 1:
            other = conditions[matches.index(False)]
            lines.append(f"‘{other}’ 조건은 두 경우에서 같게 유지하세요." if as_prose else
                         f"두 경우에 같게 맞출 조건 | {other} | 이 조건을 고정한 한 가지 비교만 제시하세요.")
    return "\n".join(lines)


def _revision_guidance(task: str) -> str:
    if _KOREAN_TYPO.search(task) and _KOREAN_CLARIFY.search(task):
        lead = "틀리게 적은 낱말과 글자나 소리가 가장 가까우면서 문맥에 자연스러운 실제 명칭을 찾으세요. "
        if re.search(r"하나|한\s*(?:번|개|문장)", task):
            return lead + "가장 그럴듯한 후보를 넣어 사용자에게 직접 묻는 짧은 의문문 한 개로 확인해 주세요."
        return lead + "후보를 넣어 사용자에게 직접 물어보고, 요청한 질문 개수와 형식을 지켜 주세요."
    if _KOREAN_FACT_EDIT.search(task):
        lead = (
            "원래 설명을 고칠 때에는 대상이 무엇인지 먼저 밝히고, 그 대상을 구별해 주는 "
            "재료, 만드는 방법 또는 기능을 "
        )
        return lead + ("정확한 한 문장으로 적어 주세요." if re.search(r"한\s*문장|1\s*문장", task)
                       else "정확하게 적고, 사용자가 요청한 분량과 형식을 지켜 주세요.")
    return ""


def _role_name_spans(content: str, *, quote_source: bool = False) -> list[re.Match[str]]:
    last = _LAST_REQUEST.search(content.rstrip())
    if not last:
        return []
    source, instruction = content[:last.start(1)], last[1]
    if quote_source and "\n\n" in content:
        source, instruction = content.rsplit("\n\n", 1)
    spans = []
    for match in _KOREAN_ROLE_PREDICATE.finditer(source):
        role, name, ending = match.group("role", "name", "ending")
        if role not in instruction or name in {"미정", "공석", "부재", "휴직", "보류"}:
            continue
        # The contracted copula '-다' attaches directly to vowel-final names.
        if ending == "다" and (ord(name[-1]) - ord("가")) % 28:
            continue
        spans.append(match)
    return spans if len(spans) <= 6 else []


def _role_name_hints(content: str, *, quote_source: bool = False) -> str:
    spans = _role_name_spans(content, quote_source=quote_source)
    if quote_source:
        return " ".join(f"원문 ‘{m[0]}’에서 인명 철자는 ‘{m['name']}’입니다." for m in spans)
    return " ".join(f"해당 소개 문장에서 {m['role']}의 이름은 ‘{m['name']}’입니다." for m in spans)


def _spell_role_names(content: str, *, normalize_predicates: bool) -> tuple[str, str]:
    spans = _role_name_spans(content)
    if not spans:
        return content, ""
    lines = ["원문 소개 문장에서 확인한 철자입니다. 해당 시점의 인명 칸을 옮길 때 음절을 차례로 한 번씩 이어 쓰세요."]
    for match in spans:
        name = match["name"]
        lines.append(f"{match['role']} 인명 칸 | {name} | 음절 수 {len(name)} | " + " · ".join(name))
    if normalize_predicates:
        # In a label list, mark the boundary in the source itself. Work backwards so
        # offsets remain valid, including when the same name appears in another role.
        for match in reversed(spans):
            if match["ending"] == "다":
                content = content[:match.start("name")] + f'“{match["name"]}”입니다' + content[match.end():]
    return content, "\n".join(lines)


def _asks_phase_term(content: str) -> bool:
    task = content.rsplit("\n\n", 1)[-1]
    return bool(_KOREAN_PHASE_CONTEXT.search(content) and _KOREAN_CHANGE_TERM.search(task))


def _native_count_gloss(source: str) -> str:
    """Give the model literal number readings. It still interprets the events and performs the calculation."""
    readings = {}
    for match in _NATIVE_COUNT.finditer(source):
        # A native numeral can be the tail of a larger or approximate amount.
        if re.search(r"(?:[백천만억조]|\d|한|두|서너|몇)\s+$", source[max(0, match.start()-12):match.start()]):
            continue
        if match["tens"] == "스무" and match["ones"]:
            continue
        amount = _NATIVE_TENS.get(match["tens"], 0) + _NATIVE_ONES.get(match["ones"] or match["single"], 0)
        readings[match.group().strip()] = f"{amount}{match['unit']}"
    if not 2 <= len(readings) <= 24:
        return ""
    return "기록에 적힌 수량의 숫자 표기 — " + ", ".join(f"{word} = {number}" for word, number in readings.items())


_QUOTE_INTEGER = r"(?<![\d.,~–\-])(?:[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,8})(?![\d.,~–\-])"
_QUOTE_UNIT = r"(?:세트|상자|개|권|부|장|병|벌|통|대|켤레)"
_REQUESTED_QUANTITY = re.compile(
    rf"(?:필요\s*(?:수량|물량|주문량)(?:은|는|이|가)?\s*[:：]?\s*(?P<before>{_QUOTE_INTEGER})\s*(?P<before_unit>{_QUOTE_UNIT})"
    rf"|(?P<after>{_QUOTE_INTEGER})\s*(?P<after_unit>{_QUOTE_UNIT})(?:이|가|는|를)?\s*"
    r"(?:(?:[가-힣\d ]{1,15})\s*(?:안|이내)에\s*)?(?:필요|도착해야))"
)
_QUOTE_PRICE = re.compile(
    rf"(?:한\s*(?P<one>{_QUOTE_UNIT})(?:당|에)?|1\s*(?P<single>{_QUOTE_UNIT})(?:당|에)"
    rf"|(?P<per>{_QUOTE_UNIT})당)\s*(?P<price>{_QUOTE_INTEGER})\s*원"
)
_QUOTE_MINIMUM = re.compile(
    rf"최소\s*(?:주문\s*(?:수량|량))?(?:은|는|이|가)?\s*[:：]?\s*"
    rf"(?P<minimum>{_QUOTE_INTEGER})\s*(?P<unit>{_QUOTE_UNIT})"
)


def _quote_subtotals(source: str, task: str) -> str:
    """Compute only explicitly matched unit-price subtotals, leaving eligibility and fees to the model."""
    if not re.search(r"비교|선택|고르|골라|결제|비용|금액|저렴|(?:적게|덜)\s*드는|가장\s*싼", task) or "최소" not in source:
        return ""
    if re.search(r"묶음\s*(?:당|단위)|배수|씩만|단위로만|구간별|할인|차등|초과분|원\s*(?:부터|이상|이하|~|∼)", source):
        return ""
    needs = {(m["before"] or m["after"], m["before_unit"] or m["after_unit"])
             for m in _REQUESTED_QUANTITY.finditer(source)}
    if len(needs) != 1:
        return ""
    required, unit = needs.pop()
    required = int(required.replace(",", ""))
    lines = []
    for clause in re.split(r"[.!?。！？;\n]", source):
        prices, minimums = list(_QUOTE_PRICE.finditer(clause)), list(_QUOTE_MINIMUM.finditer(clause))
        if not prices and not minimums:
            continue
        if len(prices) != 1 or len(minimums) != 1:
            return ""
        price, minimum = prices[0], minimums[0]
        if (price["one"] or price["single"] or price["per"]) != unit or minimum["unit"] != unit:
            return ""
        amount = max(required, int(minimum["minimum"].replace(",", "")))
        per_unit = int(price["price"].replace(",", ""))
        lines.append(f"원문 ‘{price[0]}’, ‘{minimum[0]}’ 조건의 상품 소계는 "
                     f"{amount}{unit} × {per_unit:,}원 = {amount * per_unit:,}원입니다.")
    if not 2 <= len(lines) <= 8:
        return ""
    return "\n".join([*lines, "납기, 배송비 등 다른 조건은 원문에서 확인해 최종 금액과 선택을 판단하세요."])


def _chat_messages(model: str, messages: Sequence[Message]) -> list[dict]:
    encoded = with_cooking_reference(model, messages_to_dicts(messages))
    if model not in _KOREAN_CHAT_CONTEXTS or not encoded or encoded[-1]["role"] != "user":
        return encoded
    content = encoded[-1].get("content")
    if not isinstance(content, str):
        return encoded
    from openjarvis.learning.routing.complexity import KOREAN_LONG_PROSE

    field = KOREAN_FIELD_ONLY.search(content)
    # Put the applicable format beside the actual request, after conversational context.
    task = content.rsplit("\n\n", 1)[-1].strip()
    korean_12b = model == "jarvis-ko:gemma4-12b"
    short_observation = model == "jarvis-ko:gemma4-26b" and _bounded_observation(task, content)
    prior_dialogue = any(m["role"] in ("user", "assistant", "tool") for m in encoded[:-1])
    if asks_assistant_name(content, has_history=prior_dialogue):
        reminder = (
            "사용자는 지금 대화하고 있는 도우미 자신의 이름을 묻고 있어요. "
            "호칭이나 말끝 없이 시스템에서 지정한 이름의 철자만 그대로 답해 주세요."
        )
    elif korean_12b and _asks_phase_term(content):
        reminder = (
            "질문 속 물질의 처음 상태와 나중 상태를 구분하고, 그 방향에 해당하는 명칭인지 확인하세요. "
            "답에는 요청된 내용만 지정한 형식으로 적으세요."
        )
    elif field and field["field"] == "시각":
        reminder = "원문에서 오전·오후를 알 수 있으면 그 구분을 살려 적거나 24시간 표기로 써 주세요."
    elif field:
        reminder = (
            "입력 칸에 그대로 옮길 수 있도록 요청한 이름이나 제목 자체만 적어 주세요. "
            "값 앞에 역할 설명을 붙이거나 뒤에 조사, 말끝, 문장 부호를 덧붙이지 마세요."
        )
        if re.search(r"(?:도시|나라|국가|지역|인물|작가|감독)\s*(?:이름|명칭)만", content):
            reminder += " 자료나 언어를 지정하면 그 표기를 따르고, 한국어 상식 질문에는 통용되는 한국어 표기를 쓰세요."
        if field["field"] == "이름" and (hints := _role_name_hints(content)):
            reminder += " " + hints + " 원문에서 요청한 시점과 마지막 정정을 확인하세요."
        if korean_12b and _KOREAN_CHOOSE_FIELD.search(task):
            reminder += (" 이름을 결정하려면 먼저 각 후보에 같은 선택 조건을 적용하세요. "
                         "수치가 기준이면 필요한 계산과 비교를 마친 뒤 선택한 대상의 이름만 적으세요.")
    elif korean_12b and _KOREAN_PROCEDURE_ORDER.search(task) and _KOREAN_LABEL_LIST.search(task):
        reminder = (
            "선후 조건을 따라 시작부터 마지막 동작까지 차례를 정한 뒤, 답변에는 완성된 목록 한 줄을 딱 한 번만 쓰세요.\n"
            "각 작업명은 원문에서 그 작업을 부르는 표기 그대로 쓰세요. 작업명을 문장에 연결하는 조사나 동사를 "
            "새로 붙이지 말고, 순서가 확정된 작업명만 구분자로 이으세요."
        )
    elif korean_12b and _KOREAN_UNIT_ANSWER.search(task):
        reminder = ("계산 결과를 입력 칸 하나에 옮길 수 있게, 최종 수치와 요청한 단위만 한 번 적어 주세요. "
                    "답의 앞뒤에 형식 표시나 설명을 붙이지 마세요.")
    elif (
        korean_12b and len(content) > 640 and _KOREAN_CLOCK_ONLY.search(task)
        and ("24시간제" in task or "HH:MM" in task)
    ):
        reminder = "관련 일정에서 시작 시각과 차례로 소요된 시간만 뽑아 분 단위로 한 번 계산하고, 최종 시각만 제시하세요."
    elif _KOREAN_LABEL_LIST.search(task):
        reminder = (
            "요청한 각 항목의 실제 고유명을 적어 주세요. "
            + _role_name_hints(content)
            + " 원문의 정정 사항을 확인하고, 확정된 값을 요청한 순서와 구분자로 연결해 주세요."
        )
    elif (
        (_KOREAN_OBSERVATION.search(content) or short_observation
         or (korean_12b and _KOREAN_RECORD_CONCLUSION.search(task) and _KOREAN_MEASURED_SAMPLE.search(content)))
        and _KOREAN_INTERPRETATION.search(content)
        and not _KOREAN_FINAL_VALUE.search(content)
    ):
        reminder = (
            "질문에 쓰인 도구 이름을 그대로 사용해 실제 조건과 관찰 결과를 먼저 적으세요. "
            "직접 재지 않은 값이나 관찰하지 않은 중간 과정은 그 원인을 설명하는 문장 안에서도 "
            "‘그 과정이 일어났다면’처럼 조건을 붙여 가설로 표현하세요. "
            "사용자가 정한 문단 수와 형식을 지켜 주세요."
        )
        if korean_12b or short_observation:
            reminder += (" 어떤 원인인지 묻는다면 이번 기록으로 판단할 수 있는 범위를 분명히 밝히고, "
                         "그 근거를 실제 측정값이나 확인하지 못한 조건과 연결하세요.")
            if korean_12b and not _KOREAN_NEXT_COMPARISON.search(task):
                reminder += (" 원리가 작용하기 위한 조건은 직접 잴 수 있는 물리량으로 설명하세요. "
                             "기준을 넘거나 밑돌아야 한다면 어떤 값과 어떤 기준을 비교하는지 말하세요. "
                             "원리를 다시 조건으로 말하면 같은 설명이 반복됩니다. 결론을 가르는 데 필요한 측정만 "
                             "자연스러운 일상어로 언급하고 관련 없는 변수나 측정 결과를 보태지 마세요.")
            if (len(content) <= 900 and _KOREAN_SURFACE_MOISTURE.search(content)
                    and _KOREAN_THERMAL_CONTEXT.search(content)):
                # NWS ASOS measures dew point by cooling a mirror until moisture condenses.
                # https://www.weather.gov/asos/AmbientDewPointTemperature.html
                reminder += (" 이슬점은 주변 공기의 수증기가 포화되는 온도 기준이고, "
                             "응결은 수증기가 액체 물로 변하는 과정이에요. 표면 온도가 공기의 이슬점보다 낮으면 "
                             "공기 중 수증기가 그 표면에서 응결할 수 있어요. "
                             "이 일반 원리를 기록에 적용할 때는 표면 온도와 주변 공기의 이슬점을 구별하고 "
                             "실제로 측정했다는 정보가 있는지 확인하세요.")
            if (re.search(r"(?:두|2)\s*문단", task)
                    and re.search(r"이\s*(?:기록|관찰|결과)(?:에서|으로|만으로)|어디까지", content)
                    and not re.search(r"첫(?:째|\s*번째)?\s*문단|1\s*문단|각각\s*한\s*문단", task)):
                reminder += (
                    "\n두 문단을 다음 뼈대에 맞춰 완성하세요.\n"
                    "첫 문단: [언제 무엇을 비교했고 어느 쪽에서 무엇이 더 컸거나 작았는지]. "
                    "관찰한 차이를 적은 문장에서 이 문단을 끝내세요.\n"
                    "둘째 문단: 만약 [직접 확인하지 않은 물리적 조건]이라면, [가능한 원리]로 "
                    "[관찰된 차이]를 설명할 수 있어요. [그 조건을 확인하기 어려운 이유]. "
                    "원리의 이름은 이 둘째 문단에서 처음 쓰고 채움 표시 대신 완성된 문장을 적으세요."
                )
                if unknown := _unmeasured_conditions(content):
                    reminder += (f"\n자료에서 직접 재지 않았다고 밝힌 조건 | {unknown} | "
                                 "둘째 문단에는 여기에 쓰인 조건을 각각 언급하고 어느 조건이 달랐는지 "
                                 "확인하려면 무엇을 재야 하는지 설명하세요. 자료에 없는 조건을 추가하지 마세요.")
                if korean_12b and len(content) <= 900:
                    # Anchor a claim about the observation in the speaker's actual
                    # words. A description of the setup is not a measured value.
                    reported = next((s.strip() for s in reversed(re.split(r"[.!?。！？\n]+", content))
                                     if len(s.strip()) <= 210 and re.search(
                                         r"보였|보았|보이더|붙었|나타났|맺혔|들렸|더\s*(?:많았|적었|길었|짧았)", s)
                                     and not re.search(r"만약|뜻이|방법|어떤|무엇|싶어", s)), "")
                    if reported:
                        reminder += (f"\n첫 문단에서 직접 본 결과는 원문의 ‘{reported}’입니다. 무엇을 어디에 두었는지는 "
                                     "설정이에요. 기록에 없는 온도·힘 등의 수치를 측정했거나 비교했다고 바꾸지 마세요.")
        if _KOREAN_NEXT_COMPARISON.search(content):
            sentences = re.split(r"[.!?。！？\n]+", content)
            hypothesis = next((s.strip() for s in reversed(sentences)
                               if len(s) <= 180 and _KOREAN_HYPOTHESIS.search(s)), "")
            if hypothesis:
                reminder += f" 다음 비교가 검토할 질문은 ‘{hypothesis}’입니다."
                if (korean_12b or short_observation) and (factors := _comparison_factors(hypothesis, content)):
                    reminder += "\n" + factors
            reminder += (
                " 원인으로 지목된 조건은 두 수준으로 바꾸고, 함께 달라질 수 있었던 다른 조건은 "
                "일정하게 유지하며 양쪽에서 같은 결과를 측정해 비교하세요."
            )
            if korean_12b or short_observation:
                reminder += (" 다음 관찰에서는 질문이 효과를 묻는 조치만 바꾸세요. "
                             "각 조건을 여러 번 관찰해 결과를 기록하고 두 기록을 비교하세요.")
            if (korean_12b and hypothesis and len(content) <= 900
                    and (design := _comparison_factors(hypothesis, content, as_prose=True))):
                # A short request for a follow-up experiment needs a control and
                # a variable. A second explanation of the mechanism can obscure them.
                reminder = (f"확인할 질문은 ‘{hypothesis}’입니다. 관찰만으로 가능한 결론과 그 이유를 먼저 답하세요. "
                            + design.replace("\n", " ") +
                            " 원문에서 비교한 항목을 여러 번 재는 실험 하나를 자연스러운 문장으로 설명하세요. "
                            "요청한 분량이 없으면 두세 문장으로 마치세요.")
    elif _KOREAN_TONE_EDIT.search(content):
        reminder = (
            "사용자는 말투를 바꾸고 있어요. 원문에 쓰인 물건 이름과 부탁하는 동사를 유지한 채 "
            "상대에게 맞는 말끝으로 고친 문장만 적어 주세요."
        )
    elif _KOREAN_ACTION_MEANING.search(content):
        reminder = (
            "원래 문장에서 실제로 사용하는 대상과 해야 할 동작을 짧게 설명해 주세요. "
            "사용자가 잘못 짐작한 동작은 부정문이나 예시로 되풀이하지 마세요."
        )
        if korean_12b:
            reminder += (" 먼저 질문에 담긴 해석이 맞는지 답하세요. 이어서 원문에서 그 동작을 지시하는 "
                         "표현을 살려 무엇을 어떻게 하라는 뜻인지 한 문장으로 분명히 설명하세요.")
    elif KOREAN_LONG_PROSE.search(content) and not _KOREAN_FINAL_VALUE.search(content):
        reminder = (
            "문단마다 요청한 구체적인 사물 이름과 행동을 그대로 살려 본문을 끝까지 써 주세요. "
            "자료를 풀어 쓸 때는 최소·최대와 확정·예정의 뜻을 보존하고, "
            "수치와 결론이 서로 모순되지 않는지 확인해 주세요."
        )
        if "일시" in task:
            reminder += " 일시를 안내할 때는 원문에서 최종 날짜와 시작 시각을 모두 적으세요."
        if "준비물" in task or "운영진 몫" in task:
            reminder += " 누가 무엇을 준비하는지 물건 이름을 각각 적고, 기록에 없는 추가 준비물은 권하지 마세요."
        if "한도" in task or "가득 찼을 때" in task:
            reminder += " 한도에 이르면 이어서 해야 할 구체적인 다음 행동까지 원문대로 담아 주세요."
        if korean_12b and re.search(r"내일|모레|다음\s*(?:날|주)|어제", task):
            reminder += " 각 문단에서 요청된 사건이나 계획의 시점과 그때 할 행동을 함께 적어 주세요."
    else:
        reminder = ""
    if korean_12b and (revision := _revision_guidance(task)):
        reminder = f"{reminder}\n{revision}" if reminder else revision
    if (korean_12b and "\n\n" in content and not _KOREAN_PROCEDURE_ORDER.search(task)
            and (_KOREAN_LABEL_LIST.search(task) or KOREAN_LONG_PROSE.search(task))):
        if hints := _role_name_hints(content, quote_source=True):
            reminder += "\n" + hints + " 해당 인명을 옮겨 쓸 때 원문 철자를 끝까지 살려 주세요."
    if korean_12b:
        if (length_guidance := _prose_length_guidance(task)):
            reminder += "\n" + length_guidance
        if _single_sentence_rewrite(task):
            reminder += ("\n사용자가 준 사물과 장소의 표현을 살리고 이유와 동작을 접속 어미로 이어, "
                         "첫 낱말부터 끝맺음까지 바로 읽을 수 있는 한 문장으로 작성하세요.")
        label_list = bool(_KOREAN_LABEL_LIST.search(task)) and not _KOREAN_PROCEDURE_ORDER.search(task)
        if ((field and field["field"] == "이름") or label_list) and not re.search(r"인용|문장\s*전체", task):
            content, spelling = _spell_role_names(content, normalize_predicates=label_list)
            if spelling:
                reminder += "\n" + spelling
        if (field and field["field"] == "이름" and prior_dialogue
                and re.search(r"변경된|바꾼|바뀐|수정된|새로\s*맡", task)):
            for change in _KOREAN_NAME_CHANGE.finditer(task):
                value = change["quoted"] or change["name"]
                reminder += (f"\n이번 사용자 발화의 지시 “{change[0]}”에 적힌 새 값 | {value} | "
                             "변경 대상으로 지정한 항목에 이 값을 적용하고, 유지하라고 한 항목은 앞선 기록대로 읽으세요.")
        if (re.search(r"비율|백분율|퍼센트", task)
                and re.search(r"실제\s*(?:인원|개수|수량)|인원\s*수|해당\s*(?:인원|개수)", task)):
            reminder += ("\n시점별 실제 수치를 쓸 때에는 전체 수와 그중에 해당한 수를 함께 적으세요. "
                         "각 비율은 해당 수를 그 시점의 전체 수로 나누어 구하고, 수치와 비율을 각각 요청한 문단에 배치하세요.")
        if re.search(r"(?:폐기|취소|철회|제외)[^.!?。！？\n]{0,36}(?:쓰지|언급하지|넣지|빼|제외)", task):
            reminder += ("\n요청한 본문에는 확정되어 채택한 정보만 담으세요. "
                         "제외할 항목은 이전과 지금을 비교하는 구절이나 부정문에서도 생략하세요.")
        if excerpt := _scoped_source_passages(encoded[-1]["content"]):
            reminder = ("사용자가 구분해 준 범위에서 본문 기록을 원래 순서로 다시 인용합니다.\n"
                        + excerpt + "\n\n사용자의 마지막 요청\n" + task + "\n" + reminder)
        if _KOREAN_FINAL_VALUE.search(task) and (gloss := _native_count_gloss(excerpt or content)):
            reminder += "\n" + gloss
        if subtotals := _quote_subtotals(excerpt or content, task):
            reminder += "\n" + subtotals
    if not reminder:
        return encoded
    return [*encoded[:-1], {**encoded[-1], "content": content + "\n" + reminder.lstrip("\n")}]


def _is_control_token_only_args(raw_args: Any) -> bool:
    """Return True if tool-call arguments contain nothing but a Qwen3 token.

    ``raw_args`` may be a dict (Ollama's native shape) or a JSON / bare string.
    A call is considered degenerate only when it carries at least one control
    token and no other usable content, so legitimate calls such as
    ``{"command": "date"}`` or ``{"command": "echo /no_think"}`` are kept.
    """
    parsed: Any = raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
        except (json.JSONDecodeError, TypeError):
            parsed = raw_args

    if isinstance(parsed, str):
        return parsed.strip().lower() in _QWEN_CONTROL_TOKENS

    if not isinstance(parsed, dict) or not parsed:
        return False

    saw_token = False
    for value in parsed.values():
        if not isinstance(value, str):
            return False  # a non-string value is real content
        stripped = value.strip()
        if not stripped:
            continue
        if stripped.lower() in _QWEN_CONTROL_TOKENS:
            saw_token = True
        else:
            return False  # real string content
    return saw_token


def _default_num_ctx(model: str = "") -> int:
    """Default context window (tokens). Override with ``JARVIS_NUM_CTX``.

    Leave room for images and conversation. The Korean 12B profile also
    reserves room for its larger reasoning/output budget.
    """
    default = _KOREAN_CHAT_CONTEXTS.get(model, 16384)
    try:
        return int(os.environ.get("JARVIS_NUM_CTX", str(default)))
    except ValueError:
        return default


def _thinking_options(model, messages, max_tokens, kwargs) -> dict:
    """Keep brief exchanges fast and give the desktop reasoning model room to work."""
    if "think" in kwargs:
        return {} if kwargs["think"] is None else {"think": kwargs["think"]}
    from openjarvis.learning.routing.complexity import (
        KOREAN_LONG_PROSE,
        is_qwen35_4b,
        qwen35_4b_needs_thinking,
        score_complexity,
    )

    if is_qwen35_4b(model):
        question = next((m.text for m in reversed(messages) if m.role == "user"), "")
        return {"think": not kwargs.get("tools") and qwen35_4b_needs_thinking(question)}
    if model not in _KOREAN_CHAT_CONTEXTS or max_tokens < 2048 or kwargs.get("tools"):
        return {"think": False}
    question = next((m.text for m in reversed(messages) if m.role == "user"), "")
    if (question and (model == "jarvis-ko:gemma4-26b" or (
            model == "jarvis-ko:gemma4-12b" and not _KOREAN_NEXT_COMPARISON.search(question)))
            and _bounded_observation(question.rsplit("\n\n", 1)[-1], question)):
        # Keep self-contained observations grounded in the record. No hidden
        # calculation is required to distinguish a comparison from its causes.
        return {"think": False}
    if model == "jarvis-ko:gemma4-12b" and messages and messages[-1].role == "user":
        if _asks_phase_term(question):
            return {"think": True}
        prior_dialogue = any(m.role in ("user", "assistant", "tool") for m in messages[:-1])
        if asks_assistant_name(question, has_history=prior_dialogue):
            return {}  # Use this trained model's native mode for its own identity.
        # Dates and page numbers inside a long source are not arithmetic in
        # the user's final instruction. A literal requested field needs only
        # its source span. Selection and calculation still use normal routing.
        task = question.rsplit("\n\n", 1)[-1].strip()
        if _NUMBERED_PROCEDURE.search(task) and any(
            m.role == "assistant" and re.search(r"(?m)^\s*\d+[.)]\s+", m.text) for m in messages[:-1]
        ):
            return {"think": True}
        if _revision_guidance(task):
            return {"think": True}
        if _single_sentence_rewrite(task):
            return {"think": False}
        if _KOREAN_PROCEDURE_ORDER.search(task) and _KOREAN_LABEL_LIST.search(task):
            return {"think": True}
        field = KOREAN_FIELD_ONLY.search(task)
        if field and _KOREAN_CHOOSE_FIELD.search(task):
            return {"think": True}
        if (field and field["field"] in ("이름", "제목", "표제", "명칭")
                and (len(question) > 640 or any(m.role == "user" for m in messages[:-1]))
                and not _KOREAN_DERIVED_FIELD.search(task[-350:])):
            return {"think": False}
    signals = score_complexity(question).signals
    final_value = _KOREAN_FINAL_VALUE.search(question)
    if not signals["has_math"] and not signals["has_code"] and _KOREAN_LABEL_LIST.search(
        question.rsplit("\n\n", 1)[-1]
    ):
        return {"think": False}
    # Long prose can contain arithmetic and final-correction constraints too.
    # The local reasoning profile reserves enough output tokens in config.
    if (
        not signals["has_code"]
        and KOREAN_LONG_PROSE.search(question)
        and not final_value
    ):
        return {"think": True}
    # Multiple quantities in a word problem often require arithmetic even when
    # the user asks only for a clock time or a final number.
    quantities = re.findall(r"\d+(?:[,.]\d+)*", question)
    if final_value:
        quantities.extend(_KOREAN_QUANTITY.findall(question))
    return {"think": bool(
        signals["has_math"] or signals["has_code"] or signals["has_reasoning"]
        or signals["has_multi_step"] or len(quantities) >= 3
    )}


def _ollama_request_options(
    *,
    temperature: float,
    max_tokens: int,
    kwargs: Dict[str, Any],
    model: str = "",
) -> Dict[str, Any]:
    """Build Ollama ``options`` dict from generate/stream kwargs."""
    options: Dict[str, Any] = {
        "temperature": temperature,
        "num_predict": max_tokens,
    }
    if kwargs.get("num_ctx") is not None:
        options["num_ctx"] = int(kwargs["num_ctx"])
    else:
        options["num_ctx"] = _default_num_ctx(model)
    if kwargs.get("num_gpu") is not None:
        options["num_gpu"] = int(kwargs["num_gpu"])
    if kwargs.get("num_thread") is not None:
        options["num_thread"] = int(kwargs["num_thread"])
    return options


def _qwen_empty_reasoning(payload: dict, finish: str | None) -> bool:
    if finish != "length" or payload.get("think") is not True or "format" in payload:
        return False
    from openjarvis.learning.routing.complexity import is_qwen35_4b

    return is_qwen35_4b(payload["model"])


@EngineRegistry.register("ollama")
class OllamaEngine(AsyncHTTPEngineMixin, InferenceEngine):
    """Ollama backend via its native HTTP API."""

    engine_id = "ollama"

    # Ollama has no context-length overflow signal in its 400 bodies, so the
    # shared ``_raise_stream_http_error`` keeps its default (no
    # ``EngineContextLengthError`` branch, unlike the OpenAI-compat engines).

    _DEFAULT_HOST = "http://localhost:11434"
    _CATALOG_CHECK_INTERVAL = 60.0

    def __init__(
        self,
        host: str | None = None,
        *,
        timeout: float = 1800.0,
        keep_alive: str | int | None = None,
    ) -> None:
        # Priority: explicit host (from config.toml) > OLLAMA_HOST env var > default
        if host is None:
            env_host = os.environ.get("OLLAMA_HOST")
            host = env_host or self._DEFAULT_HOST
        self._host = host.rstrip("/")
        self._keep_alive = keep_alive
        # Used by the shared async streaming plumbing (AsyncHTTPEngineMixin) so a
        # wedged token read is bounded by ``timeout`` instead of hanging the
        # single event loop for the httpx default.
        self._timeout = timeout
        # Injection seam for tests: an ``httpx.MockTransport`` swapped in here drives
        # the async stream path with no real Ollama server. ``None`` in production so
        # httpx uses its default networking.
        self._async_transport: httpx.AsyncBaseTransport | None = None
        self._client = httpx.Client(base_url=self._host, timeout=timeout)
        self._next_catalog_check = 0.0
        # Last stream usage — captured from Ollama's final chunk
        self._last_stream_usage: Dict[str, int] = {}

    def generate(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        messages, kwargs = game_mode.prepare(self._host, messages, kwargs)
        msg_dicts = _chat_messages(model, messages)
        # Ollama expects tool_call arguments as dicts, not JSON strings
        for md in msg_dicts:
            for tc in md.get("tool_calls", []):
                fn = tc.get("function", {})
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        fn["arguments"] = json.loads(args)
                    except (json.JSONDecodeError, TypeError):
                        pass
        payload: Dict[str, Any] = {
            "model": model,
            "messages": msg_dicts,
            "stream": False,
            "options": _ollama_request_options(
                temperature=temperature,
                max_tokens=max_tokens,
                kwargs=kwargs,
                model=model,
            ),
        }
        if self._keep_alive is not None:
            payload["keep_alive"] = self._keep_alive
        payload.update(_thinking_options(model, messages, max_tokens, kwargs))
        # Pass tools if provided
        tools = kwargs.get("tools")
        if tools:
            payload["tools"] = tools

        # Apply structured output / JSON mode
        response_format = kwargs.get("response_format")
        if isinstance(response_format, ResponseFormat):
            payload["format"] = (
                response_format.schema
                if response_format.type == "json_schema" and response_format.schema
                else "json"
            )
        elif isinstance(response_format, dict):
            payload["format"] = "json"
        try:
            resp = self._client.post("/api/chat", json=payload)
            if resp.status_code == 400 and tools:
                # Model may not support function calling -- retry without tools
                payload.pop("tools", None)
                resp = self._client.post("/api/chat", json=payload)
            resp.raise_for_status()
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise EngineConnectionError(
                f"Ollama not reachable at {self._host}"
            ) from exc
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:500] if exc.response else ""
            raise RuntimeError(
                f"Ollama returned {exc.response.status_code}: {body}"
            ) from exc
        data = resp.json()
        requested = _checked_output(model, messages, kwargs)
        if requested and not data.get("message", {}).get("tool_calls"):
            text = data.get("message", {}).get("content") or ""
            finish = data.get("done_reason") or "stop"
            revision = requested.revision(payload, text, finish, data.get("eval_count", 0))
            if revision:
                try:
                    corrected = self._client.post("/api/chat", json=revision).raise_for_status().json()
                except httpx.HTTPError as exc:
                    logger.warning("Could not revise the requested output format: %s", type(exc).__name__)
                else:
                    amended = corrected.get("message", {}).get("content") or ""
                    if corrected.get("done") and corrected.get("done_reason"):
                        best = corrected if requested.prefer(amended, corrected["done_reason"], text, finish) else data
                        totals = {k: data.get(k, 0) + corrected.get(k, 0) for k in
                                  ("prompt_eval_count", "eval_count", "prompt_eval_duration", "eval_duration",
                                   "total_duration", "load_duration") if k in data or k in corrected}
                        data = {**best, **totals}
        # prompt_eval_count = tokens actually evaluated (KV-cache-aware).
        # estimate_prompt_tokens = full prompt size (for cost comparison).
        # We report both so downstream can use the right one:
        #   prompt_tokens        → full size (what cloud would charge)
        #   prompt_tokens_evaluated → actual compute (with KV cache)
        reported_prompt = data.get("prompt_eval_count", 0)
        estimated_prompt = estimate_prompt_tokens(messages)
        prompt_tokens = max(reported_prompt, estimated_prompt)
        prompt_tokens_evaluated = (
            reported_prompt if reported_prompt > 0 else prompt_tokens
        )
        completion_tokens = data.get("eval_count", 0)
        content = data.get("message", {}).get("content") or ""
        if not content.strip() and _qwen_empty_reasoning(payload, data.get("done_reason")):
            content = _QWEN_REASONING_LIMIT
        result: Dict[str, Any] = {
            "content": content,
            "usage": {
                "prompt_tokens": prompt_tokens,
                "prompt_tokens_evaluated": prompt_tokens_evaluated,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
            "model": data.get("model", model),
            "finish_reason": data.get("done_reason") or "stop",
        }
        # Extract timing from Ollama response (nanoseconds → seconds)
        result["ttft"] = data.get("prompt_eval_duration", 0) / 1e9
        result["engine_timing"] = {
            k: data[k]
            for k in (
                "total_duration",
                "load_duration",
                "prompt_eval_duration",
                "eval_duration",
            )
            if k in data
        }
        # Extract tool calls if present
        raw_tool_calls = data.get("message", {}).get("tool_calls", [])
        if raw_tool_calls:
            tool_calls = []
            for i, tc in enumerate(raw_tool_calls):
                fn = tc.get("function", {})
                raw_args = fn.get("arguments", "{}")
                if _is_control_token_only_args(raw_args):
                    logger.warning(
                        "Dropping Qwen3 control-token tool call %s(%r)",
                        fn.get("name", ""),
                        raw_args,
                    )
                    continue
                tool_calls.append(
                    {
                        "id": tc.get("id", f"call_{i}"),
                        "name": fn.get("name", ""),
                        "arguments": (
                            json.dumps(raw_args)
                            if isinstance(raw_args, dict)
                            else raw_args
                        ),
                    }
                )
            if tool_calls:
                result["tool_calls"] = tool_calls
        return result

    async def stream(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        from openjarvis.learning.routing.complexity import is_qwen35_4b

        if is_qwen35_4b(model) or _checked_output(model, messages, kwargs):
            async for chunk in self.stream_full(messages, model=model, temperature=temperature,
                                                max_tokens=max_tokens, **kwargs):
                if chunk.content:
                    yield chunk.content
            return
        messages, kwargs = game_mode.prepare(self._host, messages, kwargs)
        payload: Dict[str, Any] = {
            "model": model,
            "messages": _chat_messages(model, messages),
            "stream": True,
            "options": _ollama_request_options(
                temperature=temperature,
                max_tokens=max_tokens,
                kwargs=kwargs,
                model=model,
            ),
        }
        if self._keep_alive is not None:
            payload["keep_alive"] = self._keep_alive
        payload.update(_thinking_options(model, messages, max_tokens, kwargs))
        try:
            # ASYNC streaming: ``httpx.AsyncClient`` + ``aiter_lines`` never
            # blocks the event loop between tokens (the previous SYNC
            # ``self._client`` + ``iter_lines`` inside this ``async def`` blocked
            # the single uvicorn worker on every inter-token wait, serializing all
            # concurrent chats and letting one wedged read freeze the whole API).
            # The shared client keeps pooled connections across turns.
            client = self._get_async_client()
            async with client.stream("POST", "/api/chat", json=payload) as resp:
                # ``not is_success`` covers 3xx as well as 4xx/5xx and maps
                # to ``EngineConnectionError`` (matching the OpenAI-compat
                # path) instead of leaking a raw ``httpx.HTTPStatusError``.
                # With redirects off (the default) an unexpected 3xx would
                # otherwise fall through to ``aiter_lines`` and surface as a
                # silent EMPTY stream rather than a clean engine error.
                if not resp.is_success:
                    # Read the (short) error body before touching ``.text``:
                    # a streaming response is otherwise unread.
                    await resp.aread()
                    self._raise_stream_http_error(resp.status_code, resp.text)
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    content = chunk.get("message", {}).get("content", "")
                    if content:
                        yield content
                    if chunk.get("done", False):
                        reported_prompt = chunk.get("prompt_eval_count", 0)
                        est_prompt = estimate_prompt_tokens(messages)
                        full_prompt = max(reported_prompt, est_prompt)
                        evaluated = (
                            reported_prompt if reported_prompt > 0 else full_prompt
                        )
                        comp = chunk.get("eval_count", 0)
                        self._last_stream_usage = {
                            "prompt_tokens": full_prompt,
                            "prompt_tokens_evaluated": evaluated,
                            "completion_tokens": comp,
                            "total_tokens": full_prompt + comp,
                        }
                        break
        except STREAM_TRANSPORT_ERRORS as exc:
            # Transport failures (incl. a mid-stream server disconnect) map to a
            # clean error; the set is kept narrow (see STREAM_TRANSPORT_ERRORS)
            # so cancellation still propagates.
            raise EngineConnectionError(
                f"Ollama not reachable at {self._host}"
            ) from exc

    async def stream_full(
        self,
        messages: Sequence[Message],
        *,
        model: str,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        **kwargs: Any,
    ) -> AsyncIterator[StreamChunk]:
        """Yield ``StreamChunk``s including tool_calls.

        Unlike the default ``stream_full`` in the base class (which wraps
        ``stream()`` and drops tools), this posts to ``/api/chat`` with
        ``tools`` from kwargs and parses tool_calls out of the streamed
        response. Falls back to a tools-less retry on 400 (mirrors
        ``generate()``'s behaviour for models that don't support tools).
        """
        messages, kwargs = game_mode.prepare(self._host, messages, kwargs)
        msg_dicts = _chat_messages(model, messages)
        for md in msg_dicts:
            for tc in md.get("tool_calls", []):
                fn = tc.get("function", {})
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        fn["arguments"] = json.loads(args)
                    except (json.JSONDecodeError, TypeError):
                        pass

        payload: Dict[str, Any] = {
            "model": model,
            "messages": msg_dicts,
            "stream": True,
            "options": _ollama_request_options(
                temperature=temperature,
                max_tokens=max_tokens,
                kwargs=kwargs,
                model=model,
            ),
        }
        if self._keep_alive is not None:
            payload["keep_alive"] = self._keep_alive
        payload.update(_thinking_options(model, messages, max_tokens, kwargs))

        tools = kwargs.get("tools")
        if tools:
            payload["tools"] = tools

        requested = _checked_output(model, messages, kwargs)
        chunks = (self._checked_format_stream(payload, messages, requested) if requested
                  else self._run_stream(payload, messages, retry_without_tools=bool(tools)))
        async for chunk in chunks:
            yield chunk

    async def _checked_format_stream(self, payload, messages, requested: _RequestedLength | _SingleValue) -> AsyncIterator[StreamChunk]:
        # These responses have an explicit short output format. Other chats
        # continue to stream directly, including tool requests.
        selected = [c async for c in self._run_stream(payload, messages, retry_without_tools=False)]
        if selected and selected[-1].finish_reason and not any(c.tool_calls for c in selected):
            finish = selected[-1].finish_reason
            usage = selected[-1].usage or {}
            text = "".join(c.content or "" for c in selected)
            revision = requested.revision(payload, text, finish, usage.get("completion_tokens", 0))
            if revision:
                try:
                    amended = [c async for c in self._run_stream(revision, messages, retry_without_tools=False)]
                except (EngineConnectionError, RuntimeError) as exc:
                    logger.warning("Could not revise the requested output format: %s", type(exc).__name__)
                else:
                    if amended and amended[-1].finish_reason and not any(c.tool_calls for c in amended):
                        new_text = "".join(c.content or "" for c in amended)
                        other_usage = amended[-1].usage or {}
                        totals = {k: usage.get(k, 0) + other_usage.get(k, 0) for k in set(usage) | set(other_usage)}
                        if requested.prefer(new_text, amended[-1].finish_reason, text, finish):
                            selected = amended
                        self._last_stream_usage = totals
                        selected[-1] = replace(selected[-1], usage=dict(totals))
        for chunk in selected:
            yield chunk

    async def _run_stream(
        self,
        payload: Dict[str, Any],
        messages: Sequence[Message],
        *,
        retry_without_tools: bool,
    ) -> AsyncIterator[StreamChunk]:
        """Execute the streaming request and yield parsed StreamChunks."""
        try:
            # ASYNC streaming (see ``stream``): shared ``AsyncClient`` +
            # ``aiter_lines`` so rich streaming never stalls the event loop and
            # honours ``timeout``.
            client = self._get_async_client()
            async with client.stream("POST", "/api/chat", json=payload) as resp:
                if resp.status_code == 400 and retry_without_tools:
                    # Model doesn't support tools — retry without them.
                    # PRESERVED: this specific 400 path must still trigger the
                    # tools-less retry; only OTHER non-2xx responses map to
                    # EngineConnectionError below.
                    payload.pop("tools", None)
                    async for c in self._run_stream(
                        payload, messages, retry_without_tools=False
                    ):
                        yield c
                    return
                # ``not is_success`` covers 3xx as well as 4xx/5xx and maps
                # to ``EngineConnectionError`` (matching the OpenAI-compat
                # path) instead of leaking a raw ``httpx.HTTPStatusError``.
                # With redirects off (the default) an unexpected 3xx would
                # otherwise fall through to ``aiter_lines`` and surface as a
                # silent EMPTY stream rather than a clean engine error.
                if not resp.is_success:
                    await resp.aread()
                    self._raise_stream_http_error(resp.status_code, resp.text)

                finish_reason: str | None = None
                has_content = False
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    message = chunk.get("message", {}) or {}
                    content = message.get("content", "")
                    raw_tool_calls = message.get("tool_calls") or []

                    if content:
                        has_content = has_content or bool(content.strip())
                        yield StreamChunk(content=content)

                    if raw_tool_calls:
                        # Ollama emits fully-formed tool_calls in a single
                        # chunk (not fragmented). Convert to the
                        # OpenAI-delta fragment shape that agent_manager_routes
                        # expects in _merge_tool_call_fragments.
                        fragments: List[Dict[str, Any]] = []
                        for tc in raw_tool_calls:
                            fn = tc.get("function", {}) or {}
                            raw_args = fn.get("arguments", "{}")
                            if _is_control_token_only_args(raw_args):
                                logger.warning(
                                    "Dropping Qwen3 control-token tool call %s(%r)",
                                    fn.get("name", ""),
                                    raw_args,
                                )
                                continue
                            args_str = (
                                json.dumps(raw_args)
                                if isinstance(raw_args, dict)
                                else str(raw_args)
                            )
                            i = len(fragments)
                            fragments.append(
                                {
                                    "index": i,
                                    "id": tc.get("id", f"call_{i}"),
                                    "type": "function",
                                    "function": {
                                        "name": fn.get("name", ""),
                                        "arguments": args_str,
                                    },
                                }
                            )
                        if fragments:
                            yield StreamChunk(tool_calls=fragments)
                            finish_reason = "tool_calls"

                    if chunk.get("done", False):
                        reported_prompt = chunk.get("prompt_eval_count", 0)
                        est_prompt = estimate_prompt_tokens(messages)
                        full_prompt = max(reported_prompt, est_prompt)
                        evaluated = (
                            reported_prompt if reported_prompt > 0 else full_prompt
                        )
                        comp = chunk.get("eval_count", 0)
                        self._last_stream_usage = {
                            "prompt_tokens": full_prompt,
                            "prompt_tokens_evaluated": evaluated,
                            "completion_tokens": comp,
                            "total_tokens": full_prompt + comp,
                        }
                        if finish_reason is None:
                            finish_reason = chunk.get("done_reason") or "stop"
                        if not has_content and _qwen_empty_reasoning(payload, finish_reason):
                            yield StreamChunk(content=_QWEN_REASONING_LIMIT)
                        yield StreamChunk(
                            finish_reason=finish_reason,
                            usage=dict(self._last_stream_usage),
                        )
                        break
        except STREAM_TRANSPORT_ERRORS as exc:
            # See ``stream``: transport failures (incl. a mid-stream server
            # disconnect) map to a clean error; the set is kept narrow so
            # cancellation still propagates.
            raise EngineConnectionError(
                f"Ollama not reachable at {self._host}"
            ) from exc

    def list_models(self) -> List[str]:
        try:
            resp = self._client.get("/api/tags")
            resp.raise_for_status()
        except (
            httpx.ConnectError,
            httpx.TimeoutException,
            httpx.HTTPStatusError,
        ) as exc:
            logger.warning(
                "Failed to list models from Ollama at %s: %s",
                self._host,
                exc,
            )
            return []
        data = resp.json()
        return [m["name"] for m in data.get("models", [])]

    def health(self) -> bool:
        """Probe the server on every call, without enumerating models on every poll."""
        try:
            # A large local catalog makes /api/tags expensive. Still check it at
            # startup, after failures and once a minute to detect catalog errors.
            if monotonic() < self._next_catalog_check:
                probe = self._client.get("/api/version", timeout=2.0)
                if probe.status_code == 200:
                    try:
                        body = probe.json()
                    except ValueError:
                        body = None
                    if isinstance(body, dict) and body.get("version"):
                        return True
                # Older servers and proxies may expose tags but not version.
                # Fall through to the original probe instead of assuming a failure.
            resp = self._client.get("/api/tags", timeout=2.0)
            healthy = resp.status_code == 200
            self._next_catalog_check = (
                monotonic() + self._CATALOG_CHECK_INTERVAL if healthy else 0.0
            )
            return healthy
        except Exception as exc:
            self._next_catalog_check = 0.0
            logger.debug("Ollama health check failed at %s: %s", self._host, exc)
            return False

    def close(self) -> None:
        self._client.close()
        self._close_async_client()


__all__ = ["OllamaEngine"]
