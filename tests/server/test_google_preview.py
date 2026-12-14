from __future__ import annotations

import threading
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.connectors import oauth
from openjarvis.server import google_account, google_preview


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    directory = tmp_path / "connectors"
    monkeypatch.setattr(oauth, "_CONNECTORS_DIR", directory)
    monkeypatch.setattr(
        oauth, "_SHARED_GOOGLE_CREDENTIALS_PATH", str(directory / "google.json")
    )
    account = {"sub": "the-user", "email": "reader@example.org"}
    oauth.save_tokens(str(google_account.profile_path()), account)
    for service in google_account.SERVICES:
        oauth.save_tokens(
            str(directory / f"{service}.json"),
            {"access_token": "old", "google_sub": account["sub"]},
        )
    generation = [1]
    app = FastAPI()
    app.include_router(
        google_account.google_account_router(
            threading.RLock(),
            lambda: None,
            lambda: None,
            lambda: generation[0],
        )
    )
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 9000)
    ) as client:
        yield client, directory, generation


def google_transport(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(
        google_preview.httpx,
        "Client",
        lambda **kwargs: client(
            transport=httpx.MockTransport(handler),
            **kwargs,
        ),
    )


def test_inbox_reads_metadata_only_and_preserves_unread(desktop, monkeypatch):
    def google(request):
        assert (
            request.method == "GET" and request.headers["Authorization"] == "Bearer old"
        )
        query = request.url.params
        if request.url.path.endswith("/messages"):
            assert query["labelIds"] == "INBOX" and query["maxResults"] == "3"
            return httpx.Response(200, json={"messages": [{"id": "a"}, {"id": "gone"}]})
        if request.url.path.endswith("/gone"):
            return httpx.Response(404)
        assert query["format"] == "metadata" and query.get_list("metadataHeaders") == [
            "From",
            "Subject",
        ]
        return httpx.Response(
            200,
            json={
                "id": "a",
                "threadId": "thread1",
                "internalDate": "1700000000000",
                "labelIds": ["UNREAD"],
                "payload": {
                    "headers": [
                        {"name": "FROM", "value": "=?utf-8?q?Kim?= <kim@example.org>"},
                        {"name": "Subject", "value": "=?utf-8?b?7ZqM7J2Y?="},
                    ]
                },
            },
        )

    google_transport(monkeypatch, google)
    client, _, _ = desktop
    result = client.get("/google-account/preview/gmail")
    assert result.headers["Cache-Control"] == "no-store"
    assert result.json()["state"] == "ready"
    (item,) = result.json()["items"]
    assert (item["title"], item["detail"], item["unread"]) == ("회의", "Kim", True)
    assert urlsplit(item["url"]).fragment == "inbox/thread1"
    assert parse_qs(urlsplit(item["url"]).query)["authuser"] == ["reader@example.org"]


def test_upcoming_primary_calendar_and_drive_metadata(desktop, monkeypatch):
    def google(request):
        q = request.url.params
        if request.url.path.endswith("/calendars/primary/events"):
            assert datetime.fromisoformat(q["timeMax"]) - datetime.fromisoformat(
                q["timeMin"]
            ) == timedelta(days=7)
            assert (
                q["singleEvents"] == "true"
                and q["orderBy"] == "startTime"
                and q["maxResults"] == "3"
            )
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "e1",
                            "start": {"date": "2026-11-30"},
                            "htmlLink": "https://www.google.com/calendar/event?eid=abc",
                        },
                        {
                            "id": "e2",
                            "start": {"dateTime": "2026-12-01T00:00:00+09:00"},
                        },
                    ]
                },
            )
        assert (
            q["orderBy"] == "modifiedTime desc"
            and q["pageSize"] == "3"
            and "trashed = false" in q["q"]
        )
        return httpx.Response(
            200,
            json={
                "files": [
                    {
                        "id": "f1",
                        "name": "Notes",
                        "modifiedTime": "2026-11-22T13:00:00Z",
                        "resourceKey": "key",
                    },
                ]
            },
        )

    google_transport(monkeypatch, google)
    client, _, _ = desktop
    e1, e2 = client.get("/google-account/preview/gcalendar").json()["items"]
    assert (
        e1["when"] == "2026-11-30"
        and urlsplit(e1["url"]).hostname == "calendar.google.com"
    )
    assert e2["when"].endswith("+09:00") and not e2["url"]
    (file,) = client.get("/google-account/preview/gdrive").json()["items"]
    assert file["title"] == "Notes" and parse_qs(urlsplit(file["url"]).query)[
        "resourcekey"
    ] == ["key"]


