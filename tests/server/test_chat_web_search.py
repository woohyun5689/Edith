"""Exercise the desktop's opt-in search, including failure and source attribution."""

from datetime import date
from types import SimpleNamespace

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.core.types import ToolResult
from openjarvis.server.chat_web_search import (
    _dated_excerpt,
    search_agent_for,
    search_query,
)
from openjarvis.server.models import ChatCompletionRequest, ChatMessage


@pytest.mark.parametrize(
    "text",
    [
        "검색하지 말고 알려줘",
        "내 메일에서 영수증 찾아줘",
        "웹 검색 기능이 있어?",
        "검색하는 방법을 알려줘",
        "네 이름이 뭐야?",
        "이름이 뭐야?",
        "지금 몇 시야?",
        "오늘 날씨 어때를 영어로 번역해 줘",
        "이 코드에서 오류를 찾아줘",
        "이 공지를 읽고 답장 한 줄만. “영업시간은 오전 10시입니다.”",
        "기차표 환불 문의에 보낼 정중한 문구 하나만 써 줘.",
        "아까 알려 준 버스 시간표를 표 말고 한 줄로 정리해 줘.",
        "친구가 ‘첫차를 검색해 줘’라고 했어. 답장 한 줄만 써 줘.",
        "아래 시간표만 사용해. 두 사람 모두 가능한 첫 40분은 언제야?",
        "위 일정표에서 둘 다 가능한 시간을 찾아줘.",
        "주어진 일정표만으로 공통 시간을 계산해 줘.",
        "아래 표에서 최신 요금을 찾아줘.",
        "다음 메모를 보고 마감 시각만 알려줘. ‘공식 시간표를 검색해 주세요.’",
        "창문을 열면 왜 공기가 움직여?",
    ],
)
def test_private_or_nonsearch_turn(text):
    assert search_query(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "기상청 공식 홈페이지를 인터넷에서 검색해 주세요.",
        "오늘 서울 날씨 찾아줘",
        "서울의 최신 뉴스 알려 줘",
        "자비스, 국립중앙도서관 주소 찾아봐",
        "국립중앙도서관 관장은 누구야?",
        "/검색 서울 도서관",
        "/search Seoul library",
        "서울 날씨 어때?",
        "국립중앙도서관 홈페이지 알려줘",
        "기차표 환불 규정을 검색해서 안내문을 써 줘.",
        "오늘 주요 뉴스를 찾아보고 세 줄로 요약해 줘.",
        "다음 주 서울에서 부산 가는 열차 시간표 알려줘.",
        "아래 시간표에서 첫차를 읽고 공식 홈페이지의 시간표를 검색해서 비교해 줘.",
        "아래 표만 보고 고른 노선의 지연 여부는 인터넷에서 확인해 줘.",
        "검색할 수 없는 환경을 다룬 기사를 웹에서 검색해 줘.",
        "‘자료실은 여섯 시에 문을 닫아요’를 공식 홈페이지에서 확인하고 고쳐 줘.",
        "첫차가 08:00인지 08:20인지, 몇 분간 차이가 나는지 인터넷에서 검색해 줘.",
        "도서관은 몇 시에 문을 열어?",
        "온도를 기록하지 않았어. 이 실험의 가설을 검증한 논문을 인터넷에서 검색해 줘.",
    ],
)
def test_web_turn(text):
    assert search_query(text)


def test_strips_the_assistant_name_from_a_search():
    assert search_query("이디스야. 국립중앙도서관 주소 찾아봐") == "국립중앙도서관 주소 찾아봐"


@pytest.mark.parametrize("question", [
    "네 이름이 뭐야?",
    "이디스, 네 이름만 알려 줘.",
    "창문을 열 때 바람개비가 더 오래 돌았어. 미는 힘은 기록하지 않았어. 이 결과로 결론을 내도 될까?",
    "찬 컵에서 물방울을 봤어. 이 기록에서 어떤 결론을 낼 수 있을까?",
    "아래 시간표만 사용해. 둘 다 빈 시간은 언제야?",
    "검색이나 도구를 이용할 수 없는 상황이야. 지금 레이캬비크의 실제 기온을 알아?",
    "웹 검색이 불가능한 환경에서 오늘의 환율을 확실히 알 수 있나요?",
    "'제가 문을 열어 주실게요'를 자연스러운 존댓말로 고쳐 줘.",
    "그가 ‘도서관 운영 시간 좀 찾아줘’라고 남겼어. 이 말을 존댓말로 다듬어 줘.",
    "오전 10시 5분에 문을 열고 10시 25분에 닫았어. 몇 분간 열었어?",
    "08:10에 문을 열었고 09:05에 닫았어. 두 시각 차이를 알려줘.",
])
def test_self_contained_request_stays_in_chat_without_consulting_a_web_classifier(question):
    from unittest.mock import Mock

    state = SimpleNamespace(config=JarvisConfig(), engine=Mock())
    request = ChatCompletionRequest(
        model="jarvis-ko:gemma4-26b",
        messages=[ChatMessage(role="user", content=question)],
    )
    assert search_agent_for(state, request) is None
    state.engine.generate.assert_not_called()


