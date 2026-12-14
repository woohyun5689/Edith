"""Single, explicit local tool turns for desktop chat and voice."""

from __future__ import annotations

import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

from openjarvis.agents._stubs import AgentResult, ToolUsingAgent
from openjarvis.agents.tool_resolver import resolve_agent_tools
from openjarvis.cli.serve import _resolve_allowed_tools
from openjarvis.core.types import ToolCall
from openjarvis.server.chat_weather import (
    ASK_LOCATION,
    describe_weather,
    weather_question,
)

_SHORTCUTS = {
    "/계산": ("calculator", "expression"),
    "/자료": ("knowledge_search", "query"),
    "/기억": ("memory_store", "content"),
    "/기억검색": ("memory_search", "query"),
    "/날씨": ("get_weather", "location"),
    "/이미지": ("image_generate", "prompt"),
    "/받아쓰기": ("audio_transcribe", "file_path"),
    "/PDF": ("pdf_extract", "file_path"),
    "/읽어줘": ("text_to_speech", "text"),
    "/브라우저": ("browser_navigate", "url"),
}
_SUM = re.compile(
    r"^([0-9][0-9. ()+*/%\-]{0,120}?)\s*(?:을|를|는|은)?\s*"
    r"(?:계산해\s*줘|계산해\s*주세요|얼마야|얼마인가요)[?.! ]*$"
)
_DATA_TOOLS = {"knowledge_search", "knowledge_sql", "scan_chunks"}
_HELP = (
    "채팅 명령\n/계산 수식 · /날씨 도시 · /자료 검색어 · "
    "/기억 내용 · /기억검색 검색어\n"
    "/PDF 파일경로 · /받아쓰기 오디오경로 · /읽어줘 문장 · "
    "/이미지 설명 · /브라우저 URL\n"
    "/회의준비 [프로젝트명] · /회의준비 예시\n"
    "도구 입력 형식은 /도구 이름, 직접 실행은 /도구 이름 {JSON}으로 확인할 수 있습니다."
)


def trusted_desktop_request(request):
    if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
        return False
    origin = request.headers.get("origin")
    if not origin:
        return True
    try:
        url = urlsplit(origin)
        return url.scheme in {"http", "https", "tauri"} and url.hostname in {
            "localhost",
            "127.0.0.1",
            "::1",
            "tauri.localhost",
        }
    except ValueError:
        return False


def _parse(text: str, history=()):
    text = text.strip()
    if text in {"/기능", "/도구", "/tools"}:
        return "", None, "list"
    words = text.split(maxsplit=1)
    command = words[0] if words else ""
    arg = words[1].strip() if len(words) > 1 else ""
    if command in ("/도구", "/tool", "/스킬"):
        parts = arg.split(maxsplit=1)
        if not parts:
            return "", None, "skills" if command == "/스킬" else "list"
        if command == "/스킬":
            parts[0] = "skill_" + parts[0]
        if len(parts) == 1:
            return parts[0], None, ""
        try:
            value = json.loads(parts[1])
            if not isinstance(value, dict):
                raise ValueError
        except ValueError:
            return parts[0], None, "입력은 JSON 객체여야 합니다."
        return parts[0], value, ""
    shortcut = _SHORTCUTS.get(command) or _SHORTCUTS.get(command.upper())
    if shortcut:
        name, key = shortcut
        if not arg:
            return name, None, ""
        args = {key: arg.strip('"') if key == "file_path" else arg}
        if name == "text_to_speech":
            args["backend"] = "windows_sapi"
        return name, args, ""
    weather = weather_question(text, history)
    if weather is not None:
        notice = "" if weather.location else ASK_LOCATION
        return "get_weather", weather.arguments(), notice
    if match := _SUM.fullmatch(text):
        return "calculator", {"expression": match.group(1)}, ""
    return None


def recognizes_local_command(messages) -> bool:
    return _parse(messages[-1].content, messages[:-1]) is not None


