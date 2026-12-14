from __future__ import annotations

import re

# The desktop sends speaking style and its device clock as supplemental context.
DESKTOP_VOICE_CONTEXT = "openjarvis_voice_context"

KOREAN_FIELD_ONLY = re.compile(
    r"(?P<field>이름|제목|표제|명칭|시각)만(?:을)?\s*"
    r"(?:(?:적어|써|알려|말해|보여)\s*(?:줘요?|주세요|줄래요?)?)?[.!?。！？\s]*$"
)
_KOREAN_SIMPLE_NAME_QUESTION = re.compile(
    r"(?:혹시\s+)?(?:(?P<subject>너(?:의)?|네|니|당신(?:의)?)\s*)?이름\s*"
    r"(?:[이은]\s*)?(?:뭐(?:야|예요|에요|지|죠|니|냐)?|뭔(?:가요|데요?|지)|뭡니까|"
    r"무엇(?:이야|이지|인가요|입니까|이에요|이죠)?)?[.!?。！？\s]*"
)


def asks_assistant_name(content: str, *, has_history: bool) -> bool:
    """Recognize a name question addressed to the current assistant."""
    field = KOREAN_FIELD_ONLY.search(content)
    if field and field["field"] == "이름":
        subject = content[:field.start()].strip()
        return subject in {"너", "너의", "네", "니", "당신", "당신의"} or (
            not subject and not has_history
        )
    question = _KOREAN_SIMPLE_NAME_QUESTION.fullmatch(content.strip())
    return bool(question and (question["subject"] or not has_history))