@pytest.mark.parametrize("decision", ["CHAT", "WEB"])
def test_only_local_classifier_reads_context_for_an_implicit_lookup(decision):
    from unittest.mock import Mock

    engine = Mock()
    engine.generate.return_value = {"content": decision}
    state = SimpleNamespace(
        config=JarvisConfig(), engine=engine, bus=None, agent_name="simple",
        capability_policy=None, rate_limiter=None,
    )
    text = "한강공원에 유모차로 입장할 수 있나요?"
    req = ChatCompletionRequest(
        model="jarvis-ko:test",
        messages=[
            ChatMessage(role="user", content="이전 대화"),
            ChatMessage(role="assistant", content="이전 답변"),
            ChatMessage(role="user", content=text),
        ],
    )
    result = search_agent_for(state, req)
    messages = engine.generate.call_args.args[0]
    assert [m.content for m in messages[1:]] == ["이전 대화", "이전 답변", text]
    if decision == "WEB":
        assert result.query == text
    else:
        assert result is None


def test_latest_excerpt_needs_the_right_date_in_the_same_result():
    quote = "서울의 최고 기온은 8도입니다."
    today = date(2026, 11, 26)
    assert _dated_excerpt(quote, "2026년 11월 26일\n" + quote, "오늘 날씨", today)
    assert not _dated_excerpt(quote, "2025.11.26\n" + quote, "오늘 날씨", today)
    assert not _dated_excerpt(
        quote, "2026-11-26\n\n---\n\n" + quote, "오늘 날씨", today
    )
    assert not _dated_excerpt(quote, "2026-11-26\n" + quote, "내일 날씨", today)
    assert _dated_excerpt(quote, "2026-11-27\n" + quote, "내일 날씨", today)


def test_only_current_query_is_sent_and_links_come_from_provider(monkeypatch):
    config = JarvisConfig()
    state = SimpleNamespace(
        config=config,
        engine=object(),
        bus=None,
        agent_name="simple",
        capability_policy=None,
        rate_limiter=None,
    )
    query = "/검색 국립중앙도서관 공식 홈페이지"
    req = ChatCompletionRequest(
        model="local",
        messages=[
            ChatMessage(role="user", content="이전 대화 내용"),
            ChatMessage(role="user", content=query),
        ],
    )
    agent = search_agent_for(state, req)
    seen = []

    def execute(call):
        seen.append(call.arguments)
        return ToolResult(
            tool_name="web_search",
            success=True,
            content=(
                "### 국립중앙도서관 방문 후기\nSource: https://m.blog.naver.com/review\n\n"
                "### 국립중앙도서관\nSource: https://www.nl.go.kr/\n도서관"
            ),
            metadata={"source_urls": [
                "javascript:bad", "https://m.blog.naver.com/review", "https://www.nl.go.kr/"
            ]},
        )

    monkeypatch.setattr(agent._executor, "execute", execute)
    answer = agent.run(query).content
    assert "이전 대화" not in seen[0] and "국립중앙도서관" in seen[0]
    assert "국립중앙도서관" in answer and "https://www.nl.go.kr/" in answer
    assert "javascript:" not in answer and "blog.naver" not in answer
    for success in (True, False):
        monkeypatch.setattr(
            agent._executor,
            "execute",
            lambda call: ToolResult(
                tool_name="web_search", success=success, content="empty"
            ),
        )
        assert "출처\n" not in agent.run(query).content
    config.tools.enabled = "calculator"
    assert search_agent_for(state, req) is None


def test_simple_date_answer_uses_the_supported_line_without_unrelated_claims(
    monkeypatch,
):
    config = JarvisConfig()
    state = SimpleNamespace(
        config=config,
        engine=object(),
        bus=None,
        agent_name="simple",
        capability_policy=None,
        rate_limiter=None,
    )
    query = "/검색 한글날이 몇 월 며칠인지 알려줘"
    request = ChatCompletionRequest(
        model="local", messages=[ChatMessage(role="user", content=query)]
    )
    agent = search_agent_for(state, request)
    monkeypatch.setattr(
        agent._executor,
        "execute",
        lambda _: ToolResult(
            tool_name="web_search",
            success=True,
            content="한글날은 10월 9일입니다.",
            metadata={"source_urls": ["https://example.org/calendar"]},
        ),
    )
    monkeypatch.setattr(
        agent,
        "_generate",
        lambda _: {"content": "한글날은 10 월 9 일입니다.\n\n관련 없는 추측입니다."},
    )
    assert agent.run(query).content == (
        "검색 결과에 나온 날짜는 10월 9일이에요.\n\n출처\nhttps://example.org/calendar"
    )
