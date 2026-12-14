"""Exercise the local voice adapter without importing the CUDA environment."""

import io
import wave
from unittest.mock import Mock

import pytest

from openjarvis.speech import qwen3_tts as tts
from openjarvis.speech._tts_discovery import get_tts_backend


def test_sohee_is_opt_in_and_never_substituted(monkeypatch):
    # The global test fixture empties plugin registries between tests.
    tts.TTSRegistry.register_value("qwen3_tts", tts.Qwen3TTSBackend)
    tts.TTSRegistry.register_value("windows_sapi", lambda: Mock(health=lambda: True))
    monkeypatch.delenv("OPENJARVIS_SOHEE_PYTHON", raising=False)
    assert get_tts_backend("qwen3_tts", local_only=True) is None
    monkeypatch.setattr(tts, "_installed", lambda: True)
    backend = get_tts_backend("qwen3_tts", local_only=True)
    assert backend.backend_id == "qwen3_tts"
    assert backend.available_voices() == ["Sohee"]
    with pytest.raises(ValueError):
        backend.synthesize("반가워요.", voice_id="Vivian")


def test_only_fixed_app_lines_are_persisted(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "_installed", lambda: True)
    monkeypatch.setenv("OPENJARVIS_SOHEE_CACHE", str(tmp_path))
    audio = b"\x01\x02" * 2400
    render = Mock(return_value=audio)
    monkeypatch.setattr(tts._process, "render", render)
    model = tts.Qwen3TTSBackend()
    model.synthesize("개인 메일 본문이에요.")
    assert not list(tmp_path.iterdir())
    phrase = "네, 듣고 있어요."
    result = model.synthesize(phrase, voice_id="Sohee")
    with wave.open(io.BytesIO(result.audio)) as wav:
        assert wav.getframerate() == 24000
        assert wav.readframes(wav.getnframes()) == audio
    assert result.duration_seconds == 0.1
    assert result.voice_id == "Sohee"
    model.synthesize(phrase)
    render.assert_called_with(phrase, audio)
    assert len(list(tmp_path.iterdir())) == 1


def test_long_readout_preserves_values_and_uses_sentence_pauses():
    text = " ".join(["계산해 보니 2,400원이에요. 비율은 3.14%예요."] * 8)
    chunks = list(tts._segments(text))
    assert " ".join(chunks) == text
    assert all(chunk.endswith(".") and len(chunk) <= 110 for chunk in chunks)


def test_cached_wake_warms_gpu_then_releases_and_stops(monkeypatch):
    child = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"PCM 2\nab"))
    child.poll.return_value = None
    spawn = Mock(return_value=child)
    monkeypatch.setattr(tts, "_installed", lambda: True)
    monkeypatch.setenv("OPENJARVIS_SOHEE_PYTHON", "python")
    monkeypatch.setenv("__PYVENV_LAUNCHER__", "server")
    monkeypatch.setattr(tts.subprocess, "Popen", spawn)
    monkeypatch.setattr(tts.threading, "Timer", Mock(side_effect=lambda *a, **kw: Mock()))
    worker = tts._SoheeProcess()

    def expire(timer):
        monkeypatch.setattr(tts.threading, "current_thread", lambda: timer)
        worker._expire(False)

    worker.preload()
    before_speech = worker._timer
    assert child.stdin.getvalue() == b""
    assert "__PYVENV_LAUNCHER__" not in spawn.call_args.kwargs["env"]
    assert worker.render("네, 듣고 있어요.", b"cd") == b"cd"
    expire(before_speech)  # A cancelled timer cannot evict an active model.
    assert child.stdin.getvalue() == b'""\n'
    expire(worker._timer)
    assert child.stdin.getvalue() == b'""\nnull\n'
    assert worker.render("한 번 더요.") == b"ab"
    spawn.assert_called_once()
    expire(worker._timer)
    final_timer = worker._timer
    monkeypatch.setattr(tts.threading, "current_thread", lambda: final_timer)
    worker._expire(True)
    assert worker._child is None
    child.wait.assert_called_once()


def test_worker_discards_broken_audio_then_retries(monkeypatch):
    class Child:
        def __init__(self, data):
            self.stdout = io.BytesIO(data)
            self.stdin = io.BytesIO()

        def poll(self):
            return None

        def wait(self, timeout):
            return 0

    children = [Child(b"PCM 8\nxx"), Child(b"PCM 2\nab")]
    monkeypatch.setenv("OPENJARVIS_SOHEE_PYTHON", "python")
    monkeypatch.setattr(tts.subprocess, "Popen", Mock(side_effect=children))
    worker = tts._SoheeProcess()
    try:
        with pytest.raises(RuntimeError, match="Incomplete"):
            worker.render("다시 시도해 주세요.")
        assert worker.render("안녕하세요.") == b"ab"
    finally:
        worker.close()
