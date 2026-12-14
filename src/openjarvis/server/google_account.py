"""Google Workspace sign-in for one local OpenJarvis desktop profile."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request, Response

from openjarvis.connectors import oauth
from openjarvis.server.google_preview import (
    PreviewService,
    PreviewView,
    load_preview,
    valid_view,
)

SERVICES = {
    "gmail": "https://www.googleapis.com/auth/gmail.modify",
    "gdrive": "https://www.googleapis.com/auth/drive.readonly",
    "gcalendar": "https://www.googleapis.com/auth/calendar",
}
SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    *SERVICES.values(),
)
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
LIFETIME = 15 * 60
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
logger = logging.getLogger(__name__)


class LoginError(Exception):
    """A message safe to present to the person signing in."""


@dataclass(frozen=True)
class Registration:
    client_id: str
    client_secret: str = field(repr=False)
    mode: str = "external"
    expected_email: str = ""


def registration() -> Registration:
    personal = oauth._CONNECTORS_DIR / "google-desktop-personal-client.json"
    if personal.exists():
        data = oauth.load_tokens(str(personal)) or {}
        mode = "personal"
        owner = str(data.get("owner_email", "")).strip().casefold()
        if not owner:
            raise LoginError(
                "개인용 Google 클라이언트의 소유 계정을 확인할 수 없습니다."
            )
    else:
        filename = os.environ.get("OPENJARVIS_GOOGLE_DESKTOP_CLIENT_FILE", "")
        data = {}
        if filename:
            data = (oauth.load_tokens(str(Path(filename))) or {}).get("installed", {})
        mode, owner = "external", ""
    if not isinstance(data, dict):
        data = {}
    cid, secret = data.get("client_id"), data.get("client_secret")
    if (
        not isinstance(cid, str)
        or not cid.endswith(".apps.googleusercontent.com")
        or not isinstance(secret, str)
        or not secret
    ):
        raise LoginError(
            "이 설치본에 배포자의 Google 데스크톱 앱 등록 정보가 필요합니다."
        )
    return Registration(cid, secret, mode, owner)


def profile_path() -> Path:
    return oauth._CONNECTORS_DIR / "google-desktop-account.json"


def account_status() -> dict[str, Any]:
    account = oauth.load_tokens(str(profile_path())) or {}
    try:
        mode = registration().mode
    except LoginError:
        mode = "unconfigured"
    connected = []
    for name in SERVICES:
        path = oauth.resolve_google_credentials(
            str(oauth._CONNECTORS_DIR / f"{name}.json")
        )
        data = oauth.load_tokens(path) or {}
        if data.get("access_token") or data.get("token"):
            connected.append(name)
    return {
        "mode": mode,
        "email": account.get("email", "") if connected else "",
        "services": connected,
    }


def google_identity(client: httpx.Client, token: str) -> tuple[str, str]:
    response = client.get(USERINFO_URL, headers={"Authorization": "Bearer " + token})
    response.raise_for_status()
    info = response.json()
    email, sub = info.get("email"), info.get("sub")
    if (
        info.get("email_verified") is not True
        or not isinstance(email, str)
        or not email
        or not isinstance(sub, str)
        or not sub
    ):
        raise LoginError("Google에서 확인한 계정 이메일을 받지 못했습니다.")
    return sub, email.casefold()


def check_previous_owner(client: httpx.Client, sub: str) -> None:
    account = oauth.load_tokens(str(profile_path())) or {}
    message = (
        "이 이디스 프로필은 다른 Google 계정에 연결돼 있습니다. "
        "본인의 운영체제 계정에서 이디스를 열어 주세요."
    )
    if account.get("sub") and account["sub"] != sub:
        raise LoginError(message)
    # Older versions stored grants without a Google subject. Verify those grants
    # before reusing an existing profile, including the historical shared file.
    checked = set()
    for name in (*SERVICES, "google", "gcontacts", "google_tasks"):
        path = str(oauth._CONNECTORS_DIR / f"{name}.json")
        prior = oauth.load_tokens(path) or {}
        access = prior.get("access_token") or prior.get("token")
        if not access:
            continue
        if prior.get("google_sub"):
            if prior["google_sub"] != sub:
                raise LoginError(message)
            continue
        if access in checked:
            continue
        checked.add(access)
        try:
            try:
                previous = google_identity(client, access)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code != 401 or not (
                    access := oauth.refresh_google_token(path)
                ):
                    raise
                previous = google_identity(client, access)
        except httpx.HTTPError as exc:
            raise LoginError(
                "기존 Google 연결의 소유자를 확인할 수 없습니다. "
                "기존 계정으로 연결을 복구한 후 다시 시도해 주세요."
            ) from exc
        if previous[0] != sub:
            raise LoginError(message)


def store_grant(
    reg: Registration, tokens: dict, sub: str, email: str, services: list[str]
) -> None:
    if reg.expected_email and reg.expected_email != email:
        raise LoginError("개인용 앱을 만든 Google 계정으로 다시 로그인해 주세요.")
    # Write a connector-specific file even for a declined service, so a legacy
    # shared credential cannot silently reactivate it via the fallback path.
    base = {
        "client_id": reg.client_id,
        "client_secret": reg.client_secret,
        "google_sub": sub,
    }
    payload = {
        **base,
        **{
            key: tokens[key]
            for key in (
                "access_token",
                "refresh_token",
                "scope",
                "expires_in",
                "token_type",
            )
            if key in tokens
        },
    }
    updates = {
        oauth._CONNECTORS_DIR / f"{name}.json": payload if name in services else base
        for name in SERVICES
    }
    updates[profile_path()] = {"sub": sub, "email": email, "mode": reg.mode}
    saved = {path: oauth.load_tokens(str(path)) for path in updates}
    written = []
    try:
        for path, value in updates.items():
            oauth.save_tokens(str(path), value)
            written.append(path)
    except OSError:
        for path in reversed(written):
            if saved[path] is None:
                path.unlink(missing_ok=True)
            else:
                oauth.save_tokens(str(path), saved[path])
        raise


def finish_google_login(
    reg: Registration, code: str, verifier: str, redirect: str, commit: Callable
) -> None:
    with httpx.Client(trust_env=False, timeout=18, follow_redirects=False) as client:
        response = client.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": reg.client_id,
                "client_secret": reg.client_secret,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect,
            },
        )
        if not response.is_success:
            raise LoginError(
                "Google이 인증 코드를 승인하지 않았습니다. 로그인을 다시 시작해 주세요."
            )
        tokens = response.json()
        if not tokens.get("access_token") or not tokens.get("refresh_token"):
            raise LoginError(
                "Google에서 자동 갱신 권한을 받지 못했습니다. 다시 승인해 주세요."
            )
        granted = set(str(tokens.get("scope", "")).split())
        services = [name for name, scope in SERVICES.items() if scope in granted]
        if not services:
            raise LoginError("Google에서 연결하려는 서비스를 하나 이상 선택해 주세요.")
        sub, email = google_identity(client, tokens["access_token"])
        if reg.expected_email and reg.expected_email != email:
            raise LoginError("본인 전용 앱을 만든 Google 계정을 선택해 주세요.")
        commit(client, reg, tokens, sub, email, services)


class LoginSession:
    """One PKCE exchange with a loopback listener and a separately polled result."""

    def __init__(self, reg: Registration, commit: Callable):
        self.id = secrets.token_urlsafe(26)
        self.ticket = secrets.token_urlsafe(26)
        self.state = secrets.token_urlsafe(32)
        self.verifier = secrets.token_urlsafe(64)
        self.deadline = time.monotonic() + LIFETIME
        self.status = "waiting"
        self.message = ""
        self.lock = threading.Lock()
        self.reg = reg
        self.commit = commit
        session = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass  # OAuth return URLs contain a single-use authorization code.

            def do_GET(self):
                status, target, message = session.handle(
                    self.headers.get("Host", ""), self.path
                )
                raw = (
                    "<!doctype html><html lang='ko'><meta charset='utf-8'>"
                    "<title>OpenJarvis</title>"
                    "<main><h1>OpenJarvis</h1><p>" + message + "</p></main></html>"
                ).encode()
                self.send_response(status)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; frame-ancestors 'none'",
                )
                if target:
                    self.send_header("Location", target)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.timeout = 0.5
        self.host = f"127.0.0.1:{self.server.server_port}"
        self.redirect = f"http://{self.host}/"
        self.start_url = self.redirect + "start/" + self.ticket

    def start(self):
        threading.Thread(
            target=self.listen, daemon=True, name="google-desktop-oauth"
        ).start()

    def listen(self):
        try:
            while time.monotonic() < self.deadline:
                self.server.handle_request()
        finally:
            self.server.server_close()
            with self.lock:
                if self.status == "waiting":
                    self.status, self.message = (
                        "error",
                        "Google 로그인 시간이 만료되었습니다. 다시 시작해 주세요.",
                    )

    def handle(self, host: str, path: str) -> tuple[int, str, str]:
        from html import escape

        if host != self.host:
            return 403, "", ""
        parts = urlsplit(path)
        with self.lock:
            if parts.path == "/result":
                message = (
                    "Google 연결이 완료되었습니다. 이디스로 돌아가세요."
                    if self.status == "connected"
                    else self.message
                )
                return 200, "", escape(message)
            if time.monotonic() >= self.deadline or self.status != "waiting":
                return 410, "", "이 로그인 요청은 종료되었습니다."
            if hmac.compare_digest(parts.path, "/start/" + self.ticket):
                challenge = (
                    base64.urlsafe_b64encode(
                        hashlib.sha256(self.verifier.encode()).digest()
                    )
                    .decode()
                    .rstrip("=")
                )
                params = dict(
                    client_id=self.reg.client_id,
                    response_type="code",
                    redirect_uri=self.redirect,
                    scope=" ".join(SCOPES),
                    state=self.state,
                    code_challenge=challenge,
                    code_challenge_method="S256",
                    access_type="offline",
                    prompt="select_account consent",
                )
                if self.reg.expected_email:
                    params["login_hint"] = self.reg.expected_email
                return (
                    302,
                    "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params),
                    "",
                )
            if parts.path != "/":
                return 404, "", ""
            query = parse_qs(parts.query)
            state = query.get("state", [""])[0]
            if not state.isascii() or not hmac.compare_digest(state, self.state):
                return 400, "", "로그인 요청을 확인할 수 없습니다."
            self.status = "processing"
        try:
            if query.get("error") or not query.get("code"):
                raise LoginError("Google 계정 연결이 승인되지 않았습니다.")
            finish_google_login(
                self.reg, query["code"][0], self.verifier, self.redirect, self.commit
            )
            status, message = "connected", ""
        except LoginError as exc:
            status, message = "error", str(exc)
        except Exception as exc:
            logger.warning("Google desktop sign-in failed (%s)", type(exc).__name__)
            status, message = (
                "error",
                "Google 연결을 저장하거나 확인하지 못했습니다. 다시 시도해 주세요.",
            )
        with self.lock:
            self.status, self.message = status, message
            self.deadline = time.monotonic() + 15
        return 303, "/result", ""


def desktop_only(request: Request) -> None:
    origin = request.headers.get("origin", "")
    if (
        not request.client
        or request.client.host not in LOOPBACK
        or request.url.hostname not in LOOPBACK
    ):
        raise HTTPException(403, "이 기능은 본인의 로컬 이디스에서 사용할 수 있습니다.")
    if (
        origin
        and origin
        not in (
            "tauri://localhost",
            "http://tauri.localhost",
            "https://tauri.localhost",
        )
        and urlsplit(origin).hostname not in LOOPBACK
    ):
        raise HTTPException(403, "허용되지 않은 출처입니다.")


def google_account_router(
    lifecycle_lock, before_save: Callable, after_save: Callable, revision: Callable
) -> APIRouter:
    router = APIRouter(prefix="/google-account")
    sessions: dict[str, LoginSession] = {}

    @router.get("/status")
    def status(request: Request):
        desktop_only(request)
        return account_status()

    @router.get("/preview/{service}")
    @router.get("/preview/{service}/{view}")
    def preview(
        service: PreviewService,
        request: Request,
        response: Response,
        view: PreviewView = "recent",
    ):
        desktop_only(request)
        if not valid_view(service, view):
            raise HTTPException(422, "이 서비스에서 사용할 수 없는 조회 조건입니다.")
        response.headers["Cache-Control"] = "no-store"
        return load_preview(
            service, profile_path(), lifecycle_lock, revision, view=view
        )

    @router.post("/login")
    def start(request: Request):
        desktop_only(request)
        with lifecycle_lock:
            for key, attempt in list(sessions.items()):
                if (
                    attempt.status in ("waiting", "processing")
                    and attempt.deadline > time.monotonic()
                ):
                    raise HTTPException(409, "Google 로그인이 이미 열려 있습니다.")
                if attempt.deadline + 300 < time.monotonic():
                    sessions.pop(key)
            original_revision = revision()

            def commit(client, reg, tokens, sub, email, services):
                with lifecycle_lock:
                    if original_revision != revision():
                        raise LoginError(
                            "로그인 도중 연결이 변경되었습니다. 다시 시작해 주세요."
                        )
                    before_save()
                    check_previous_owner(client, sub)
                    store_grant(reg, tokens, sub, email, services)
                    after_save()

            try:
                attempt = LoginSession(registration(), commit)
            except LoginError as exc:
                raise HTTPException(409, str(exc)) from exc
            sessions[attempt.id] = attempt
            attempt.start()
            return {"id": attempt.id, "url": attempt.start_url, "expires_in": LIFETIME}

    @router.get("/login/{session_id}")
    def progress(session_id: str, request: Request):
        desktop_only(request)
        attempt = sessions.get(session_id)
        if not attempt:
            raise HTTPException(404, "Google 로그인 요청을 찾을 수 없습니다.")
        with attempt.lock:
            return {"status": attempt.status, "message": attempt.message}

    @router.delete("/login/{session_id}")
    def cancel(session_id: str, request: Request):
        desktop_only(request)
        attempt = sessions.get(session_id)
        if attempt:
            with attempt.lock:
                if attempt.status == "waiting":
                    attempt.status, attempt.message = (
                        "error",
                        "Google 로그인을 취소했습니다.",
                    )
                    attempt.deadline = time.monotonic()
        return {"status": "ok"}

    return router
