"""Retrieve a small set of desktop intent examples without model inference."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from math import fsum, log, sqrt

logger = logging.getLogger(__name__)

MAX_EXAMPLES = 2
MAX_QUERY_LENGTH = 400
MAX_GUIDANCE_LENGTH = 300
MIN_SIMILARITY = 0.18

_HEADER = "\n다음은 도구 선택 예시입니다. 이번 요청의 정보로 도구 하나를 호출하세요."

# Equivalent words share a feature so a new title or spacing does not dominate
# the match. Features affect which examples are shown, never which tools run.
_CONCEPT_PATTERNS = {
    "media": r"유\s*튜\s*브|youtube|재생기|플레이어|영상|동영상|노래|뮤직|음악|듣고",
    "start": r"틀어|재생해|들려|듣고 싶|배경으로|화면에 띄|영상으로 보고",
    "advance": (
        r"건너뛰|스킵|다음\s*(?:편|거|걸|곡|순서|순번|차례)|다른 걸|넘어가"
        r"|이미\s*(?:봤|본|시청)|(?:본|봤던)\s*(?:편|영상)"
    ),
    "again": (
        r"다시\s*(?:틀|재생|시작|보|열|듣)|한\s*번\s*더|재연결|처음부터"
        r"|첫 (?:부분|장면|구간)|앞부분"
    ),
    "stop": r"그만 (?:듣|보|틀)|여기까지만|멈춰|멈추|닫아|끄고|꺼 줘|재생.*종료",
    "upload": (
        r"업로드|(?:새로 |최근 )?올라\s*(?:온|왔)|새\s*(?:회차|영상)|신작"
        r"|올린 편|게시한 편"
    ),
    "within": r"이내|사이에?|안쪽|안에 |동안",
    "ago": r"(?:시간|일|흘|분)\s*전",
    "mail": r"지\s*메일|gmail|이메일|수신함|받은\s*편지|메일|편지",
    "unread": (
        r"안\s*(?:읽|열어|본|봤)|미열람|미확인|읽지 않|열어 보지 않|못\s*(?:읽|본|연)"
    ),
    "received": r"도착|들어온|방금 온|오늘 온|수신",
    "calendar": r"약속|스케줄|일정|캘린더|달력|잡혀 있|잡힌",
    "today": r"오늘|금일|당일|아침부터",
    "tomorrow": r"내일|하루\s*뒤|다음날",
    "week": r"이번\s*주|금주|주간|한\s*주",
    "recent": r"최근|가까운 날짜|다가오는|최신|마지막에|요즘",
    "upcoming": r"앞으로|다가오는|곧 있을|가장 먼저|제일 가까운|가까운 날짜",
    "drive": r"(?:구글\s*)?드라이브|google drive|내 drive",
    "discord": r"디스코드|디코|discord",
    "draft": r"초안|받는 사람|dm|쪽지|전해\s*줘|보낼 말",
    "weather": (
        r"날씨|기온|강수|우산|겉옷|춥|추울|쌀쌀|비\s*(?:올|오가|오나|가 오)|바람|체감"
    ),
    "arithmetic": (
        r"계산|나눠|나누|몫|각자|한\s*(?:사람|명)당|얼마씩|할인|합친|더하면|엔분"
        r"|빼(?:면|고)|제하(?:면|고)|남는.{0,10}얼마"
    ),
    "convert": r"환산|변환|단위|센티미터|밀리리터|킬로그램|파운드|화씨|인치|갤런",
    "count": r"글자\s*수|자수|몇\s*글자|몇\s*단어|문자\s*수|몇\s*자",
    "date": r"요일|오늘 날짜|오늘이 며칠|올해 몇 번째 주",
    "web": r"인터넷|웹에서|공식\s*(?:안내|공지|페이지)|출처|공개된 공지",
    "personal_docs": r"내\s*(?:자료|노트|문서)|저장해 둔 자료|지식 자료|노트 모음",
    "remember": r"기억|다음 대화|내 선호|평소.{0,8}선호|나중에도.{0,5}써",
    "pdf": r"\bpdf\b|\.pdf",
    "transcribe": r"녹음|녹취|받아\s*쓰|옮겨\s*적|말 내용을|전사|음성 파일|자막|발화",
    "files": r"폴더|디렉터리|파일 목록|파일 이름|로컬 파일|내 컴퓨터",
    "duplicates": r"중복|복제본|두\s*번\s*들어|같은\s*(?:내용|파일)|겹치",
    "currency": r"환율|환전|\b(?:eur|usd|krw|jpy)\b|유로|달러|파운드",
    "approval": r"승인|내 확인을 기다리|허가 요청",
    "image": r"그림|이미지|삽화|일러스트|그려",
    "explanation": r"차이|원리|뜻|무슨 개념|어떻게 (?:쓰|달라|다르)|사용법|설명만|이유",
    "writing": r"문구|문장|공손|번역|영어로|존댓말|다듬",
    "no_action": (
        r"(?:틀|재생하|조회하|생성하|열|보내)지\s*(?:마|말)|예시로|방법만"
        r"|공손한지|문장만.{0,12}(?:번역|바꿔)"
    ),
    "missing": (
        r"아직.{0,12}(?:안\s*정했|생각.{0,3}안|모르)|나중에 알려|"
        r"경로.{0,12}(?:잠시 후|나중|줄게)"
    ),
}
_CONCEPTS = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in _CONCEPT_PATTERNS.items()
}
_AMOUNT_DIGITS = "영공일이삼사오육칠팔구"
_AMOUNT_VALUES = dict(zip(_AMOUNT_DIGITS, (0, 0, *range(1, 10)), strict=True))
_AMOUNT_WORD = rf"[\d,{_AMOUNT_DIGITS}십백천만]+"
_WON = re.compile(
    rf"(?<![\w.])(?P<sign>-|마이너스[ \t]+)?"
    rf"(?P<amount>{_AMOUNT_WORD}(?:[ \t]+{_AMOUNT_WORD}){{0,5}})[ \t]*원"
)
_AMOUNT_COEFFICIENT = rf"[0-9]*|[{_AMOUNT_DIGITS}]"
_SMALL_AMOUNT = re.compile(
    rf"(?:({_AMOUNT_COEFFICIENT})천)?(?:({_AMOUNT_COEFFICIENT})백)?"
    rf"(?:({_AMOUNT_COEFFICIENT})십)?([0-9]+|[{_AMOUNT_DIGITS}])?"
)
_SUBTRACTION_PREFIX = re.compile(r"\s*(?:(?:총|전체|예산|잔액)(?:이|은)?\s*)?")
_SUBTRACTION_BETWEEN = re.compile(
    r"\s*에서\s*(?:(?:교통비|식비|수수료|할인액|비용|이미\s*낸)\s*)?"
)
_SUBTRACTION_SUFFIX = re.compile(
    r"\s*(?:을|를|만)?\s*(?:제하|빼|제외하|차감하)(?:고|면)\s*"
    r"(?:나면\s*)?(?:(?:남는|남은)\s*(?:건|게|돈|금액)(?:은|이|이니)?\s*)?"
    r"(?:(?:얼마|몇\s*원)(?:냐|야|인가요|니|지|죠|예요|일까)?|"
    r"계산해(?:\s*(?:줘|주세요|줄래))?|알려\s*줘)[\s.!?~。！？]*"
)


@dataclass(frozen=True, slots=True)
class _Example:
    text: str
    tool: str
    hint: str = ""
    context: str = ""

    def format(self) -> str:
        context = f"[{self.context} 결과 직후] " if self.context else ""
        hint = f" ({self.hint})" if self.hint else ""
        return f"\n- {context}{self.text} → {self.tool}{hint}"


@dataclass(frozen=True, slots=True)
class _Index:
    examples: list[_Example]
    postings: dict[str, list[int]]
    weights: dict[str, float]
    norms: list[float]
    unseen_weight: float


def _features(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    compact = "".join(character for character in normalized if character.isalnum())
    terms = {
        compact[start : start + width]
        for width in (2, 3)
        for start in range(len(compact) - width + 1)
    }
    concepts = {
        f"@{name}" for name, pattern in _CONCEPTS.items() if pattern.search(normalized)
    }
    return terms | concepts


def _view_hints(features: set[str]) -> dict[str, str]:
    hints = {}
    if "@today" in features:
        hints["gmail"] = "today-unread" if "@unread" in features else "today"
    elif "@unread" in features:
        hints["gmail"] = "unread"
    periods = [
        period for period in ("today", "tomorrow", "week") if f"@{period}" in features
    ]
    if len(periods) == 1:
        hints["gcalendar"] = periods[0]
    elif not periods and "@upcoming" in features:
        hints["gcalendar"] = "recent"
    return hints


def _won_amounts(utterance: str):
    def number(part):
        match = _SMALL_AMOUNT.fullmatch(part)
        if not match:
            return None
        result = 0
        for digit, scale in zip(match.groups(), (1000, 100, 10, 1), strict=True):
            if digit is not None:
                value = (
                    int(digit) if digit.isdecimal() else _AMOUNT_VALUES.get(digit, 1)
                )
                result += value * scale
        return result

    for match in _WON.finditer(utterance):
        spoken = match["amount"].strip()
        if len(spoken) > 32:
            continue
        digits = "".join(spoken.split()).replace(",", "")
        first, marker, last = digits.partition("만")
        high = number(first) if first else 1 if marker else 0
        low = number(last) if marker else 0
        if high is None or low is None:
            continue
        amount = high * 10000 + low if marker else high
        if match["sign"]:
            amount = -amount
        yield match, amount


def _spoken_won(utterance: str) -> str:
    facts = []
    for match, amount in _won_amounts(utterance):
        if not re.search(r"[만천백십]", match["amount"]):
            continue
        spoken = (match["sign"] or "") + match["amount"]
        facts.append(f"{spoken} 원 = {amount}원")
        if len(facts) == 3:
            break
    return "\n이번 요청에서 들은 금액 " + ", ".join(facts) if facts else ""


def explicit_won_subtraction(utterance: str) -> str | None:
    if len(utterance) > MAX_QUERY_LENGTH:
        return None
    amounts = list(_won_amounts(utterance))
    if len(amounts) != 2:
        return None
    (first, total), (second, deduction) = amounts
    if (
        _SUBTRACTION_PREFIX.fullmatch(utterance[: first.start()])
        and _SUBTRACTION_BETWEEN.fullmatch(utterance[first.end() : second.start()])
        and _SUBTRACTION_SUFFIX.fullmatch(utterance[second.end() :])
    ):
        return f"{total} - {deduction}"
    return None


def explicit_view(tool: str, utterance: str) -> str | None:
    """Keep a stated view when the planner selected the corresponding service."""
    if tool not in ("gmail", "gcalendar"):
        return None
    domain = "mail" if tool == "gmail" else "calendar"
    clauses = re.split(r"[,;!?。？！]", utterance)
    current = next(
        (clause for clause in reversed(clauses) if _CONCEPTS[domain].search(clause)),
        utterance,
    )
    features = _features(current)
    required = f"@{domain}"
    if required not in features or "@no_action" in features:
        return None
    if re.match(r"(?:그럼|그러면|그중|그\s*중)", utterance):
        return None
    if re.search(r"어제만|지난\s*주|다음\s*(?:주|달)|내달|\d+\s*(?:월|일)", current):
        return None
    return _view_hints(features).get(tool)


@lru_cache(maxsize=1)
def _index() -> _Index | None:
    resource = files(__package__).joinpath("data", "desktop_intent_examples.json")
    try:
        with resource.open(encoding="utf-8") as corpus:
            examples = [_Example(**item) for item in json.load(corpus)]
    except (OSError, TypeError, ValueError):
        logger.warning("Desktop intent examples could not be loaded.", exc_info=True)
        return None

    features = [_features(example.text) for example in examples]
    postings: dict[str, list[int]] = defaultdict(list)
    for index, terms in enumerate(features):
        for term in terms:
            postings[term].append(index)
    population = len(examples) + 1
    weights = {}
    for term, matches in postings.items():
        specificity = 1 + log(population / (len(matches) + 1))
        weights[term] = 12 * specificity if term.startswith("@") else specificity
    norms = [sqrt(fsum(weights[term] for term in terms)) for terms in features]
    return _Index(examples, postings, weights, norms, 3.0)


def loaded_example_count() -> int:
    index = _index()
    return len(index.examples) if index is not None else 0


def example_guidance(
    utterance: str, tools: Collection[str], context: Collection[str] = ()
) -> str:
    if len(utterance) > MAX_QUERY_LENGTH:
        return ""
    query = _features(utterance)
    if not query:
        return ""
    amount_hint = (
        _spoken_won(utterance)
        if "calculator" in tools and "@arithmetic" in query
        else ""
    )
    index = _index()
    if index is None:
        return amount_hint

    overlap: dict[int, float] = defaultdict(float)
    query_norm = sqrt(
        fsum(index.weights.get(term, index.unseen_weight) for term in query)
    )
    for term in sorted(query):
        for position in index.postings.get(term, ()):
            overlap[position] += index.weights[term]

    ranked = []
    preferred_views = _view_hints(query)
    # Examples for a withheld target should demonstrate how to clarify it.
    withheld_target = "@missing" in query
    explanation_only = "@no_action" in query and bool(
        query & {"@writing", "@explanation"}
    )
    for position, weight in overlap.items():
        example = index.examples[position]
        if example.tool not in tools:
            continue
        if example.context and example.context not in context:
            continue
        similarity = weight / (query_norm * index.norms[position])
        if withheld_target and example.tool not in ("ask_user", "regular_chat"):
            continue
        if example.tool == "ask_user" and similarity < (
            0.25 if withheld_target else 0.55
        ):
            continue
        if (
            view := preferred_views.get(example.tool)
        ) and example.hint != f"view={view}":
            continue
        if explanation_only and example.tool not in ("regular_chat", "ask_user"):
            continue
        if "@pdf" in query and example.tool == "file_read":
            continue
        if ("window=ago" in example.hint and "@ago" not in query) or (
            "window=within" in example.hint and "@within" not in query
        ):
            continue
        if similarity >= MIN_SIMILARITY:
            ranked.append((similarity, position))

    if not ranked:
        return amount_hint
    ranked.sort(key=lambda item: (-item[0], item[1]))
    minimum = ranked[0][0] * 0.9
    guidance = amount_hint + _HEADER
    seen: set[tuple[str, str]] = set()
    for similarity, position in ranked:
        if len(seen) == MAX_EXAMPLES or similarity < minimum:
            break
        example = index.examples[position]
        action = (example.tool, example.hint)
        line = example.format()
        if action in seen or len(guidance) + len(line) > MAX_GUIDANCE_LENGTH:
            continue
        guidance += line
        seen.add(action)
    return guidance if seen else amount_hint
