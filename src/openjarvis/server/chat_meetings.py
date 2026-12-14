"""Prepare a Korean meeting brief from the user's current Google Workspace data."""

from __future__ import annotations

import re
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from urllib.parse import quote, urlsplit

from openjarvis.agents._stubs import AgentResult, BaseAgent
from openjarvis.connectors import gcalendar, gdrive
from openjarvis.connectors import gmail as gmail_source
from openjarvis.server.meeting_actions import (
    API_ERRORS,
    approve_meeting,
    google_error,
    load_brief,
    propose,
    save_brief,
)
from openjarvis.tools.approval_store import ApprovalStore

KST = timezone(timedelta(hours=9), "KST")
BRIEF = "회의 준비 · "
SETUP = "설정 → Google 자료 연결(Data Sources) → Google 계정으로 연결"
_INVITE = re.compile(
    r"(?:그럼\s*)?(첫\s*번째|첫째|1\s*번(?:째)?|두\s*번째|둘째|2\s*번(?:째)?)"
    r"(?:\s*(?:후보|시간|일정))?\s*(?:으?로|에)?\s*(?:회의\s*)?초대(?:장)?(?:를)?\s*"
    r"(?:보내|발송|해)(?:\s*(?:해|줘|주세요|줄래|줘요))*[.!? ]*"
)
_MEETING = re.compile(r"회의|미팅|면담|meeting|sync|일정\s*조율", re.I)
_REQUEST = re.compile(
    r"요청|초대|제안|조율|잡[고아을]|잡아|상의|가능.{0,12}(?:시간|일정|날)|"
    r"(?:시간|일정|참석).{0,15}(?:가능|편하|알려|어떠|어떨|괜찮|부탁)|"
    r"편하신|뵙고|discuss|availab|schedul|invit|can we|could we|let.s meet",
    re.I,
)
_WORDS = re.compile(r"[가-힣a-zA-Z0-9][가-힣a-zA-Z0-9_-]*")
_GENERIC = set(
    "re fw fwd 회의준비 회의 미팅 면담 회의록 요청 요청드립니다 "
    "초대 초대장 제안 일정 조율 시간 자료 관련 메일 문서 정리 준비 "
    "이번 다음 지난 오늘 내일 프로젝트 대한 관한 참석 회신 가능한 "
    "알려줘 찾아줘 보여줘 부탁드립니다 invitation meeting request "
    "schedule sync the for to and".split()
)
_DOC_LINK = re.compile(r"https://(?:docs|drive)\.google\.com/[^\s<>\"'()\[\]]+", re.I)


def _plain(text: str, limit: int) -> str:
    """Keep Google content on one line and out of Markdown links/markup."""
    text = " ".join(str(text).split()).translate(
        str.maketrans("[]<>*_~" + chr(96), "［］〈〉＊＿～｀")
    )
    return text[:limit]


def _terms(text: str) -> list[str]:
    return list(
        dict.fromkeys(
            word
            for word in _WORDS.findall(text)
            if len(word) > 1
            and word.casefold() not in _GENERIC
            and not word.isdecimal()
        )
    )[:4]


def _meeting_request(mail: dict) -> bool:
    subject = mail["subject"]
    body = mail["body"][:1200]
    if re.search(r"회의록|회의\s*결과|meeting minutes", subject, re.I):
        return bool(
            re.search(
                r"(?:다음|차기|후속)\s*(?:회의|미팅).{0,40}(?:조율|가능|제안|잡)", body
            )
        )
    return bool(_REQUEST.search(subject + "\n" + body))


def meeting_command(text: str) -> tuple[str, str | int | None] | None:
    text = re.sub(r"^(?:이디스|자비스)(?:야|아)?[\s,，.!?。！？]+", "", text.strip()).strip()
    if match := _INVITE.fullmatch(text):
        return "invite", 1 if match[1].startswith(("두", "둘", "2")) else 0
    if re.fullmatch(
        r"(?:이\s*)?(?:회의\s*)?메일(?:을)?\s*보관(?:해\s*(?:줘|주세요))?[.! ]*", text
    ):
        return "archive", None
    if match := re.fullmatch(
        r"(초대|메일\s*보관)\s*확정(?:해\s*(?:줘|주세요))?[.! ]*", text
    ):
        return "confirm", "meeting_invite" if match[1] == "초대" else "meeting_archive"
    if text.split(maxsplit=1)[:1] == ["/회의준비"]:
        return "prepare", text.removeprefix("/회의준비").strip()
    if re.search(r"번역|사용법|구현|만드는\s*법|하지\s*마|보내지\s*마", text):
        return None
    if re.fullmatch(
        r"회의\s*준비(?:\s*(?:예시|샘플))?(?:\s*(?:보여|해)\s*(?:줘|주세요))?[.!? ]*",
        text,
    ):
        return "prepare", text
    if (
        _MEETING.search(text)
        and re.search(r"메일|이메일", text)
        and re.search(
            r"찾아|보여|알려|준비|정리|가능한\s*시간|답장\s*초안",
            text,
        )
    ):
        return "prepare", text
    return None


