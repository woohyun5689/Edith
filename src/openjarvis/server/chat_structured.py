"""Calculate sourced values and render explicit formats for local Qwen 4B chat."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.types import Message, Role
from openjarvis.engine._stubs import ResponseFormat
from openjarvis.learning.routing.complexity import qwen35_4b_needs_thinking

_CLOCK = re.compile(
    r"(?<![\d:])(?:(?P<hour>\d{1,2}):(?P<minute>[0-5]\d)(?![\d:])|"
    r"(?P<period>오전|오후)?\s*(?P<k_hour>\d{1,2})\s*시(?!간)"
    r"(?:\s*(?P<k_minute>[0-5]?\d)\s*분)?)"
)
_CLOCK_VALUE = r"(?:[01]\d|2[0-3]):[0-5]\d"
_DURATION = re.compile(r"(\d{1,5})\s*시간(?:\s*(\d{1,4})\s*분)?|(\d{1,5})\s*분")
_END_TIME = re.compile(r"마치|끝나|끝날|종료|완료|몇\s*시|HH:MM", re.I)
_TIMED_OPERATION = re.compile(r"시작|부터|소요|걸리|걸려|지나|뒤에|더해")
_BACKWARD_CLOCK = re.compile(
    r"역산|몇\s*시[^.!?\n]{0,18}(?:시작|출발|나가)|전에\s*(?:시작|출발|나가)"
)
_NON_SEQUENTIAL = re.compile(r"동시에|병렬|겹치|반복|매회|둘\s*중|아니면|(?:작업|공정)\s*\d+\s*번")
_CLOCK_REPLY = re.compile(r"HH\s*:\s*MM(?:\s*만|\s*(?:형식)?(?:으로|로|\s*한\s*줄))", re.I)
_NO_LAST_BREAK = re.compile(r"마지막[^.!?\n]{0,45}(?:쉬지|휴식하지|휴식[은을]?\s*없|빼|제외)")
_BETWEEN_BREAK = re.compile(
    r"(?:작업|공정|단계)\s*사이(?:마다|에는|에)?[^.!?\n\d]{0,30}"
    r"(\d{1,4})\s*분(?:씩)?\s*(?:쉬|휴식)"
)
_BUNDLE = r"묶음|상자|박스|팩"
_ITEM = r"장|개|권|병|자루|봉지|통"
_BUNDLE_SIZE = re.compile(
    rf"(\d[\d,]*)\s*({_ITEM})(?:짜리|들이|씩)?\s*({_BUNDLE})|"
    rf"(?:한\s*)?({_BUNDLE})\s*(?:당|에)\s*(\d[\d,]*)\s*({_ITEM})"
)
_TOTAL = re.compile(r"(?:전체|총)\s*(\d[\d,]*)\s*(?:장|개|권|병|자루|봉지|통)")
_PEOPLE = re.compile(r"(\d[\d,]*)\s*명")
_EACH = re.compile(rf"(?:1\s*인당|한\s*명당)\s*(\d[\d,]*)\s*(?:{_ITEM})|"
                   rf"(\d[\d,]*)\s*(?:{_ITEM})씩")
_STOCK = re.compile(rf"(?:재고(?:는|가)?|창고(?:에|엔))\s*(\d[\d,]*)\s*(?:{_ITEM})")
_JSON_REPLY = re.compile(
    r"\bJSON\s*(?:(?:형식|객체|배열|형태)(?:\s*하나)?)?\s*(?:으로|로|만)(?!\s*해석)", re.I
)
_JSON_KEYS = re.compile(r"\b([A-Za-z_]\w*(?:\s*[,，]\s*[A-Za-z_]\w*)+)\s*키(?:를|로|가)")
_PIPE_REPLY = re.compile(
    r"""[“"‘'「\x60]([^”"’'」\x60\n]{1,90}\|[^”"’'」\x60\n]{1,90})[”"’'」\x60]\s*(?:형식|으로|만)|"""
    r"(?m:^[ \t]*([\w/ ()]+(?:[ \t]*\|[ \t]*[\w/ ()]+)+)[ \t]*형식)"
)
_MISSING_REPLY = re.compile(r"""없(?:으면|다면)\s*[“"‘'「]([^”"’'」\n]{1,40})[”"’'」]\s*(?:이라고만|라고만|으로만|만)""")
_ARROW_REPLY = re.compile(r"화살표(?:로|를\s*써서)[^.!?\n]{0,16}(?:연결|이어|표시)")
_SENTENCES = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
_SENTENCE_REPLY = re.compile(
    r"(?<![\w])(?P<count>한|두|세|네|다섯|\d{1,2})\s*문장"
    r"(?:만(?:으로)?|으로(?:만)?)\s*(?:써|작성|답|정리|적|설명|말)"
)
_UNIT_NAMES = {
    "밀리미터": "mm", "센티미터": "cm", "미터": "m", "킬로미터": "km",
    "그램": "g", "킬로그램": "kg", "초": "s", "분": "min", "시간": "h",
    "섭씨": "c", "화씨": "f", "켈빈": "k",
}
_UNITS = "|".join(_UNIT_NAMES) + r"|mm|cm|km|kg|lb|min|in|ft|°[cf]|[msghcfk]"
_UNIT_REQUEST = re.compile(
    rf"\s*(?P<value>[+-]?(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?)\s*(?P<source>{_UNITS})"
    rf"\s*(?:을|를)?\s*(?P<target>{_UNITS})(?:으)?로\s*"
    r"(?:환산(?:해|하면)?|변환(?:해|하면)?|바꿔|바꾸면|하면)\s*"
    r"(?:줘요?|주세요|얼마(?:야|예요|인가요)?|알려\s*줘)?"
    r"(?:\s*[, .]?\s*(?:숫자|값)만(?:\s*(?:써|적어|말해|알려)\s*(?:줘|주세요)?)?)?"
    r"[.!?]?\s*",
    re.I,
)
_MINUTE = Annotated[int, Field(ge=0, le=10080)]
_QUANTITY = Annotated[int, Field(ge=0, le=10**9)]


