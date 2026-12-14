"""Small, read-only Google lists for the desktop main window."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import httpx

from openjarvis.connectors import google_auth, oauth

PreviewService = Literal["gmail", "gcalendar", "gdrive"]
PreviewView = Literal["recent", "today", "tomorrow", "week", "unread", "today-unread"]
LIMIT = 3


def valid_view(service: PreviewService, view: PreviewView) -> bool:
    return (
        view == "recent"
        or (service == "gmail" and view in ("today", "unread", "today-unread"))
        or (service == "gcalendar" and view in ("today", "tomorrow", "week"))
    )


def _local_period(view: PreviewView) -> tuple[datetime, datetime]:
    day = date.today()
    if view == "tomorrow":
        day += timedelta(days=1)
    elif view == "week":
        day -= timedelta(days=day.weekday())
    end = day + timedelta(days=7 if view == "week" else 1)
    return (
        datetime.combine(day, time.min).astimezone(),
        datetime.combine(end, time.min).astimezone(),
    )


def _gmail(client: httpx.Client, email: str, view: PreviewView) -> list[dict]:
    from openjarvis.connectors.gmail_imap import _decode_header

    base = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
    search = []
    if view in ("unread", "today-unread"):
        search.append("is:unread")
    if view in ("today", "today-unread"):
        start, end = _local_period(view)
        search.extend(
            (f"after:{int(start.timestamp())}", f"before:{int(end.timestamp())}")
        )
    listing = client.get(
        base,
        params={
            "labelIds": "INBOX",
            "maxResults": LIMIT,
            "fields": "messages(id)",
            **({"q": " ".join(search)} if search else {}),
        },
    )
    listing.raise_for_status()
    items = []
    for message in listing.json().get("messages", [])[:LIMIT]:
        response = client.get(
            f"{base}/{quote(message['id'], safe='')}",
            params={
                "format": "metadata",
                "metadataHeaders": ["From", "Subject"],
                "fields": "id,threadId,internalDate,labelIds,payload/headers",
            },
        )
        if response.status_code == 404:  # The message left the mailbox between reads.
            continue
        response.raise_for_status()
        msg = response.json()
        headers = {
            h["name"].lower(): _decode_header(h["value"])
            for h in msg.get("payload", {}).get("headers", [])
        }
        sender = headers.get("from", "")
        name, address = parseaddr(sender)
        thread = quote(msg.get("threadId") or msg["id"], safe="")
        account = "?" + urlencode({"authuser": email}) if email else ""
        try:
            stamp = datetime.fromtimestamp(
                int(msg.get("internalDate", "")) / 1000, tz=timezone.utc
            ).isoformat()
        except (ValueError, TypeError, OSError, OverflowError):
            stamp = ""
        items.append(
            {
                "id": msg["id"],
                "title": headers.get("subject") or "(제목 없음)",
                "detail": name or address or sender,
                "when": stamp,
                "unread": "UNREAD" in msg.get("labelIds", []),
                "url": f"https://mail.google.com/mail/{account}#inbox/{thread}",
            }
        )
    return items


def _calendar(client: httpx.Client, email: str, view: PreviewView) -> list[dict]:
    now = datetime.now(timezone.utc)
    start, end = (
        (now, now + timedelta(days=7)) if view == "recent" else _local_period(view)
    )
    response = client.get(
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        params={
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "singleEvents": "true",
            "showDeleted": "false",
            "orderBy": "startTime",
            "maxResults": LIMIT,
            "fields": "items(id,summary,location,start,htmlLink)",
        },
    )
    response.raise_for_status()
    items = []
    for event in response.json().get("items", [])[:LIMIT]:
        start = event.get("start", {})
        # Only carry an event identifier into the external link shown by the app.
        eid = parse_qs(urlsplit(event.get("htmlLink", "")).query).get("eid", [""])[0]
        params = {"eid": eid}
        if email:
            params["authuser"] = email
        items.append(
            {
                "id": event["id"],
                "title": event.get("summary") or "(제목 없는 일정)",
                "detail": event.get("location", ""),
                "when": start.get("dateTime") or start.get("date", ""),
                "url": "https://calendar.google.com/calendar/event?" + urlencode(params)
                if eid
                else "",
            }
        )
    return items


def _drive(client: httpx.Client, email: str) -> list[dict]:
    response = client.get(
        "https://www.googleapis.com/drive/v3/files",
        params={
            "q": "trashed = false and mimeType != 'application/vnd.google-apps.folder'",
            "pageSize": LIMIT,
            "orderBy": "modifiedTime desc",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
            "fields": "files(id,name,modifiedTime,resourceKey)",
        },
    )
    response.raise_for_status()
    items = []
    for file in response.json().get("files", [])[:LIMIT]:
        params = {"id": file["id"]}
        if file.get("resourceKey"):
            params["resourcekey"] = file["resourceKey"]
        if email:
            params["authuser"] = email
        items.append(
            {
                "id": file["id"],
                "title": file.get("name") or "(이름 없는 파일)",
                "detail": "",
                "when": file.get("modifiedTime", ""),
                "url": "https://drive.google.com/open?" + urlencode(params),
            }
        )
    return items


def _read(
    service: PreviewService, token: str, email: str, view: PreviewView = "recent"
) -> list[dict]:
    with httpx.Client(
        headers={"Authorization": "Bearer " + token},
        trust_env=False,
        timeout=8,
    ) as client:
        if service == "gdrive":
            return _drive(client, email)
        return (_gmail if service == "gmail" else _calendar)(client, email, view)


def load_preview(
    service: PreviewService,
    profile: Path,
    lock,
    revision: Callable[[], object],
    *,
    desktop_email: str | None = None,
    view: PreviewView = "recent",
) -> dict:
    if not valid_view(service, view):
        raise ValueError("Unsupported Google preview filter")
    with lock:
        generation = revision()
        account = oauth.load_tokens(str(profile)) or {}
        path = oauth.resolve_google_credentials(str(profile.parent / f"{service}.json"))
        grant = oauth.load_tokens(path) or {}
        token = grant.get("access_token") or grant.get("token")
        if not token:
            return {"state": "disconnected", "items": []}
        if account.get("sub") and grant.get("google_sub") != account["sub"]:
            return {"state": "reconnect", "items": []}
        email = account.get("email", "")
        if desktop_email is not None and (
            not account.get("sub")
            or not email
            or email.casefold() != desktop_email.casefold()
        ):
            return {"state": "disconnected", "items": []}

    try:
        try:
            items = _read(service, token, email, view)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401:
                raise
            # A disconnect or a new grant must win over an in-flight refresh.
            with lock:
                if generation != revision():
                    return {"state": "unavailable", "items": []}
                current = google_auth.current_access_token(path)
                if not current:
                    return {"state": "disconnected", "items": []}
                if token == current:
                    if desktop_email is None:
                        current = google_auth.refresh_access_token(path)
                    else:
                        # The active server owns credential writes while it is syncing.
                        current = google_auth.exchange_refresh_token(grant)[
                            "access_token"
                        ]
            items = _read(service, current, email, view)
    except google_auth.GoogleAuthError:
        return {"state": "reconnect", "items": []}
    except httpx.HTTPStatusError as exc:
        denied = exc.response.status_code == 401 or (
            exc.response.status_code == 403
            and (
                "insufficientPermissions" in exc.response.text
                or "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in exc.response.text
            )
        )
        return {"state": "reconnect" if denied else "unavailable", "items": []}
    except httpx.RequestError:
        return {"state": "unavailable", "items": []}
    with lock:
        if generation != revision():
            return {"state": "unavailable", "items": []}
        return {"state": "ready", "items": items}


def desktop_preview(
    service: PreviewService, email: str, view: PreviewView = "recent"
) -> dict:
    """Read for a native window still attached to an older, running local API."""
    profile = oauth._CONNECTORS_DIR / "google-desktop-account.json"
    credential = profile.with_name(f"{service}.json")

    def revision():
        account = oauth.load_tokens(str(profile)) or {}
        grant = oauth.load_tokens(str(credential)) or {}
        return (
            account.get("sub"),
            account.get("email"),
            grant.get("google_sub"),
            grant.get("client_id"),
            grant.get("scope"),
            grant.get("refresh_token") or grant.get("access_token"),
        )

    return load_preview(
        service, profile, nullcontext(), revision, desktop_email=email, view=view
    )


if __name__ == "__main__":
    import argparse
    import json
    import os

    parser = argparse.ArgumentParser()
    parser.add_argument("service", choices=("gmail", "gcalendar", "gdrive"))
    parser.add_argument(
        "view",
        nargs="?",
        default="recent",
        choices=("recent", "today", "tomorrow", "week", "unread", "today-unread"),
    )
    args = parser.parse_args()
    result = desktop_preview(
        args.service, os.environ.get("OPENJARVIS_PREVIEW_ACCOUNT", ""), args.view
    )
    print(json.dumps(result, ensure_ascii=True))