def _topic(text: str) -> list[str]:
    prefix = re.split(r"회의|미팅|면담|메일|일정\s*조율", text, maxsplit=1)[0]
    prefix = re.sub(
        r"(?:이번|다음|지난)\s*주(?:에|의)?|(?:오늘|내일)(?:의)?|(?:\d+|한)\s*(?:분|시간)",
        "",
        prefix,
    )
    return _terms(prefix.strip())


def _duration(text: str) -> int:
    hours = re.search(r"(?<!\w)(\d+|한)\s*시간(?:\s*반)?", text)
    minutes = re.search(r"(\d+)\s*분", text)
    if not hours and not minutes:
        return 30
    total = 60 * (1 if hours[1] == "한" else int(hours[1])) if hours else 0
    total += int(minutes[1]) if minutes else 0
    if hours and hours[0].endswith("반"):
        total += 30
    if not 1 <= total <= 540:
        raise ValueError(
            "회의 길이는 업무 시간 안에서 1분부터 9시간까지 지정해 주세요."
        )
    return total


def meeting_slots(start: datetime, end: datetime, minutes: int, busy: list) -> list:
    """Prefer different working days, then two non-overlapping times on one day."""
    duration = timedelta(minutes=minutes)
    day = start.date()
    options = []
    while day <= end.date():
        cursor = datetime.combine(day, time(9), KST)
        close = min(datetime.combine(day, time(18), KST), end)
        if day.weekday() < 5:
            while cursor + duration <= close:
                finish = cursor + duration
                if cursor >= start and all(finish <= a or cursor >= b for a, b in busy):
                    if options and cursor.date() != options[0][0].date():
                        return [options[0], (cursor, finish)]
                    if not options or (len(options) == 1 and cursor >= options[0][1]):
                        options.append((cursor, finish))
                cursor += timedelta(minutes=30)
        day += timedelta(days=1)
    return options


def _slot_label(start: datetime, end: datetime) -> str:
    weekday = "월화수목금토일"[start.weekday()]
    return f"{start:%Y-%m-%d}({weekday}) {start:%H:%M}–{end:%H:%M}"


def _source_url(mailbox: str, thread: str) -> str:
    account = quote(mailbox, safe="")
    return f"https://mail.google.com/mail/?authuser={account}#all/{quote(thread)}"


def _document_lines(body: str, files: list, demo: bool) -> list[str]:
    if demo:
        return ["아틀라스 시안 검토안 (예시 문서)"]
    links = {}
    for number, match in enumerate(_DOC_LINK.finditer(body), 1):
        url = match[0].rstrip(".,，。")
        links.setdefault(url, f"메일에 첨부된 자료 {number}")
        if len(links) == 3:
            break
    for file in files:
        url = file.get("webViewLink", "")
        if urlsplit(url).hostname not in {
            "docs.google.com",
            "drive.google.com",
            "sheets.google.com",
            "slides.google.com",
        } or not url.startswith("https://"):
            url = "https://drive.google.com/open?id=" + quote(file["id"], safe="")
        links[url] = _plain(file["name"], 90)
    return [f"[{name}]({url})" for url, name in list(links.items())[:5]]


def _related_documents(mail: dict, topic: list[str], demo: bool) -> list[str]:
    files = []
    notice = ""
    if not demo:
        drive = gdrive.GDriveConnector()
        if drive.is_connected():
            try:
                files = drive.related_files(topic or _terms(mail["subject"]))
            except API_ERRORS as error:
                notice = google_error(error)
        else:
            notice = "Data Sources에서 Google Drive를 연결해 주세요."
    lines = _document_lines(mail["body"], files, demo)
    if notice:
        lines.append(notice)
    return lines or ["회의와 관련된 문서를 찾지 못했습니다."]


