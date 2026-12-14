"""Check explicit minimum-length code requests before returning a local answer."""

from __future__ import annotations

import ast
import logging
import re

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.core.types import Message, Role
from openjarvis.engine._base import EngineConnectionError

_CODE = re.compile(r"코드|코딩|프로그램|스크립트|\b(?:code|program|script)\b", re.I)
_WRITE = re.compile(
    r"짜|작성|만들|구현|써\s*줘|생성|\b(?:write|build|implement|generate|create)\b",
    re.I,
)
_MINIMUM = re.compile(
    r"(?<![\d.,])([1-9][\d,]*)\s*줄\s*이상|"
    r"(?:최소|적어도|at\s+least|minimum\s+of)\s*([1-9][\d,]*)\s*(?:줄|lines?\b)",
    re.I,
)
_FENCE = re.compile(
    r"^ *(?P<fence>`{3,}|~{3,})(?P<lang>[^\n]*)\n(?P<code>.*?)^ *(?P=fence)[ \t]*$",
    re.M | re.S,
)


def minimum_code_lines(text: str) -> int | None:
    if not (_CODE.search(text) and _WRITE.search(text)):
        return None
    match = _MINIMUM.search(text)
    if match:
        digits = (match[1] or match[2]).replace(",", "")
        if len(digits) <= 8:
            return int(digits)
    return None


def _measure(
    answer: str, python_requested: bool, raw_requested: bool = False
) -> tuple[bool, int]:
    blocks = [(m["lang"].strip().lower(), m["code"]) for m in _FENCE.finditer(answer)]
    if re.search(r"(?m)^[ \t]*(?:`{3,}|~{3,})", _FENCE.sub("", answer)):
        return False, 0
    if not blocks and (python_requested or raw_requested):
        blocks = [("python" if python_requested else "", answer)]
    count = sum(bool(line.strip()) for _, code in blocks for line in code.splitlines())
    if not count:
        return False, 0
    for language, code in blocks:
        if language in {"python", "py", "python3"} or (
            not language and python_requested
        ):
            try:
                ast.parse(code)
            except (SyntaxError, ValueError, RecursionError):
                return False, count
    return True, count


class CheckedCodeAgent(BaseAgent):
    agent_id = "checked_code"
    handles_direct_commands = True

    def __init__(self, *args, minimum: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.minimum = minimum

    def run(self, input, context=None, **kwargs):
        self._emit_turn_start(input)
        messages = self._build_messages(input, context)
        python_requested = bool(re.search(r"파이썬|python", input, re.I))
        raw_requested = bool(
            re.search(
                r"코드만|마크다운\s*없이|raw code|no markdown|code only", input, re.I
            )
        )
        instruction = (
            f"요청한 기능을 실행할 수 있는 완성된 소스 코드를 작성하세요. "
            f"빈 줄을 제외하고 최소 {self.minimum}줄입니다. 필요한 기능과 오류 처리, "
            "사용성을 구현해 분량을 채우세요. 언어를 표시한 코드 블록을 사용하되 "
            "사용자가 명시한 출력 형식과 언어를 우선하세요."
        )
        messages[-1] = Message(role=Role.USER, content=f"{input}\n\n{instruction}")
        best = ""
        best_score = (False, 0)
        totals = {}
        for attempt in range(2):
            try:
                result = self._generate(messages)
            except EngineConnectionError:
                if not best:
                    raise
                logging.getLogger(__name__).warning(
                    "Code revision failed; returning the checked draft", exc_info=True
                )
                break
            for key, value in (result.get("usage") or {}).items():
                if key in {
                    "prompt_tokens",
                    "completion_tokens",
                    "total_tokens",
                } and isinstance(value, int):
                    totals[key] = totals.get(key, 0) + value
            answer = self._strip_think_tags(result.get("content", "")).strip()
            score = _measure(answer, python_requested, raw_requested)
            if not best or score > best_score:
                best, best_score = answer, score
            if score[0] and score[1] >= self.minimum:
                break
            if attempt == 0:
                messages.extend(
                    [
                        Message(role=Role.ASSISTANT, content=answer),
                        Message(
                            role=Role.USER,
                            content=(
                                f"확인한 코드 분량은 {score[1]}줄입니다. "
                                f"최소 {self.minimum}줄과 문법을 확인하고 "
                                "전체 코드를 다시 작성해 주세요."
                            ),
                        ),
                    ]
                )
        if not best_score[0] or best_score[1] < self.minimum:
            best += (
                f"\n\n완전한 코드 블록과 최소 {self.minimum}줄 조건을 "
                "모두 확인하지 못했습니다."
            )
        self._emit_turn_end(content_length=len(best))
        return AgentResult(content=best, turns=attempt + 1, metadata=totals)
