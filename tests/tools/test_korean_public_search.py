from datetime import date, datetime
from types import SimpleNamespace

from lxml import etree

from openjarvis.server.chat_web_search import (
    _needs_public_information,
    _news_parameters,
    search_query,
)
from openjarvis.tools import public_web
from openjarvis.tools.korean_rail import rail_query, timetable_rows
from openjarvis.tools.public_web import KST


def test_spoken_train_request_filters_direction_day_and_upcoming_departures():
    now = datetime(2026, 11, 26, 15, 30, tzinfo=KST)
    question = "서울에서 부산 가는 오늘 날짜 기차표 알아봐줄래?"
    trip = rail_query(search_query(question), now)
    assert (trip.origin, trip.destination, trip.day) == ("서울", "부산", now.date())
    table = (
        "<table>"
        + "".join(
            f"<tr><td class='departure'>{day} {dep}</td>"
            f"<td class='arrival'>{day} {arr}</td>"
            f"<td class='train'>{train}</td></tr>"
            for day, dep, arr, train in [
                ("2026-11-27", "16:00", "18:00", "KTX 9"),
                ("2026-11-26", "12:30", "15:00", "KTX 1"),
                ("2026-11-26", "16:00", "18:30", "KTX 7"),
                ("2026-11-26", "15:40", "20:32", "ITX 5"),
            ]
        )
        + "</table>"
    )
    assert [train for _, _, train in timetable_rows(table, trip)] == ["ITX 5", "KTX 7"]
    history = [SimpleNamespace(role="user", content=question)]
    tomorrow = rail_query(search_query("그럼 내일은?", history), now)
    assert (tomorrow.origin, tomorrow.destination, tomorrow.day) == (
        "서울",
        "부산",
        date(2026, 11, 27),
    )
    assert rail_query("다음 주 서울에서 부산 가는 기차표", now) is None
    assert rail_query("서울에서 부산 가는 기차표 취소 규정", now) is None


def test_news_uses_source_publication_time_in_korea(monkeypatch):
    params = _news_parameters("오늘 한국 반도체 뉴스 알려줘", date(2026, 11, 26))
    assert params["news_topic"] == "한국 반도체"
    article = "<item><title>{0} - 언론사</title><link>https://example.com/{1}</link><source>언론사</source><pubDate>{2}</pubDate></item>"
    xml = (
        "<channel>"
        + article.format("전날 기사", 1, "Wed, 25 Nov 2026 14:59:00 GMT")
        + article.format("오늘 기사", 2, "Wed, 25 Nov 2026 15:10:00 GMT")
        + "</channel>"
    )
    monkeypatch.setattr(
        public_web,
        "_rss_items",
        lambda *_: etree.fromstring(xml.encode()).findall("item"),
    )
    result = public_web.news_headlines(
        params["news_topic"], date(2026, 11, 26), date(2026, 11, 26), 3
    )
    assert (
        "오늘 기사" in result.content
        and "00:10" in result.content
        and "전날 기사" not in result.content
    )
    assert result.metadata["source_urls"] == ["https://example.com/2"]


def test_public_lookup_and_local_only_classifier():
    for question in (
        "국립중앙박물관은 몇 시에 문을 닫아?",
        "파이썬 최신 안정 버전이 뭐야?",
        "https://docs.python.org/ko/3/tutorial/ 소개 내용을 요약해 줘",
    ):
        assert search_query(question)
    decisions = []

    def generate(messages, **kwargs):
        decisions.append(messages[-1].content)
        return {"content": "WEB"}

    state = SimpleNamespace(engine=SimpleNamespace(generate=generate))
    assert _needs_public_information(
        state, "jarvis-ko:9b-v1", "이번 주말 경복궁에 한복 입고 가도 돼?"
    )
    for text in ("내 메일에서 기사 찾아줘", "검색하지 말고 이 문장 고쳐줘"):
        assert search_query(text) is None
        assert not _needs_public_information(state, "jarvis-ko:9b-v1", text)
    assert not _needs_public_information(
        state, "remote-model", "이번 주말 경복궁에 들어갈 수 있어?"
    )
    assert len(decisions) == 1


def test_korean_keyless_fallback_and_url_at_start(monkeypatch):
    from openjarvis.tools import web_search

    tool = web_search.WebSearchTool(engine="duckduckgo", region="kr-kr")
    monkeypatch.setattr(tool, "_duckduckgo_search", lambda *_: ("", []))
    monkeypatch.setattr(
        web_search, "bing_rss", lambda *_: ("검색 본문", ["https://example.com/result"])
    )
    result = tool.execute(query="떡의 유래")
    assert result.content == "검색 본문" and result.metadata["engine"] == "bing_rss"
    seen = []

    def fetch(url, **kwargs):
        seen.append((url, kwargs))
        return "페이지 본문"

    monkeypatch.setattr(tool, "_fetch_url", fetch)
    result = tool.execute(
        query="https://example.org/page 이 글 요약해줘", focus="글 요약"
    )
    assert seen == [("https://example.org/page", {"focus": "글 요약"})]
    assert result.metadata["url"] == "https://example.org/page"