def local_agent_for(state, request):
    from openjarvis.server.chat_meetings import MeetingAgent, meeting_command

    command = meeting_command(request.messages[-1].content)
    if command is not None:
        return MeetingAgent(
            state.engine, request.model, bus=state.bus,
            command=command, history=request.messages[:-1],
        )
    parsed = _parse(request.messages[-1].content, request.messages[:-1])
    if parsed is None:
        return None
    from openjarvis.server.agent_manager_routes import _get_or_create_memory_backend

    name, args, notice = parsed
    if notice == ASK_LOCATION and state.config.tools.weather.default_location:
        args["location"] = state.config.tools.weather.default_location
        notice = ""
    allowed, _ = _resolve_allowed_tools(state.config)
    resolved = None
    tool = None
    if notice == "list":
        notice = (
            _HELP
            + "\n/스킬 · /스킬 이름 {JSON}\n\n설정된 도구\n"
            + ", ".join(sorted(allowed))
        )
    elif notice == "skills" or name.startswith("skill_"):
        from openjarvis.cli.skill_cmd import _get_manager, _skill_tool_names
        from openjarvis.tools._stubs import ToolExecutor

        manager = _get_manager(state.bus)
        skill_name = name.removeprefix("skill_")
        if notice == "skills" or skill_name not in manager.skill_names():
            notice = "설치된 스킬\n" + ", ".join(sorted(manager.skill_names()))
        elif not notice:
            names = _skill_tool_names(manager, skill_name)
            missing = set(names) - allowed
            if missing:
                notice = "활성화가 필요한 도구: " + ", ".join(sorted(missing))
            else:
                resolved = resolve_agent_tools(
                    {"config": {"tools": names, "mcp_tools": False}},
                    engine=state.engine,
                    model=request.model,
                    memory_backend=_get_or_create_memory_backend(state),
                    channel_backend=state.channel_bridge,
                    app_config=state.config,
                )
                executor = ToolExecutor(
                    resolved.instances,
                    bus=state.bus,
                    agent_id=state.agent_name,
                    capability_policy=state.capability_policy,
                    rate_limiter=state.rate_limiter,
                )
                executor.begin_session([request.messages[-1].content])
                manager.set_tool_executor(executor)
                tool = next(
                    (t for t in manager.get_skill_tools() if t.spec.name == name), None
                )
                if tool is None:
                    notice = "이 스킬은 직접 실행하는 정의가 없습니다."
                elif args is None:
                    notice = (
                        tool.spec.description
                        + "\n"
                        + json.dumps(tool.spec.parameters, ensure_ascii=False, indent=2)
                    )
    elif name not in allowed:
        notice = (
            f"현재 데스크톱에서 활성화된 도구 목록은 /기능으로 확인하세요 ({name})."
        )
    elif not notice:
        record = {
            "agent_type": "deep_research" if name in _DATA_TOOLS else "simple",
            "config": {"tools": [name], "mcp_tools": False},
        }
        resolved = resolve_agent_tools(
            record,
            engine=state.engine,
            model=request.model,
            memory_backend=_get_or_create_memory_backend(state),
            channel_backend=state.channel_bridge,
            app_config=state.config,
        )
        tool = next((t for t in resolved.instances if t.spec.name == name), None)
        if tool is None:
            notice = f"{name} 도구가 이 실행 환경에 등록되어 있지 않습니다."
        elif args is None:
            notice = (
                tool.spec.description
                + "\n"
                + json.dumps(tool.spec.parameters, ensure_ascii=False, indent=2)
            )
    return LocalCommandAgent(
        state.engine,
        request.model,
        tools=[tool] if tool else [],
        agent_id=state.agent_name or "simple",
        bus=state.bus,
        capability_policy=state.capability_policy,
        rate_limiter=state.rate_limiter,
        name=name,
        tool_args=args,
        notice=notice,
        resolved=resolved,
    )


class LocalCommandAgent(ToolUsingAgent):
    agent_id = "desktop_tools"
    handles_direct_commands = True

    def __init__(self, *args, name, tool_args, notice, resolved, **kwargs):
        super().__init__(*args, **kwargs)
        self.name, self.params, self.notice, self.resolved = (
            name,
            tool_args,
            notice,
            resolved,
        )

    def run(self, input, context=None, **kwargs):
        self._emit_turn_start(input)
        results = []
        try:
            if self.notice:
                answer = self.notice
            else:
                call = ToolCall(
                    id=uuid4().hex,
                    name=self.name,
                    arguments=json.dumps(self.params, ensure_ascii=False),
                )
                result = self._executor.execute(call)
                results.append(result)
                answer = result.content
                if result.success and self.name == "get_weather":
                    data = json.loads(answer)
                    if data.get("provider") == "open-meteo" and not self.params.get(
                        "include_forecast"
                    ):
                        answer = describe_weather(data, self.params.get("forecast_day"))
        finally:
            if self.resolved:
                self.resolved.close()
        self._emit_turn_end(content_length=len(answer))
        return AgentResult(content=answer, tool_results=results)
