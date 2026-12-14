"""Persist meeting proposals and carry out the user's decision."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from openjarvis.connectors.gcalendar import GCalendarConnector
from openjarvis.connectors.gmail import GmailConnector
from openjarvis.connectors.google_auth import GoogleAuthError
from openjarvis.core.paths import get_config_dir
from openjarvis.tools.approval_store import (
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXECUTED,
    STATUS_PENDING,
    TIER_HIGH,
    ApprovalStore,
    PendingAction,
)

API_ERRORS = (httpx.HTTPError, GoogleAuthError)


def google_error(error: Exception) -> str:
    if isinstance(error, GoogleAuthError):
        return "Data Sources에서 Google 계정을 다시 연결해 주세요."
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status in (401, 403):
            return f"Google API 활성화와 계정 권한을 확인해 주세요 (HTTP {status})."
        if status == 429:
            return "Google 요청 한도에 도달했습니다. 잠시 후 다시 시도해 주세요."
        return f"Google 요청을 완료하지 못했습니다 (HTTP {status})."
    return "Google에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요."


def _brief_key(answer: str) -> str:
    return hashlib.sha256(answer.strip().encode()).hexdigest()


def save_brief(answer: str, data: dict) -> None:
    # Match an actual server-produced answer in this chat; never parse a recipient or a
    # timestamp back out of quoted mail, model output, or a voice transcription.
    path = get_config_dir() / "meeting-briefs.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS briefs "
            "(key TEXT PRIMARY KEY, data TEXT, expiry REAL)"
        )
        db.execute("DELETE FROM briefs WHERE expiry <= ?", (time.time(),))
        db.execute(
            "INSERT OR REPLACE INTO briefs VALUES (?, ?, ?)",
            (
                _brief_key(answer),
                json.dumps({**data, "ref": uuid4().hex}),
                time.time() + 86400,
            ),
        )


def load_brief(answer: str) -> dict | None:
    path = get_config_dir() / "meeting-briefs.db"
    if not path.exists():
        return None
    with closing(sqlite3.connect(path)) as db:
        row = db.execute(
            "SELECT data FROM briefs WHERE key = ? AND expiry > ?",
            (_brief_key(answer), time.time()),
        ).fetchone()
    return json.loads(row[0]) if row else None


def propose(store: ApprovalStore, brief: dict, choice: int | None) -> str:
    kind = "meeting_archive" if choice is None else "meeting_invite"
    payload = {
        "mailbox": brief["mailbox"],
        "message_id": brief["message_id"],
        "subject": brief["subject"],
    }
    if choice is None:
        description = f"Gmail 보관 · {brief['mailbox']} · {brief['subject']}"
        confirm = "메일 보관 확정"
    else:
        if not brief["recipient"] or len(brief["slots"]) <= choice:
            return "해당 후보는 초대할 수 없습니다. ‘/회의준비’로 다시 조회해 주세요."
        start, end = brief["slots"][choice]
        payload.update(
            owner=brief["owner"],
            guest=brief["recipient"],
            start=start,
            end=end,
            shared=brief["shared"],
            thread=brief["thread"],
        )
        stamp = datetime.fromisoformat(start).strftime("%Y-%m-%d %H:%M")
        finish = datetime.fromisoformat(end).strftime("%H:%M")
        description = (
            f"캘린더 초대 · {brief['subject']} · {stamp}–{finish} 한국시간 "
            f"· {brief['recipient']}"
        )
        confirm = "초대 확정"
    action_id = hashlib.sha256(f"{brief['ref']}/{kind}/{choice}".encode()).hexdigest()[
        :12
    ]
    action = store.queue_action(
        kind,
        description,
        payload,
        f"{kind}:{action_id}",
        TIER_HIGH,
        action_id=action_id,
    )
    if action.status == STATUS_EXECUTED:
        return f"이미 완료했습니다. {action.description}"
    if action.status == STATUS_DENIED or datetime.fromisoformat(
        action.expires_at
    ) <= datetime.now(timezone.utc):
        return "거절되었거나 만료된 요청입니다. /회의준비 로 다시 준비해 주세요."
    return (
        f"승인 대기 · {action.description}\n기본 채팅의 알림 종에서 승인하거나 "
        f"‘{confirm}’이라고 말씀해 주세요.\n승인 번호 {action.id}"
    )


def perform(action: PendingAction) -> str:
    payload = action.payload
    if action.action_type == "meeting_archive":
        gmail = GmailConnector()
        if not gmail.is_connected() or gmail.mailbox_address() != payload["mailbox"]:
            raise ValueError(
                "연결한 Gmail 계정이 바뀌었습니다. 회의를 다시 준비해 주세요."
            )
        gmail.archive_message(payload["message_id"])
        return f"메일을 보관했습니다. {payload['subject']}"

    if action.action_type != "meeting_invite":
        raise ValueError("회의 작업을 확인할 수 없습니다.")
    calendar = GCalendarConnector()
    if not calendar.is_connected():
        raise ValueError("Data Sources에서 Google Calendar를 연결해 주세요.")
    guest = payload["guest"]
    if not re.fullmatch(r"[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+", guest):
        raise ValueError("초대받을 이메일 주소를 확인해 주세요.")
    body = {
        "summary": payload["subject"],
        "attendees": [{"email": guest}],
        "start": {"dateTime": payload["start"]},
        "end": {"dateTime": payload["end"]},
    }
    # All slot choices for the same incoming request refer to a single calendar event.
    key = [
        payload["owner"],
        payload["mailbox"],
        payload["thread"],
        payload["message_id"],
    ]
    event_id = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    calendar.send_meeting_invite(event_id, body, payload["owner"], payload["shared"])
    return f"캘린더에 일정을 등록하고 {guest}에게 초대를 보냈습니다."


def approve_meeting(store: ApprovalStore, action: PendingAction) -> str:
    store.transition_status(action.id, STATUS_PENDING, STATUS_APPROVED)
    current = store.get_action(action.id)
    if current and current.status == STATUS_EXECUTED:
        return f"이미 완료했습니다. {current.description}"
    if (
        not current
        or current.status != STATUS_APPROVED
        or datetime.fromisoformat(current.expires_at) <= datetime.now(timezone.utc)
    ):
        raise ValueError("이미 거절되었거나 만료된 요청입니다.")
    try:
        result = perform(current)
    except (httpx.HTTPError, RuntimeError, ValueError) as error:
        store.transition_status(action.id, STATUS_APPROVED, STATUS_PENDING)
        if isinstance(error, API_ERRORS):
            raise ValueError(google_error(error)) from error
        if isinstance(error, RuntimeError):
            raise ValueError(
                "Data Sources에서 Google 로그인을 확인해 주세요."
            ) from error
        raise
    store.transition_status(action.id, STATUS_APPROVED, STATUS_EXECUTED)
    return result
