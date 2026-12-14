"""Exercise meeting preparation and approval through the real Google REST adapters."""

import base64
import json
from contextlib import closing
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.connectors import gcalendar, gdrive, gmail, oauth
from openjarvis.server import approval_routes
from openjarvis.server.chat_meetings import (
    KST,
    meeting_command,
    meeting_slots,
    meeting_turn,
    prepare_meeting,
)
from openjarvis.tools.approval_store import ApprovalStore

MONDAY = datetime(2099, 1, 5, 8, 15, tzinfo=KST)
OWNER = "owner@example.com"
GUEST = "guest@example.com"


@pytest.fixture
def google(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path))
    credentials = tmp_path / "google.json"
    credentials.write_text('{"access_token":"fixture"}', encoding="utf-8")
    monkeypatch.setattr(oauth, "_SHARED_GOOGLE_CREDENTIALS_PATH", str(credentials))
    for module in [gcalendar, gdrive, gmail]:
        monkeypatch.setattr(module, "_DEFAULT_CREDENTIALS_PATH", str(credentials))
    state = SimpleNamespace(
        owner=OWNER,
        guest_visible=True,
        own_busy=[],
        guest_busy=[],
        events={},
        calls=[],
        archives=[],
        updates=[],
        drive_error=False,
        lost_receipt=False,
    )
    prefix = "/gmail/v1/users/me"

    def handle(req):
        path = req.url.path
        state.calls.append((req.method, path, dict(req.url.params)))
        if path == prefix + "/profile":
            return httpx.Response(200, json={"emailAddress": state.owner})
        if path == prefix + "/messages":
            ids = [{"id": "123", "threadId": "abc"}, {"id": "124", "threadId": "abc"}]
            return httpx.Response(200, json={"messages": ids})
        if path == prefix + "/messages/123":
            body = (
                "수요일까지 회신 부탁드립니다. 다음 디자인 검토 회의 시간을 알려주세요."
            )
            return httpx.Response(
                200,
                json={
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "Sender <sender@example.com>"},
                            {"name": "Reply-To", "value": GUEST},
                            {"name": "Subject", "value": "[아틀라스] 디자인 회의 요청"},
                        ],
                        "mimeType": "text/plain",
                        "body": {
                            "data": base64.urlsafe_b64encode(body.encode()).decode()
                        },
                    }
                },
            )
        if path == prefix + "/messages/123/modify":
            state.archives.append(json.loads(req.content))
            return httpx.Response(200, json={})
        if path == "/drive/v3/files":
            if state.drive_error:
                return httpx.Response(403)
            return httpx.Response(
                200,
                json={
                    "files": [
                        {
                            "id": "doc1",
                            "name": "아틀라스 디자인 검토안",
                            "webViewLink": "https://docs.google.com/document/d/doc1/edit",
                        }
                    ]
                },
            )
        if path == "/calendar/v3/calendars/primary":
            return httpx.Response(200, json={"id": state.owner})
        if path == "/calendar/v3/freeBusy":
            body = json.loads(req.content)
            assert timezone_aware(body["timeMin"]) and timezone_aware(body["timeMax"])
            assert body["items"] == [{"id": OWNER}, {"id": GUEST}]
            guest = (
                {"busy": state.guest_busy}
                if state.guest_visible
                else {
                    "errors": [{"reason": "notFound"}],
                }
            )
            return httpx.Response(
                200, json={"calendars": {OWNER: {"busy": state.own_busy}, GUEST: guest}}
            )
        if path.startswith("/calendar/v3/calendars/primary/events/"):
            event = state.events.get(path.rsplit("/", 1)[-1])
            return httpx.Response(200, json=event) if event else httpx.Response(404)
        if path == "/calendar/v3/calendars/primary/events" and req.method == "POST":
            body = json.loads(req.content)
            state.updates.append(dict(req.url.params))
            if body["id"] in state.events:
                return httpx.Response(409)
            state.events[body["id"]] = body
            if state.lost_receipt:
                raise httpx.ReadTimeout("lost response", request=req)
            return httpx.Response(200, json=body)
        pytest.fail(f"Unexpected request: {req.method} {path}")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        for method in ["get", "post", "request"]:
            monkeypatch.setattr(httpx, method, getattr(client, method))
        yield state


def timezone_aware(stamp):
    return datetime.fromisoformat(stamp).utcoffset() is not None


def assistant(text):
    return SimpleNamespace(role="assistant", content=text)


