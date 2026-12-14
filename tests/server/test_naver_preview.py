from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openjarvis.server import naver_preview


def test_inbox_uses_header_peek_and_keeps_unread_status(monkeypatch):
    inbox = Mock()
    inbox.uid.side_effect = [
        ("OK", [b"1 2 3"]),
        (
            "OK",
            [
                (
                    b"3 (FLAGS () BODY[HEADER] {40}",
                    b"From: Lee <lee@example.com>\r\nSubject: New\r\n\r\n",
                ),
                b")",
            ],
        ),
        ("OK", [None]),  # Message removed after search.
        (
            "OK",
            [
                (b"1 (FLAGS (\\Seen) BODY[HEADER] {40}", b"Subject: Previous\r\n\r\n"),
                b")",
            ],
        ),
    ]
    login = Mock(return_value=inbox)
    monkeypatch.setattr(naver_preview.IMAPConnector, "_open_authenticated_imap", login)

    items = naver_preview.read_mail("tester", "app-password")

    login.assert_called_once_with(
        "tester@naver.com", "app-password", "imap.naver.com", 993, "tls"
    )
    assert [(item["id"], item["title"], item["unread"]) for item in items] == [
        ("3", "New", True),
        ("1", "Previous", False),
    ]
    assert items[0]["detail"] == "Lee"
    assert all(
        "BODY.PEEK[HEADER.FIELDS" in call.args[2]
        for call in inbox.uid.call_args_list[1:]
    )
    inbox.logout.assert_called_once()


def test_calendar_previews_distinct_occurrences_and_preserves_all_day_dates(
    monkeypatch,
):
    caldav = pytest.importorskip("caldav")
    Event = pytest.importorskip("icalendar").Event
    today = datetime.now().astimezone().date()

    def occurrence(day, status="CONFIRMED"):
        event = Event()
        event.add("uid", "repeat-id")
        event.add("summary", "할 일")
        event.add("dtstart", day)
        event.add("status", status)
        return SimpleNamespace(icalendar_component=event)

    first = occurrence(today)
    second = occurrence(today + timedelta(days=1))
    canceled = occurrence(today + timedelta(days=2), "CANCELLED")
    calendar = SimpleNamespace(
        name="개인", search=Mock(return_value=[second, canceled, first, first])
    )
    client = object()
    dav = Mock(return_value=nullcontext(client))
    principal = Mock(return_value=SimpleNamespace(get_calendars=lambda: [calendar]))
    monkeypatch.setattr(caldav, "DAVClient", dav)
    monkeypatch.setattr(caldav, "Principal", principal)

    items = naver_preview.read_calendar("tester", "app-password")

    principal.assert_called_once_with(
        client=client, url="https://caldav.calendar.naver.com/principals/users/tester/"
    )
    assert calendar.search.call_args.kwargs["expand"] is True
    assert [item["when"] for item in items] == [
        today.isoformat(),
        (today + timedelta(days=1)).isoformat(),
    ]
    assert len({item["id"] for item in items}) == 2


def test_preview_returns_mail_when_calendar_fails(monkeypatch):
    monkeypatch.setattr(
        naver_preview, "read_mail", Mock(return_value=[{"title": "Letter"}])
    )
    monkeypatch.setattr(
        naver_preview,
        "read_calendar",
        Mock(side_effect=ValueError("private credentials")),
    )

    result = naver_preview.preview("tester", "app-password")

    assert result["mail"] == {"ok": True, "items": [{"title": "Letter"}]}
    assert not result["calendar"]["ok"]
    assert "private credentials" not in result["calendar"]["error"]