@dataclass
class Availability:
    slots: list[tuple[datetime, datetime]]
    owner: str = ""
    shared: bool = False
    error: str = ""

    @property
    def description(self) -> str:
        if self.error:
            return self.error
        owner = f"내 기본 캘린더 ({self.owner})" if self.owner else "내 기본 캘린더"
        if self.shared:
            return f"{owner}와 상대 일정 확인"
        return f"{owner} 기준 · 상대 일정 미확인"


def _availability(
    start: datetime,
    end: datetime,
    minutes: int,
    recipient: str,
    demo: bool,
) -> Availability:
    if demo:
        return Availability(meeting_slots(start, end, minutes, []))
    calendar = gcalendar.GCalendarConnector()
    if not calendar.is_connected():
        return Availability(
            [], error="Data Sources에서 Google Calendar를 연결해 주세요."
        )
    try:
        owner = calendar.primary_calendar_id()
        busy, shared = calendar.meeting_availability(start, end, owner, recipient)
        return Availability(meeting_slots(start, end, minutes, busy), owner, shared)
    except API_ERRORS as error:
        return Availability([], error=google_error(error))
    except ValueError as error:
        return Availability([], error=str(error))


def prepare_meeting(text: str, now: datetime | None = None) -> str:
    now = (now or datetime.now(KST)).astimezone(KST)
    minutes = _duration(text)
    topic = _topic(text)
    monday = datetime.combine(now.date() - timedelta(days=now.weekday()), time.min, KST)
    mail_start = monday - timedelta(days=7) if re.search(r"지난\s*주", text) else monday
    mail_end = min(now, mail_start + timedelta(days=7))
    start, end = now, now + timedelta(days=7)
    if re.search(r"다음\s*주", text):
        start = monday + timedelta(days=7)
        end = start + timedelta(days=7)
    elif re.search(
        r"이번\s*주\s*(?:안에|중에|에\s*(?:가능|비는)|(?:가능한|비는)\s*시간)", text
    ):
        end = monday + timedelta(days=7)
    demo = bool(
        re.fullmatch(
            r"(?:회의\s*준비\s*)?(?:예시|샘플)(?:\s*보여\s*(?:줘|주세요))?[.!? ]*", text
        )
    )
    if demo:
        mailbox = "me@example.com"
        messages = [
            {
                "id": "example",
                "thread": "example",
                "subject": "아틀라스 시안 검토 회의 요청",
                "from": "김민지 <minji@example.com>",
                "recipient": "minji@example.com",
                "body": "새 시안을 함께 검토하고 싶습니다. 가능한 시간을 알려주세요.",
            }
        ]
    else:
        gmail = gmail_source.GmailConnector()
        if not gmail.is_connected():
            return (
                f"회의 준비에 Gmail 연결이 필요합니다. {SETUP}에서 로그인해 주세요.\n"
                "계정 연결 전에는 ‘/회의준비 예시’로 화면을 볼 수 있습니다."
            )
        query = (
            f"in:inbox -from:me after:{int(mail_start.timestamp()) - 1} "
            f"before:{int(mail_end.timestamp()) + 1} "
            '{회의 미팅 면담 meeting "일정 조율" "시간 조율"} ' + " ".join(topic)
        )
        mailbox = gmail.mailbox_address()
        messages = gmail.recent_conversations(query, limit=4, matches=_meeting_request)
        if not messages:
            return (
                f"회의 준비 · {mail_start:%m월 %d일}부터 받은 메일에서 "
                "회의 요청을 찾지 못했습니다."
                "\n프로젝트명이나 ‘지난주’를 붙여 다시 검색할 수 있습니다."
            )

    mail = messages[0]
    subject = _plain(mail["subject"], 180)
    recipient = mail["recipient"]
    if (
        not re.fullmatch(r"[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+", recipient)
        or recipient.casefold() == mailbox.casefold()
        or re.match(
            r"(?i)(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|calendar-notification)@",
            recipient,
        )
    ):
        recipient = ""
    title = ("회의 준비 예시 · " if demo else BRIEF) + subject
    source = (
        "예시 메일" if demo else f"[메일 원문]({_source_url(mailbox, mail['thread'])})"
    )
    lines = [
        title,
        f"{source} · 보낸 사람 {_plain(mail['from'], 140)}",
        _plain(re.sub(r"https?://\S+", "", mail["body"]), 240),
    ]
    for line in mail["body"].splitlines():
        if re.search(
            r"(?:까지|기한|마감|by\b).{0,35}(?:회신|답장|reply)|(?:회신|답장|reply).{0,35}(?:까지|기한|마감|by\b)",
            line,
            re.I,
        ):
            lines.append("회신 기한 원문 · " + _plain(line, 140))
            break
    if len(messages) > 1:
        lines.append("다른 회의 요청")
        lines.extend(
            f"[{_plain(m['subject'], 100)}]({_source_url(mailbox, m['thread'])})"
            for m in messages[1:4]
        )
    lines.extend(["", "관련 자료", *_related_documents(mail, topic, demo)])
    availability = _availability(start, end, minutes, recipient, demo)
    labels = [_slot_label(a, b) for a, b in availability.slots]
    lines.extend(["", f"후보 시간 · {minutes}분 · 한국시간", availability.description])
    lines.extend(f"{i}. {label}" for i, label in enumerate(labels, 1))
    if not labels and not availability.error:
        lines.append("조회 기간의 평일 09:00–18:00에는 가능한 시간이 없습니다.")
    draft = (
        (
            "안녕하세요. "
            + (" 또는 ".join(labels))
            + " (한국시간)에 회의가 가능합니다. 편하신 시간을 알려주세요."
        )
        if labels
        else (
            "안녕하세요. 회의 요청 확인했습니다. "
            "가능하신 시간을 알려주시면 제 일정과 맞춰 보겠습니다."
        )
    )
    lines.extend(["", "답장 초안", draft])
    if demo:
        lines.append(
            "\n예시 데이터입니다. 계정을 연결하면 내 메일과 일정을 조회합니다."
        )
    else:
        if labels and recipient:
            lines.append(
                f"\n초대 대상 · {recipient}\n"
                "후보를 골라 ‘첫 번째 시간으로 초대 보내줘’라고 말씀해 주세요."
            )
        lines.append("처리가 끝나면 ‘이 메일 보관해 줘’라고 말씀해 주세요.")
    answer = "\n".join(lines)
    if not demo:
        save_brief(
            answer,
            {
                "subject": " ".join(mail["subject"].split())[:180],
                "mailbox": mailbox,
                "message_id": mail["id"],
                "thread": mail["thread"],
                "recipient": recipient,
                "owner": availability.owner,
                "shared": availability.shared,
                "slots": [
                    (a.isoformat(), b.isoformat()) for a, b in availability.slots
                ],
            },
        )
    return answer