class _Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    start_hhmm: str = Field(pattern=rf"^{_CLOCK_VALUE}$", description="원문에 나온 시작 시각")
    task_minutes: list[_MINUTE] = Field(min_length=1, max_length=32, description="작업만의 소요 시간(분), 원문 순서")
    break_between_minutes: _MINUTE = Field(description="연속 작업 사이에 한 번 쉬는 분. 휴식이 없으면 0")
    break_after_last_minutes: _MINUTE = Field(description="명시된 마지막 작업 뒤 휴식(분). 없거나 하지 않으면 0")


class _BundlePurchase(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    people: _QUANTITY = Field(gt=0, description="참가자 인원")
    each: _QUANTITY = Field(gt=0, description="참가자 한 명에게 나눠줄 양")
    reserve: _QUANTITY = Field(description="참가자 몫과 별도로 두는 예비 수량. 없으면 0")
    stock: _QUANTITY = Field(description="추가 구매하기 전 재고")
    pack_size: _QUANTITY = Field(gt=0, description="한 묶음에 들어 있는 수량")


@dataclass(frozen=True)
class _Reply:
    instruction: str
    render: Callable[[Any], str]
    schema: dict | None = None
    calculation: bool = False


def _clock_value(match: re.Match[str]) -> str:
    hour = int(match["hour"] or match["k_hour"])
    minute = int(match["minute"] or match["k_minute"] or 0)
    if match["period"]:
        if not 1 <= hour <= 12:
            raise ValueError("invalid AM/PM hour")
        hour = hour % 12 + (12 if match["period"] == "오후" else 0)
    if not 0 <= hour < 24:
        raise ValueError("invalid clock")
    return f"{hour:02d}:{minute:02d}"


def _unit_reply(question: str) -> _Reply | None:
    match = _UNIT_REQUEST.fullmatch(question)
    if not match:
        return None
    from openjarvis.tools.templates.loader import ToolTemplate

    def render(_: Any) -> str:
        number, _, _ = ToolTemplate.convert_units({
            "value": match["value"].replace(",", ""),
            "from_unit": _UNIT_NAMES.get(match["source"], match["source"]),
            "to_unit": _UNIT_NAMES.get(match["target"], match["target"]),
        }).partition(" ")
        return number if re.search(r"숫자만|값만", question) else f"{number} {match['target']}"

    return _Reply("", render, calculation=True)


def _schedule_reply(question: str, task: str) -> _Reply | None:
    clocks = list(_CLOCK.finditer(question))
    if len(clocks) != 1 or not (_END_TIME.search(task) and _TIMED_OPERATION.search(question)):
        return None
    if (_BACKWARD_CLOCK.search(task) or _NON_SEQUENTIAL.search(question)
            or re.search(r"안내문|영업일|공휴일|시간대|(?:예시|가정)\s*\d", task)):
        return None
    try:
        start = _clock_value(clocks[0])
    except ValueError:
        return None
    durations = Counter(
        duration
        for hours, minutes, minutes_only in _DURATION.findall(_CLOCK.sub("", question))
        if (duration := int(hours or 0) * 60 + int(minutes or minutes_only or 0))
    )
    if not durations:
        return None

    def render(data: Any) -> str:
        values = _Schedule.model_validate(data)
        cited = Counter(n for n in (
            *values.task_minutes, values.break_between_minutes, values.break_after_last_minutes
        ) if n)
        if values.start_hhmm != start or cited != durations:
            raise ValueError("unverified schedule inputs")
        between = _BETWEEN_BREAK.search(question)
        if between and values.break_between_minutes != int(between[1]):
            raise ValueError("incorrect interval")
        if _NO_LAST_BREAK.search(question) and values.break_after_last_minutes:
            raise ValueError("unexpected final break")
        hour, minute = map(int, start.split(":"))
        total = hour * 60 + minute + sum(values.task_minutes)
        total += (len(values.task_minutes) - 1) * values.break_between_minutes
        total += values.break_after_last_minutes
        days, minute_of_day = divmod(total, 24 * 60)
        hour, minute = divmod(minute_of_day, 60)
        result = f"{hour:02d}:{minute:02d}"
        if _CLOCK_REPLY.search(task) or re.search(r"(?:시각|몇\s*시)(?:을)?만", task):
            return result
        day = "다음 날 " if days == 1 else f"{days}일 뒤 " if days else ""
        return f"{day}{result}에 끝나요."

    return _Reply(
        "원문에서 일정 계산에 쓸 입력값만 JSON으로 옮기세요. 작업과 휴식을 구분하세요.",
        render, _Schedule.model_json_schema(), calculation=True,
    )


def _bundle_reply(question: str, task: str) -> _Reply | None:
    bundles = list(_BUNDLE_SIZE.finditer(question))
    people = _PEOPLE.search(question)
    if len(bundles) != 1 or not (
        people and re.search(r"재고|창고|보유", question)
        and re.search(r"최소|몇", task) and re.search(r"구매|주문|사야", task)
    ):
        return None
    bundle = bundles[0]
    size, item_unit, pack_unit = bundle.groups()[:3] if bundle[1] else (bundle[5], bundle[6], bundle[4])
    source = Counter(int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", question))
    each = _EACH.search(question)
    stock = _STOCK.search(question)
    total = _TOTAL.search(question)
    want_remainder = bool(re.search(r"\||남는|남을|남은|잔량", task[-180:]))

    def render(data: Any) -> str:
        values = _BundlePurchase.model_validate(data)
        if values.pack_size != int(size.replace(",", "")) or Counter(
            n for n in (values.people, values.each, values.reserve, values.stock, values.pack_size) if n
        ) - source:
            raise ValueError("unverified purchase inputs")
        if (values.people != int(people[1].replace(",", ""))
                or (each and values.each != int((each[1] or each[2]).replace(",", "")))
                or (stock and values.stock != int(stock[1].replace(",", "")))):
            raise ValueError("purchase inputs disagree with source")
        needed = values.people * values.each + values.reserve
        if total and needed != int(total[1].replace(",", "")):
            raise ValueError("purchase total disagrees with source")
        shortage = max(0, needed - values.stock)
        bundles = (shortage + values.pack_size - 1) // values.pack_size
        remaining = values.stock + bundles * values.pack_size - needed
        result = f"{bundles}{pack_unit}"
        return f"{result} | {remaining}{item_unit}" if want_remainder else result

    return _Reply(
        "원문에서 인원, 1인당 수량, 예비 수량, 현재 재고, 한 묶음의 수량만 JSON으로 옮기세요.",
        render, _BundlePurchase.model_json_schema(), calculation=True,
    )


def _values_reply(instruction: str, joiner: str, *, count: int | None = None) -> _Reply:
    def render(data: Any) -> str:
        values = data["values"] if isinstance(data, dict) else None
        if not isinstance(values, list) or not values or (count is not None and len(values) != count):
            raise ValueError("incorrect number of output fields")
        if any(not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value
               for value in values):
            raise ValueError("output fields must be single-line strings")
        values = [value.strip() for value in values]
        if joiner == " ":
            if any(re.search(r"[.!?。！？]\s+\S", value) for value in values):
                raise ValueError("multiple sentences in an output field")
            values = [value if value.endswith((".", "!", "?", "。", "！", "？")) else value + "."
                      for value in values]
        elif any(joiner.strip() in value for value in values):
            raise ValueError("output field contains the field separator")
        return joiner.join(values)

    array = {"type": "array", "items": {"type": "string"}, "minItems": count or 1}
    if count:
        array["maxItems"] = count
    return _Reply(instruction, render, {
        "type": "object", "properties": {"values": array}, "required": ["values"],
        "additionalProperties": False,
    })


def _scalar_reply(instruction: str, schema: dict, render: Callable[[Any], str]) -> _Reply:
    return _Reply(instruction, lambda data: render(data["value"]), {
        "type": "object", "properties": {"value": schema}, "required": ["value"],
        "additionalProperties": False,
    })


def _requested_format(task: str) -> _Reply | None:
    if _JSON_REPLY.search(task):
        keys_match = _JSON_KEYS.search(task)
        keys = re.split(r"\s*[,，]\s*", keys_match[1]) if keys_match else None
        kind = list if re.search(r"\bJSON\s*배열", task, re.I) else dict
        object_schema: dict[str, Any] = {"type": "object"}
        if keys:
            object_schema.update(properties={key: {} for key in keys}, required=keys, additionalProperties=False)

        def render(data: Any) -> str:
            if not isinstance(data, kind):
                raise ValueError("JSON does not match requested type")
            values = data if kind is list else [data]
            if keys and any(not isinstance(value, dict) or set(value) != set(keys) for value in values):
                raise ValueError("JSON does not match requested fields")
            return json.dumps(data, ensure_ascii=False, allow_nan=False)

        schema = {"type": "array", "items": object_schema if keys else {}} if kind is list else object_schema
        return _Reply("사용자가 요청한 JSON 값만 작성하세요.", render, schema)
    pipe = _PIPE_REPLY.search(task)
    if pipe:
        fields = [field.strip() for field in (pipe[1] or pipe[2]).split("|")]
        if 2 <= len(fields) <= 8 and all(fields):
            return _values_reply(
                "다음 필드 순서대로 values 배열에 값만 넣으세요. " + ", ".join(fields),
                " | ", count=len(fields),
            )
    if _ARROW_REPLY.search(task):
        return _values_reply("요청한 최종 순서대로 values 배열에 각 항목만 넣으세요.", " → ")
    sentences = _SENTENCE_REPLY.search(task)
    if sentences:
        word = sentences["count"]
        count = int(word) if word.isdigit() else _SENTENCES[word]
        if 1 <= count <= 12:
            return _values_reply("완성된 답변의 각 문장을 values 배열에 하나씩 넣으세요.", " ", count=count)
    missing = _MISSING_REPLY.search(task)
    if missing:
        def render_missing(value: Any) -> str:
            if value is None or (isinstance(value, str) and value.strip().lower() == "null"):
                return missing[1]
            if not isinstance(value, str):
                raise ValueError("invalid literal reply")
            return value.strip()

        return _scalar_reply(
            "자료에서 확인한 값을 value에 넣으세요. 자료에 없으면 value는 null입니다.",
            {"type": ["string", "null"]}, render_missing,
        )
    if _CLOCK_REPLY.search(task) and not re.search(r"각각|(?:두|여러)\s*(?:개의?\s*)?시각", task):
        def clock_only(value: Any) -> str:
            if not isinstance(value, str) or not re.fullmatch(_CLOCK_VALUE, value):
                raise ValueError("invalid clock reply")
            return value

        return _scalar_reply(
            "요청한 시각 하나를 24시간제 HH:MM으로 value에 넣으세요.",
            {"type": "string", "pattern": rf"^{_CLOCK_VALUE}$"}, clock_only,
        )
    return None


class StructuredChatAgent(BaseAgent):
    """Emit a server-rendered answer with at most one Qwen completion."""

    agent_id = "structured_chat"
    handles_direct_commands = True

    def __init__(self, engine, request, reply: _Reply, *, bus=None):
        self._reply = reply
        self._think = not reply.calculation and qwen35_4b_needs_thinking(request.messages[-1].content)
        max_tokens = 384 if reply.calculation else max(request.max_tokens, 6144 if self._think else 0)
        super().__init__(engine, request.model, bus=bus, max_tokens=max_tokens,
                         temperature=0 if reply.calculation else request.temperature)

    def run(self, input: str, context=None, **kwargs: Any) -> AgentResult:
        self._emit_turn_start(input)
        result: dict[str, Any] = {}
        finish = "stop"
        try:
            data = None
            if self._reply.schema is not None:
                if self._reply.calculation:
                    messages = [Message(role=Role.SYSTEM, content=self._reply.instruction),
                                Message(role=Role.USER, content=input)]
                else:
                    messages = self._build_messages(input, context)
                    messages[-1] = Message(
                        role=Role.USER, content=f"{input}\n\n{self._reply.instruction}",
                    )
                result = self._generate(
                    messages, response_format=ResponseFormat("json_schema", self._reply.schema),
                    think=self._think,
                )
                finish = result.get("finish_reason") or "stop"
                if finish == "length":
                    raise ValueError("incomplete structured reply")
                data = json.loads(result.get("content") or "")
            answer = self._reply.render(data)
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("empty structured reply")
        except (ValueError, KeyError, TypeError):
            if finish == "length":
                answer = "응답 한도에 도달했어요. 요청을 작은 단계로 나눠 다시 물어봐 주세요."
            elif self._reply.calculation:
                answer = "계산에 필요한 값을 확인하기 어려워요. 시작 시각과 소요 시간 또는 수량과 단위를 확인해 주세요."
            else:
                answer = "요청한 형식으로 답을 확인하기 어려워요. 출력할 항목을 다시 알려 주세요."
        self._emit_turn_end(content_length=len(answer))
        return AgentResult(content=answer, turns=1, metadata={**result.get("usage", {}), "finish_reason": finish})


def structured_chat_agent_for(engine, request, *, bus=None) -> StructuredChatAgent | None:
    question = request.messages[-1].content.strip()
    task = question.rsplit("\n\n", 1)[-1]
    reply = (
        _unit_reply(question) or _schedule_reply(question, task)
        or _bundle_reply(question, task) or _requested_format(task)
    )
    return StructuredChatAgent(engine, request, reply, bus=bus) if reply else None