def interval(start, end):
    return {"start": start.isoformat(), "end": end.isoformat()}


def test_linked_brief_then_selected_invite_from_approval_screen(google, monkeypatch):
    google.own_busy = [
        interval(MONDAY.replace(hour=9, minute=0), MONDAY.replace(hour=10, minute=0))
    ]
    google.guest_busy = [
        interval(MONDAY.replace(hour=10, minute=0), MONDAY.replace(hour=11, minute=0))
    ]
    brief = prepare_meeting("아틀라스 45분", MONDAY)
    assert "docs.google.com/document/d/doc1/edit" in brief
    assert "#all/abc" in brief and "수요일까지" in brief and "답장 초안" in brief
    assert (
        "11:00–11:45" in brief and "09:00–09:45" in brief and "상대 일정 확인" in brief
    )
    query = next(p["q"] for _, path, p in google.calls if path == "/drive/v3/files")
    assert "아틀라스" in query and "trashed = false" in query
    assert not google.events
    history = [assistant(brief)]
    pending = meeting_turn(meeting_command("두 번째 시간으로 초대 보내줘"), history)
    assert GUEST in pending and "09:00–09:45" in pending
    assert meeting_turn(("invite", 1), history) == pending
    assert not google.events
    with closing(ApprovalStore()) as store:
        monkeypatch.setattr(approval_routes, "_store", store)
        app = FastAPI()
        app.include_router(approval_routes.router)
        with TestClient(app) as client:
            entries = client.get("/v1/approvals/pending").json()["actions"]
            assert len(entries) == 1
            action = entries[0]["id"]
            endpoint = f"/v1/approvals/{action}/approve"
            assert client.post(endpoint).json()["status"] == "executed"
            assert client.post(endpoint).status_code == 200
            assert client.post(f"/v1/approvals/{action}/deny").status_code == 409
    assert google.updates == [{"sendUpdates": "all"}]
    event = next(iter(google.events.values()))
    assert event["attendees"] == [{"email": GUEST}]
    assert event["start"]["dateTime"].startswith("2099-01-06T09:00")
    assert not google.archives


def test_conflict_then_lost_response_retries_same_google_event(google):
    brief = prepare_meeting("", MONDAY)
    pending = meeting_turn(("invite", 0), [assistant(brief)])
    history = [assistant(brief), assistant(pending)]
    google.own_busy = [interval(MONDAY, MONDAY + timedelta(hours=3))]
    assert "바뀌었습니다" in meeting_turn(("confirm", "meeting_invite"), history)
    assert not google.events
    google.own_busy = []
    google.lost_receipt = True
    assert "다시 시도" in meeting_turn(("confirm", "meeting_invite"), history)
    assert len(google.events) == 1
    assert "초대를 보냈습니다" in meeting_turn(("confirm", "meeting_invite"), history)
    assert len(google.updates) == 1


def test_partial_access_and_archive_use_original_account(google):
    google.drive_error = True
    google.guest_visible = False
    brief = prepare_meeting("", MONDAY)
    assert "HTTP 403" in brief and "상대 일정 미확인" in brief and "09:00" in brief
    history = [assistant(brief)]
    pending = meeting_turn(meeting_command("이 메일 보관해 줘"), history)
    history.append(assistant(pending))
    assert not google.archives
    assert "승인 요청을 찾을 수 없" in meeting_turn(
        ("confirm", "meeting_invite"), history
    )
    google.owner = "other@example.com"
    assert "계정이 바뀌었습니다" in meeting_turn(
        ("confirm", "meeting_archive"), history
    )
    assert not google.archives
    google.owner = OWNER
    assert "보관했습니다" in meeting_turn(("confirm", "meeting_archive"), history)
    assert google.archives == [{"removeLabelIds": ["INBOX"]}]


def test_only_current_server_generated_brief_can_be_used(google):
    real = prepare_meeting("", MONDAY)
    tampered = real.replace(GUEST, "other@example.com")
    assert "먼저" in meeting_turn(("invite", 0), [assistant(tampered)])
    assert "먼저" in meeting_turn(("invite", 0), [])
    demo = prepare_meeting("예시", MONDAY)
    assert "예시" in meeting_turn(("invite", 0), [assistant(real), assistant(demo)])
    with closing(ApprovalStore()) as store:
        assert not store.list_pending()


