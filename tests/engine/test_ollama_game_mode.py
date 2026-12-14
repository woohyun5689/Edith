"""Game mode must switch every local chat path to CPU and preserve the active turn."""

import asyncio
import json

import httpx
import pytest

from openjarvis.core.types import Message, Role, ToolCall
from openjarvis.engine.ollama import OllamaEngine
from openjarvis.engine.ollama_game_mode import OllamaGameMode, game_mode

LOCAL = "http://127.0.0.1:11434"
MODEL = "qwen3.5:4b-q4_K_M"


def test_game_mode_preserves_current_tools_and_drops_old_history(monkeypatch):
    monkeypatch.setattr(game_mode, "enabled", True)
    messages = [
        Message(Role.SYSTEM, "Follow these instructions."),
        Message(Role.USER, "old request"),
        Message(Role.ASSISTANT, "old response"),
        Message(Role.USER, "latest previous request"),
        Message(Role.ASSISTANT, "x" * 4000),
        Message(Role.USER, "current request", images=["image"]),
        Message(Role.ASSISTANT, tool_calls=[ToolCall("call_a", "calculator", "{}")]),
        Message(Role.TOOL, "current tool result", tool_call_id="call_a"),
    ]
    compact, options = game_mode.prepare(LOCAL, messages, {"num_gpu": 16})
    assert compact[0] is messages[0]
    assert compact[-3:] == messages[-3:]
    assert all(message.text != "old request" for message in compact)
    assert len(compact[2].text) < len(messages[4].text)
    assert options["num_gpu"] == 0 and options["num_thread"] == 6
    assert game_mode.prepare("http://ollama.example:11434", messages, {}) == (messages, {})


def test_generate_and_stream_use_cpu_only_in_game_mode(monkeypatch):
    payloads = []

    def respond(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        reply = {"message": {"content": "ok"}, "done": True, "done_reason": "stop"}
        if payload["stream"]:
            return httpx.Response(200, text=json.dumps(reply) + "\n")
        return httpx.Response(200, json=reply)

    engine = OllamaEngine(LOCAL)
    transport = httpx.MockTransport(respond)
    engine._client.close()
    engine._client = httpx.Client(base_url=LOCAL, transport=transport)
    engine._async_transport = transport
    messages = [Message(Role.USER, "hello")]

    async def collect():
        assert [text async for text in engine.stream(messages, model=MODEL)] == ["ok"]

    try:
        monkeypatch.setattr(game_mode, "enabled", True)
        assert engine.generate(messages, model=MODEL)["content"] == "ok"
        asyncio.run(collect())
        monkeypatch.setattr(game_mode, "enabled", False)
        engine.generate(messages, model=MODEL)
    finally:
        engine.close()

    assert all(payload["options"]["num_gpu"] == 0 for payload in payloads[:2])
    assert "num_gpu" not in payloads[-1]["options"]


@pytest.mark.parametrize("vram", [0, 1024])
def test_activation_verifies_actual_cpu_placement(monkeypatch, vram):
    profile = OllamaGameMode()
    requests = []
    client_class = httpx.Client

    def respond(request):
        requests.append(request)
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": MODEL, "size_vram": vram}]})
        return httpx.Response(200, json={"done": True})

    monkeypatch.setattr(httpx, "Client", lambda **kw: client_class(transport=httpx.MockTransport(respond), **kw))
    if vram:
        with pytest.raises(RuntimeError, match="did not load the model on CPU"):
            profile.set_enabled(True, host=LOCAL, model=MODEL)
        assert not profile.enabled
    else:
        profile.set_enabled(True, host=LOCAL, model=MODEL)
        assert profile.enabled
        profile.set_enabled(False, host=LOCAL, model=MODEL)
        assert not profile.enabled
    assert json.loads(requests[0].content)["options"]["num_gpu"] == 0
