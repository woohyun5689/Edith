"""Keep a truncated Ollama reply identifiable at the desktop chat endpoint."""
import json

import httpx
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from openjarvis.agents.simple import SimpleAgent  # noqa: E402
from openjarvis.core.config import JarvisConfig  # noqa: E402
from openjarvis.engine.multi import MultiEngine  # noqa: E402
from openjarvis.engine.ollama import OllamaEngine  # noqa: E402
from openjarvis.server.app import create_app  # noqa: E402


@pytest.mark.parametrize("stream", [True, False])
def test_token_limit_survives_ollama_desktop_path(stream):
    model = "jarvis-ko:gemma4-12b"
    prefix = "두 번째 문단에서"

    def upstream(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": model}]})
        assert request.url.path == "/api/chat"
        result = {
            "model": model,
            "message": {"role": "assistant", "content": prefix},
            "done": True,
            "done_reason": "length",
        }
        if json.loads(request.content).get("stream"):
            return httpx.Response(200, content=json.dumps(result) + "\n")
        return httpx.Response(200, json=result)

    local = OllamaEngine(host="http://test.invalid")
    local._client.close()
    transport = httpx.MockTransport(upstream)
    local._client = httpx.Client(base_url="http://test.invalid", transport=transport)
    local._async_transport = transport
    engine = MultiEngine([("ollama", local)])
    config = JarvisConfig()
    config.security.enabled = config.analytics.enabled = config.traces.enabled = False
    agent = SimpleAgent(engine, model)
    app = create_app(engine, model, agent=agent, config=config)
    with TestClient(app) as client:
        response = client.post(
            "/v1/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "user", "content": "라디오에 관한 글을 두 문단으로 적어 줘."}],
                "stream": stream,
            },
        )
        response.raise_for_status()
        if stream:
            choices = [
                json.loads(line[5:])["choices"][0]
                for line in response.text.splitlines()
                if line.startswith("data:") and line[5:].strip() != "[DONE]"
            ]
            assert "".join(choice["delta"].get("content") or "" for choice in choices) == prefix
            reason = choices[-1]["finish_reason"]
        else:
            choice = response.json()["choices"][0]
            assert choice["message"]["content"] == prefix
            reason = choice["finish_reason"]
        assert reason == "length"