def meeting_turn(command: tuple, history: list) -> str:
    kind, value = command
    if kind == "prepare":
        try:
            return prepare_meeting(value)
        except API_ERRORS as error:
            return "회의 준비 · " + google_error(error)
        except ValueError as error:
            return "회의 준비 · " + str(error)
    for message in reversed(history):
        if message.role != "assistant":
            continue
        text = message.content.strip()
        if text.startswith("회의 준비 예시"):
            return "예시 회의안입니다. 계정을 연결한 뒤 ‘/회의준비’를 실행해 주세요."
        if kind == "confirm" and text.startswith("승인 대기 · "):
            ref = re.search(r"\n승인 번호 ([0-9a-f]{12})$", text)
            with closing(ApprovalStore()) as store:
                action = store.get_action(ref[1]) if ref else None
                if not action or action.action_type != value:
                    return "이 대화에서 해당 작업의 승인 요청을 찾을 수 없습니다."
                try:
                    return approve_meeting(store, action)
                except ValueError as error:
                    return str(error)
        if text.startswith("회의 준비"):
            brief = load_brief(text) if kind != "confirm" else None
            if brief:
                with closing(ApprovalStore()) as store:
                    return propose(store, brief, value)
            break
    return "먼저 이 대화에서 /회의준비 로 메일과 후보 시간을 확인해 주세요."


class MeetingAgent(BaseAgent):
    agent_id = "meeting_prep"
    handles_direct_commands = True

    def __init__(self, *args, command, history, **kwargs):
        super().__init__(*args, **kwargs)
        self.command = command
        self.history = history

    def run(self, input, context=None, **kwargs):
        self._emit_turn_start(input)
        answer = meeting_turn(self.command, self.history)
        self._emit_turn_end(content_length=len(answer))
        return AgentResult(content=answer)