def test_date_and_unread_filters_are_applied_to_the_google_query(desktop, monkeypatch):
    client, _, _ = desktop
    seen = []

    def google(request):
        seen.append(request.url.params)
        return httpx.Response(200, json={})

    google_transport(monkeypatch, google)
    assert (
        client.get("/google-account/preview/gmail/today-unread").json()["state"]
        == "ready"
    )
    assert seen[-1]["labelIds"] == "INBOX"
    assert (
        "is:unread" in seen[-1]["q"]
        and "after:" in seen[-1]["q"]
        and "before:" in seen[-1]["q"]
    )
    assert (
        client.get("/google-account/preview/gcalendar/tomorrow").json()["state"]
        == "ready"
    )
    a, b = (datetime.fromisoformat(seen[-1][key]) for key in ("timeMin", "timeMax"))
    assert (
        a.date() == datetime.now().date() + timedelta(days=1) and a.hour == b.hour == 0
    )
    assert b.date() == a.date() + timedelta(days=1)
    assert client.get("/google-account/preview/gdrive/unread").status_code == 422
    assert len(seen) == 2


def test_disconnected_grant_never_uses_old_shared_token(desktop, monkeypatch):
    client, directory, _ = desktop
    oauth.delete_tokens(str(directory / "gmail.json"))
    oauth.save_tokens(str(directory / "google.json"), {"access_token": "old-shared"})
    oauth.save_tokens(
        str(directory / "gdrive.json"),
        {"access_token": "wrong", "google_sub": "someone-else"},
    )
    google_transport(
        monkeypatch, lambda r: pytest.fail("Unbound grant must not contact Google")
    )
    assert client.get("/google-account/preview/gmail").json() == {
        "state": "disconnected",
        "items": [],
    }
    assert client.get("/google-account/preview/gdrive").json() == {
        "state": "reconnect",
        "items": [],
    }
    assert (
        client.get(
            "/google-account/preview/gdrive",
            headers={"Origin": "https://other.example"},
        ).status_code
        == 403
    )
    assert client.get("/google-account/preview/other").status_code == 422


def test_expiry_retries_and_discards_results_when_account_changes(desktop, monkeypatch):
    client, _, generation = desktop

    def google(request):
        if request.headers["Authorization"] == "Bearer old":
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer refreshed"
        return httpx.Response(200, json={"files": []})

    google_transport(monkeypatch, google)
    monkeypatch.setattr(
        google_preview.google_auth, "refresh_access_token", lambda path: "refreshed"
    )
    assert client.get("/google-account/preview/gdrive").json() == {
        "state": "ready",
        "items": [],
    }

    def changes_during_read(*args):
        generation[0] += 1
        return [{"title": "private old account item"}]

    monkeypatch.setattr(google_preview, "_read", changes_during_read)
    assert client.get("/google-account/preview/gdrive").json() == {
        "state": "unavailable",
        "items": [],
    }


def test_one_service_error_does_not_block_the_others(desktop, monkeypatch):
    def google(request):
        if request.url.host == "gmail.googleapis.com":
            return httpx.Response(
                403, json={"error": {"errors": [{"reason": "insufficientPermissions"}]}}
            )
        if request.url.path.startswith("/drive/"):
            return httpx.Response(429)
        return httpx.Response(200, json={"items": []})

    google_transport(monkeypatch, google)
    client, _, _ = desktop
    assert client.get("/google-account/preview/gmail").json()["state"] == "reconnect"
    assert client.get("/google-account/preview/gdrive").json()["state"] == "unavailable"
    assert client.get("/google-account/preview/gcalendar").json()["state"] == "ready"


def test_native_preview_requires_same_account_and_never_modifies_credentials(
    desktop, monkeypatch
):
    _, directory, _ = desktop
    path = directory / "gdrive.json"
    original = path.read_bytes()
    requests = []

    def google(request):
        requests.append(request.headers["Authorization"])
        if requests[-1] == "Bearer old":
            return httpx.Response(401)
        return httpx.Response(200, json={"files": []})

    google_transport(monkeypatch, google)
    monkeypatch.setattr(
        google_preview.google_auth,
        "exchange_refresh_token",
        lambda grant: {"access_token": "temporary"},
    )
    assert (
        google_preview.desktop_preview("gdrive", "other@example.org")["state"]
        == "disconnected"
    )
    assert not requests
    assert (
        google_preview.desktop_preview("gdrive", "reader@example.org")["state"]
        == "ready"
    )
    assert (
        requests == ["Bearer old", "Bearer temporary"] and path.read_bytes() == original
    )

    def disconnected_while_fetching(*args):
        oauth.delete_tokens(str(path))
        return [{"title": "discard this former account result"}]

    monkeypatch.setattr(google_preview, "_read", disconnected_while_fetching)
    assert google_preview.desktop_preview("gdrive", "reader@example.org") == {
        "state": "unavailable",
        "items": [],
    }
