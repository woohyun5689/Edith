"""Read a small Naver inbox and calendar preview for the desktop window."""

from __future__ import annotations

import email
import imaplib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from email.utils import parseaddr

from openjarvis.connectors.gmail_imap import _decode_header, _parse_date
from openjarvis.connectors.imap import IMAPConnector

_IMAP_HOST = "imap.naver.com"
_CALDAV_ROOT = "https://caldav.calendar.naver.com"
_LIMIT = 8


def read_mail(account: str, password: str) -> list[dict]:
    connector = IMAPConnector()
    inbox = connector._open_authenticated_imap(
        f"{account}@naver.com", password, _IMAP_HOST, 993, "tls"
    )
    try:
        status, payload = inbox.uid("SEARCH", None, "ALL")
        if status != "OK":
            raise imaplib.IMAP4.error("Inbox search failed")
        uids = (payload[0] or b"").split() if payload else []
        items = []
        for uid in reversed(uids[-_LIMIT:]):
            status, data = inbox.uid(
                "FETCH", uid, "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])"
            )
            if status != "OK":
                raise imaplib.IMAP4.error("Inbox preview failed")
            record = next((part for part in data if isinstance(part, tuple)), None)
            if record is None:  # The message was removed after SEARCH.
                continue
            headers = email.message_from_bytes(record[1])
            sender = _decode_header(headers.get("From"))
            name, address = parseaddr(sender)
            flags = imaplib.ParseFlags(
                b" ".join(
                    part[0] if isinstance(part, tuple) else part
                    for part in data
                    if part
                )
            )
            items.append(
                {
                    "id": uid.decode("ascii"),
                    "title": _decode_header(headers.get("Subject"))[:300]
                    or "제목 없음",
                    "detail": (name or address or sender)[:200],
                    "when": _parse_date(headers).astimezone().isoformat()
                    if headers.get("Date")
                    else "",
                    "url": "",
                    "unread": b"\\Seen" not in flags,
                }
            )
        return items
    finally:
        connector._close_imap(inbox)


def read_calendar(account: str, password: str) -> list[dict]:
    from caldav import DAVClient, Principal

    now = datetime.now().astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=7)
    with DAVClient(
        url=_CALDAV_ROOT,
        username=account,
        password=password,
        timeout=7,
        enable_rfc6764=False,
        rate_limit_handle=False,
    ) as client:
        principal = Principal(
            client=client, url=f"{_CALDAV_ROOT}/principals/users/{account}/"
        )
        items = {}
        for calendar in principal.get_calendars():
            for resource in calendar.search(
                start=start, end=end, event=True, expand=True
            ):
                event = resource.icalendar_component
                if str(event.get("STATUS", "")).upper() == "CANCELLED":
                    continue
                begins = event.get("DTSTART")
                if begins is None or not isinstance(begins.dt, date):
                    continue
                moment = begins.dt
                all_day = not isinstance(moment, datetime)
                order = (
                    datetime.combine(moment, time.min, start.tzinfo)
                    if all_day
                    else moment.astimezone(start.tzinfo)
                )
                title = str(event.get("SUMMARY") or "제목 없음")[:300]
                key = (str(event.get("UID") or resource.url), moment.isoformat())
                items[key] = (
                    order,
                    {
                        "id": f"{key[0]}/{key[1]}",
                        "title": title,
                        "detail": str(calendar.name or "")[:200],
                        "when": moment.isoformat() if all_day else order.isoformat(),
                        "url": "",
                    },
                )
        return [
            item
            for _, item in sorted(items.values(), key=lambda pair: pair[0])[:_LIMIT]
        ]


def preview(account: str, password: str) -> dict:
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {
            "mail": pool.submit(read_mail, account, password),
            "calendar": pool.submit(read_calendar, account, password),
        }
        result = {}
        for service, future in pending.items():
            try:
                result[service] = {"ok": True, "items": future.result()}
            except Exception:
                message = (
                    "네이버 메일의 IMAP 설정과 앱 비밀번호를 확인해 주세요."
                    if service == "mail"
                    else "네이버 캘린더 연결과 앱 비밀번호를 확인해 주세요."
                )
                result[service] = {"ok": False, "items": [], "error": message}
    return result


def main() -> int:
    # Credentials come from the desktop credential store through stdin.
    payload = json.load(sys.stdin)
    account = payload.get("account", "")
    password = payload.get("password", "")
    if not re.fullmatch(r"[a-z0-9_.-]{1,64}", account) or not 1 <= len(password) <= 128:
        return 2
    print(json.dumps(preview(account, password), ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