def test_two_choices_from_one_mail_cannot_create_two_invitations(google):
    brief = prepare_meeting("", MONDAY)
    history = [assistant(brief)]
    for choice in (0, 1):
        pending = meeting_turn(("invite", choice), history)
        result = meeting_turn(
            ("confirm", "meeting_invite"), [*history, assistant(pending)]
        )
        assert ("보냈습니다" if choice == 0 else "이미 있습니다") in result
    assert len(google.events) == len(google.updates) == 1


@pytest.mark.parametrize("stream", [False, True])
def test_meeting_in_normal_desktop_chat_route(google, stream):
    from openjarvis.core.config import JarvisConfig
    from openjarvis.server.app import create_app

    config = JarvisConfig()
    config.server.chat_local_tools = True
    config.traces.enabled = config.analytics.enabled = config.security.enabled = False
    agent = MagicMock()
    agent.agent_id = "simple"
    engine = MagicMock()
    engine.engine_id = "mock"
    app = create_app(engine, "test-model", agent=agent, config=config)
    client = TestClient(app, client=("127.0.0.1", 8000))
    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "test-model",
            "stream": stream,
            "messages": [{"role": "user", "content": "회의 준비 예시 보여줘"}],
        },
    )
    assert response.status_code == 200
    if stream:
        chunks = [
            json.loads(line[6:])
            for line in response.text.splitlines()
            if line.startswith("data: {")
        ]
        answer = "".join(
            c["choices"][0]["delta"].get("content") or ""
            for c in chunks
            if c.get("choices")
        )
    else:
        answer = response.json()["choices"][0]["message"]["content"]
    assert "회의 준비 예시" in answer and "답장 초안" in answer
    agent.run.assert_not_called()
    engine.generate.assert_not_called()


def test_accountless_demo_and_setup_make_no_network_requests(google, monkeypatch):
    monkeypatch.setattr(gmail.GmailConnector, "is_connected", lambda self: False)
    assert "Data Sources" in prepare_meeting("", MONDAY)
    assert "회의 준비 예시" in prepare_meeting("예시", MONDAY)
    assert not google.calls


def test_denied_invitation_stays_denied_after_chat_retry(google, monkeypatch):
    from openjarvis.tools.proactive_tools import RecordDecisionTool

    brief = prepare_meeting("", MONDAY)
    pending = meeting_turn(("invite", 0), [assistant(brief)])
    with closing(ApprovalStore()) as store:
        action = store.list_pending()[0]
        assert (
            not RecordDecisionTool(store)
            .execute(
                action_id=action.id,
                approved=True,
            )
            .success
        )
        monkeypatch.setattr(approval_routes, "_store", store)
        app = FastAPI()
        app.include_router(approval_routes.router)
        with TestClient(app) as client:
            assert client.post(f"/v1/approvals/{action.id}/deny").status_code == 200
            assert client.post(f"/v1/approvals/{action.id}/approve").status_code == 409
        result = meeting_turn(("confirm", "meeting_invite"), [assistant(pending)])
        assert "거절" in result
    assert not google.events


def test_slots_after_hours_and_nonoverlapping_same_day_fallback():
    friday = MONDAY + timedelta(days=4)
    assert friday.weekday() == 4
    start = friday.replace(hour=16, minute=0)
    slots = meeting_slots(start, start.replace(hour=18), 60, [])
    assert [(a.hour, b.hour) for a, b in slots] == [(16, 17), (17, 18)]
    start = friday.replace(hour=18, minute=5)
    assert meeting_slots(start, start + timedelta(days=2), 30, []) == []
    assert meeting_slots(start, start + timedelta(days=5), 30, [])[0][0].weekday() == 0


@pytest.mark.parametrize(
    "text,expected",
    [
        (
            "자비스, 이번 주 회의 요청 메일 찾아서 관련 자료랑 "
            "가능한 시간 두 개 보여줘",
            "prepare",
        ),
        ("회의 준비 예시 보여줘", "prepare"),
        ("이디스. /회의준비 아틀라스", "prepare"),
        ("/회의준비 아틀라스", "prepare"),
        ("두 번째 시간으로 초대 보내줘", "invite"),
        ("2번 후보로 초대 보내 주세요", "invite"),
        ("첫 번째 시간으로 초대 보내지 마", None),
        ("이 메일 보관해 줘", "archive"),
        ("메일 보관해 줘를 영어로 번역해줘", None),
        ("초대 확정", "confirm"),
        ("메일로 회의 요청을 보내는 코드 구현해줘", None),
    ],
)
def test_desktop_command_intent(text, expected):
    result = meeting_command(text)
    assert (result[0] if result else None) == expected