def test_latest_release_reads_official_page_and_returns_its_version(monkeypatch):
    import json

    from openjarvis.core.types import ToolResult
    from openjarvis.server.chat_web_search import ChatWebSearchAgent
    from openjarvis.tools.web_search import WebSearchTool

    q = "파이썬 최신 안정 버전이 뭐야?"
    agent = ChatWebSearchAgent(
        object(), "jarvis-ko:9b-v1", query=q, tools=[WebSearchTool()]
    )
    calls = []

    def execute(call):
        url = json.loads(call.arguments)["query"]
        calls.append(url)
        return ToolResult(
            tool_name="web_search",
            success=True,
            content="Python Release Python 3.16.7 | Python.org",
            metadata={"url": url, "mode": "fetch"},
        )

    monkeypatch.setattr(agent._executor, "execute", execute)
    answer = agent.run(q).content
    assert calls == ["https://www.python.org/downloads/latest/"]
    assert "3.16.7" in answer and calls[0] in answer


def test_weekly_hours_and_dated_excerpt_do_not_invent_values():
    from openjarvis.server.chat_web_search import _fresh_line, _weekly_hours

    page = (
        "관람 안내\n월/화/목/금/일 09:30 ~ 17:30\n수/토 09:30 ~ 21:00\n별도 행사 10:00"
    )
    page += "\n어린이박물관\n월~일요일 9:30~17:20 회차별 예약제 운영"
    hours = _weekly_hours("박물관은 몇 시에 문을 닫아?", page)
    assert hours == "월/화/목/금/일 09:30 ~ 17:30\n수/토 09:30 ~ 21:00"
    q, day = "오늘 환율", date(2026, 11, 26)
    assert _fresh_line("2026-11-26\n미국 달러 기준 환율은 1,400원입니다.", q, day)
    assert not _fresh_line("2025-11-26\n미국 달러 기준 환율은 1,400원입니다.", q, day)


def test_weekday_followups_reuse_only_public_subject_and_read_venue_guide():
    from openjarvis.server.chat_web_search import (
        _museum_guide,
        _search_terms,
        _weekly_hours,
    )

    question = "국립중앙박물관 토요일 관람시간을 알려줘."
    history = [SimpleNamespace(role="user", content=question)]
    schedule = (
        "월, 화, 목, 금, 일요일: 9:30 – 17:30 (입장 마감: 17:00)\n"
        "수, 토요일: 9:30 – 21:00 (입장 마감: 20:30)"
    )
    assert _museum_guide(_search_terms(question))
    assert _weekly_hours(question, schedule) == schedule.splitlines()[1]
    cases = (("그럼 일요일은?", "토요일", 0), ("수요일은?", "일요일", 1))
    for followup, old_day, index in cases:
        resolved = search_query(followup, history)
        assert _museum_guide(_search_terms(resolved))
        assert old_day not in resolved
        assert _weekly_hours(resolved, schedule) == schedule.splitlines()[index]
        history.append(SimpleNamespace(role="user", content=followup))
        history.append(SimpleNamespace(role="assistant", content="개인 메모"))
    history.append(SimpleNamespace(role="user", content="내 문서에서 영업시간 찾아줘"))
    assert search_query("금요일은?", history) is None
    assert not _museum_guide("국립중앙박물관 어린이박물관 토요일 관람시간")
    assert not _museum_guide("국립중앙박물관 특별전 관람시간")
    assert not _weekly_hours("금요일 영업시간", "주말 10:00~12:00")
    tomorrow = _weekly_hours("내일 운영시간", schedule, date(2026, 11, 28))
    assert tomorrow == schedule.splitlines()[0]


def test_counted_news_uses_dated_feeds_even_when_empty(monkeypatch):
    from openjarvis.tools.web_search import WebSearchTool

    today = date(2026, 11, 26)
    q = "오늘 한국 주요 뉴스 세 개 알려줘."
    params = _news_parameters(q, today)
    assert params["news_topic"] == "" and params["max_results"] == 3
    assert params["from_date"] == params["to_date"] == str(today)
    for count in ("두 건", "2개만"):
        options = _news_parameters(f"오늘 반도체 뉴스 {count} 알려줘", today)
        assert options["news_topic"] == "반도체" and options["max_results"] == 2
    period = _news_parameters("최근 3개월 반도체 뉴스", today)
    assert period["news_topic"] == "3개월 반도체"
    seen = []

    def empty_feed(url, params):
        seen.append(url)
        return []

    monkeypatch.setattr(public_web, "_rss_items", empty_feed)
    result = WebSearchTool().execute(query=q, **params)
    assert "https://news.google.com/rss" in seen
    assert result.metadata["engine"] == "news_rss"
    assert not result.metadata["source_urls"]
    assert str(today) in result.content and "확인하지 못했습니다" in result.content
