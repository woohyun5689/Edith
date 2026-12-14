from unittest.mock import MagicMock

import httpx

from openjarvis.core.config import JarvisConfig
from openjarvis.server import desktop_warmup


def test_only_preload_selected_sohee_outside_game_mode(monkeypatch):
    from openjarvis.speech import qwen3_tts

    config = JarvisConfig()
    warm = MagicMock()
    monkeypatch.setattr(qwen3_tts, "preload_sohee", warm)
    desktop_warmup.prepare_desktop(config, None)
    config.speech.tts_backend = "qwen3_tts"
    monkeypatch.setattr(desktop_warmup.game_mode, "enabled", True)
    desktop_warmup.prepare_desktop(config, None)
    warm.assert_not_called()
    monkeypatch.setattr(desktop_warmup.game_mode, "enabled", False)
    desktop_warmup.prepare_desktop(config, None)
    warm.assert_called_once_with()


def test_warmup_is_opt_in_and_skips_remote_or_in_use_models(monkeypatch):
    config = JarvisConfig()
    assert not config.server.desktop_warmup
    factory = MagicMock()
    monkeypatch.setattr(desktop_warmup.httpx, "Client", factory)
    config.engine.ollama.host = "https://example.org"
    desktop_warmup.prepare_desktop(config, "test-model")
    config.engine.ollama.host = "http://127.0.0.1:11434"
    desktop_warmup.prepare_desktop(config, None)
    monkeypatch.setattr(desktop_warmup.game_mode, "enabled", True)
    desktop_warmup.prepare_desktop(config, "test-model")
    factory.assert_not_called()
    monkeypatch.setattr(desktop_warmup.game_mode, "enabled", False)
    client = factory.return_value.__enter__.return_value
    client.get.return_value.raise_for_status.return_value.json.return_value = {"models": [{"name": "busy"}]}
    desktop_warmup.prepare_desktop(config, "test-model")
    client.post.assert_not_called()


def test_warmup_uses_chat_context_and_releases_an_idle_model(monkeypatch):
    config = JarvisConfig()
    config.engine.ollama.host = "http://127.0.0.1:11434"
    monkeypatch.setenv("JARVIS_NUM_CTX", "8192")
    factory = MagicMock()
    monkeypatch.setattr(desktop_warmup.httpx, "Client", factory)
    client = factory.return_value.__enter__.return_value
    client.get.return_value.raise_for_status.return_value.json.return_value = {"models": []}
    desktop_warmup.prepare_desktop(config, "installed:4b")
    client.post.assert_called_once_with("/api/generate", json={
        "model": "installed:4b", "stream": False, "keep_alive": "1m", "options": {"num_ctx": 8192},
    })
    client.get.side_effect = httpx.ConnectError("not ready")
    desktop_warmup.prepare_desktop(config, "installed:4b")
    assert client.post.call_count == 1
