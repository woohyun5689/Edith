from __future__ import annotations

import base64
import hashlib
import json
import threading
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openjarvis.connectors import oauth
from openjarvis.server import google_account as google


@pytest.fixture
def profile(tmp_path, monkeypatch):
    directory = tmp_path / "profile" / "connectors"
    directory.mkdir(parents=True)
    monkeypatch.setattr(oauth, "_CONNECTORS_DIR", directory)
    monkeypatch.setattr(
        oauth, "_SHARED_GOOGLE_CREDENTIALS_PATH", str(directory / "google.json")
    )
    appfile = tmp_path / "installed-app.json"
    appfile.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "external.apps.googleusercontent.com",
                    "client_secret": "test-app",
                }
            }
        )
    )
    monkeypatch.setenv("OPENJARVIS_GOOGLE_DESKTOP_CLIENT_FILE", str(appfile))
    return directory


def provider(monkeypatch, subject, allowed, old_subject=None):
    def google_response(request):
        if str(request.url) == google.TOKEN_URL:
            form = parse_qs(request.content.decode())
            assert form["code_verifier"] and form["grant_type"] == [
                "authorization_code"
            ]
            return httpx.Response(
                200,
                json={
                    "access_token": "new-access",
                    "refresh_token": "new-refresh",
                    "scope": " ".join(allowed),
                },
            )
        assert str(request.url) == google.USERINFO_URL
        identity = (
            old_subject
            if request.headers["Authorization"] == "Bearer old-access"
            else subject
        )
        return httpx.Response(
            200,
            json={
                "sub": identity,
                "email": identity + "@example.org",
                "email_verified": True,
            },
        )

    original = httpx.Client
    monkeypatch.setattr(
        google.httpx,
        "Client",
        lambda **kwargs: original(
            transport=httpx.MockTransport(google_response), **kwargs
        ),
    )


def save(client, reg, tokens, sub, email, services):
    google.check_previous_owner(client, sub)
    google.store_grant(reg, tokens, sub, email, services)


def test_external_grant_state_pkce_and_individual_consent(profile, monkeypatch):
    provider(
        monkeypatch, "first", [google.SERVICES["gmail"], google.SERVICES["gcalendar"]]
    )
    session = google.LoginSession(google.registration(), save)
    try:
        status, url, _ = session.handle(session.host, urlsplit(session.start_url).path)
        params = parse_qs(urlsplit(url).query)
        assert status == 302 and urlsplit(url).hostname == "accounts.google.com"
        assert set(params["scope"][0].split()) == set(google.SCOPES)
        assert params["code_challenge_method"] == ["S256"]
        assert params["code_challenge"] == [
            base64.urlsafe_b64encode(hashlib.sha256(session.verifier.encode()).digest())
            .decode()
            .rstrip("=")
        ]
        assert "client_secret" not in params and "login_hint" not in params
        assert session.handle(session.host, "/?code=sample&state=bad")[0] == 400
        callback = "/?code=sample&state=" + session.state
        assert session.handle(session.host, callback)[:2] == (303, "/result")
        assert session.status == "connected"
        assert session.handle(session.host, callback)[0] == 410
        assert google.account_status() == {
            "mode": "external",
            "email": "first@example.org",
            "services": ["gmail", "gcalendar"],
        }
        assert not oauth.load_tokens(str(profile / "gdrive.json")).get("access_token")
        assert not (profile / "gcontacts.json").exists()
        assert not (profile / "google_tasks.json").exists()
    finally:
        session.server.server_close()


def test_migrate_same_owner_without_changing_other_profile(
    profile, tmp_path, monkeypatch
):
    oauth.save_tokens(str(profile / "gmail.json"), {"access_token": "old-access"})
    oauth.save_tokens(
        str(profile / "google-desktop-personal-client.json"),
        {
            "client_id": "personal.apps.googleusercontent.com",
            "client_secret": "test-private",
            "owner_email": "owner@example.org",
        },
    )
    provider(monkeypatch, "owner", google.SCOPES, old_subject="owner")
    reg = google.registration()
    assert reg.mode == "personal"
    google.finish_google_login(reg, "sample", "v" * 48, "http://127.0.0.1:12345/", save)
    assert google.account_status()["services"] == list(google.SERVICES)
    assert (
        oauth.load_tokens(str(profile / "gmail.json"))["client_id"]
        == "personal.apps.googleusercontent.com"
    )
    other = tmp_path / "second-user" / "connectors"
    monkeypatch.setattr(oauth, "_CONNECTORS_DIR", other)
    monkeypatch.setattr(
        oauth, "_SHARED_GOOGLE_CREDENTIALS_PATH", str(other / "google.json")
    )
    assert google.account_status() == {"mode": "external", "email": "", "services": []}


def test_old_account_cannot_be_replaced_by_another(profile, monkeypatch):
    previous = {
        "access_token": "old-access",
        "client_id": "old.apps.googleusercontent.com",
    }
    oauth.save_tokens(str(profile / "gmail.json"), previous)
    provider(monkeypatch, "different", google.SCOPES, old_subject="owner")
    with pytest.raises(google.LoginError, match="다른 Google 계정"):
        google.finish_google_login(
            google.registration(), "code", "v" * 48, "http://127.0.0.1:54321/", save
        )
    assert oauth.load_tokens(str(profile / "gmail.json")) == previous
    assert not google.profile_path().exists()


def test_new_grant_status_and_cancellation_are_session_specific(profile):
    oauth.save_tokens(
        str(profile / "gmail.json"), {"access_token": "already-connected"}
    )
    app = FastAPI()
    app.include_router(
        google.google_account_router(
            threading.RLock(), lambda: None, lambda: None, lambda: 0
        )
    )
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 54321)
    ) as local:
        assert (
            local.post(
                "/google-account/login", headers={"Origin": "https://unrelated.example"}
            ).status_code
            == 403
        )
        attempt = local.post("/google-account/login").json()
        path = "/google-account/login/" + attempt["id"]
        assert local.get(path).json()["status"] == "waiting"
        assert local.post("/google-account/login").status_code == 409
        local.delete(path).raise_for_status()
        assert local.get(path).json()["status"] == "error"
        assert local.get("/google-account/status").json()["services"] == ["gmail"]


def test_write_failure_preserves_previous_grant(profile, monkeypatch):
    reg = google.registration()
    prior = {"access_token": "existing"}
    oauth.save_tokens(str(profile / "gmail.json"), prior)
    original = oauth.save_tokens

    def fail_calendar(path, data):
        if path.endswith("gcalendar.json"):
            raise OSError("disk full")
        original(path, data)

    monkeypatch.setattr(oauth, "save_tokens", fail_calendar)
    with pytest.raises(OSError):
        google.store_grant(
            reg,
            {"access_token": "new", "refresh_token": "refresh"},
            "owner",
            "owner@example.org",
            list(google.SERVICES),
        )
    assert oauth.load_tokens(str(profile / "gmail.json")) == prior
    assert not (profile / "gdrive.json").exists()
    assert not google.profile_path().exists()
