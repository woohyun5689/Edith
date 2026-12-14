"""Local Korean Sohee voice. Keep GPU dependencies out of the main server."""

from __future__ import annotations

import atexit
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import wave

from openjarvis.core.registry import TTSRegistry
from openjarvis.speech.tts import TTSBackend, TTSResult

_WORKER = Path(__file__).with_name("_sohee_worker.py")
_RATE = 24000
_IDLE_SECONDS = 120
_EXIT_SECONDS = 15 * 60
_SYSTEM_LINES = frozenset({"네, 듣고 있어요.", "안녕하세요, 이디스예요. 오늘은 뭘 도와드릴까요?"})


def _segments(text: str, limit: int = 110):
    """Keep sentence boundaries and leave room for long spoken numbers."""
    text = text.strip()
    while len(text) > limit:
        part = text[:limit + 1]
        sentence = re.match(r'^.*[.!?。！？…]["”’]?(?=\s)', part, re.S)
        end = sentence.end() if sentence else part.rfind(" ")
        if end < 1:
            end = limit
        yield text[:end]
        text = text[end:].lstrip()
    if text:
        yield text


def _installed() -> bool:
    python = Path(os.environ.get("OPENJARVIS_SOHEE_PYTHON", ""))
    model = Path(os.environ.get("OPENJARVIS_SOHEE_MODEL", ""))
    return (
        python.is_absolute() and python.is_file() and _WORKER.is_file()
        and model.is_absolute() and (model / "config.json").is_file()
        and (model / "model.safetensors").is_file()
        and (model / "speech_tokenizer" / "model.safetensors").is_file()
    )


class _SoheeProcess:
    """Share one model across read-aloud, voice console and the speech tool."""

    def __init__(self):
        self._lock = threading.Lock()
        self._child: subprocess.Popen | None = None
        self._timer: threading.Timer | None = None

    def _start(self) -> subprocess.Popen:
        if self._child is None or self._child.poll() is not None:
            self._stop()
            env = os.environ.copy()
            env.pop("__PYVENV_LAUNCHER__", None)
            env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
            self._child = subprocess.Popen(
                [env["OPENJARVIS_SOHEE_PYTHON"], "-I", "-u", str(_WORKER)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return self._child

    def _stop(self):
        child, self._child = self._child, None
        if child is None:
            return
        if child.stdin:
            child.stdin.close()
        if child.stdout:
            child.stdout.close()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)

    def close(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self._stop()

    def preload(self):
        """Import the separate Python libraries without loading GPU weights."""
        if _installed():
            with self._lock:
                self._start()
                if self._timer is None:
                    self._schedule_expiry(_EXIT_SECONDS, exit_worker=True)

    @staticmethod
    def _send(child: subprocess.Popen, text: str | None):
        assert child.stdin is not None
        child.stdin.write(json.dumps(text).encode("ascii") + b"\n")
        child.stdin.flush()

    def _schedule_expiry(self, delay: float, *, exit_worker: bool = False):
        self._timer = threading.Timer(delay, self._expire, args=(exit_worker,))
        self._timer.daemon = True
        self._timer.start()

    def _expire(self, exit_worker: bool):
        with self._lock:
            if self._timer is not threading.current_thread():
                return
            self._timer = None
            if exit_worker or self._child is None:
                self._stop()
                return
            try:
                # Release the GPU weights first. Keep imports warm for a while.
                self._send(self._child, None)
                self._schedule_expiry(_EXIT_SECONDS - _IDLE_SECONDS, exit_worker=True)
            except OSError:
                self._stop()

    def render(self, text: str, cached: bytes | None = None) -> bytes:
        with self._lock:
            if self._timer:
                self._timer.cancel()
            try:
                child = self._start()
                # A cached acknowledgement plays immediately while the model
                # starts loading for the follow-up. No microphone audio is sent.
                if cached is not None:
                    self._send(child, "")
                    return cached
                assert child.stdout is not None
                self._send(child, text)
                header = child.stdout.readline(128)
                if not header.startswith(b"PCM "):
                    raise RuntimeError("Sohee worker unavailable: " + header.decode("ascii", "replace").strip())
                size = int(header[4:])
                if not 0 < size <= 2 * _RATE * 120 or size % 2:
                    raise RuntimeError("Invalid audio size from Sohee")
                pcm = child.stdout.read(size)
                if len(pcm) != size:
                    raise RuntimeError("Incomplete audio from Sohee")
                return pcm
            except Exception:
                self._stop()
                raise
            finally:
                if self._child is not None:
                    self._schedule_expiry(_IDLE_SECONDS)


_process = _SoheeProcess()
atexit.register(_process.close)


def preload_sohee() -> None:
    _process.preload()


def _system_clip(text: str) -> Path | None:
    # Persist only these two public, fixed app phrases, never user replies.
    directory = Path(os.environ.get("OPENJARVIS_SOHEE_CACHE", ""))
    if text not in _SYSTEM_LINES or not directory.is_absolute():
        return None
    key = hashlib.sha256(_WORKER.read_bytes() + text.encode()).hexdigest()
    return directory / (key + ".pcm")


@TTSRegistry.register("qwen3_tts")
class Qwen3TTSBackend(TTSBackend):
    backend_id = "qwen3_tts"

    def health(self) -> bool:
        return _installed()

    def available_voices(self) -> list[str]:
        return ["Sohee"] if self.health() else []

    def synthesize(
        self, text: str, *, voice_id: str = "", speed: float = 1.0, output_format: str = "wav",
    ) -> TTSResult:
        if voice_id.casefold() not in ("", "sohee") or output_format != "wav":
            raise ValueError("This local voice supports Sohee in WAV format.")
        if not text.strip() or not 0.7 <= speed <= 1.3:
            raise ValueError("Expected text and a speech rate between 0.7 and 1.3.")
        if not self.health():
            raise RuntimeError("Local Sohee model or interpreter missing")
        clip = _system_clip(text)
        cached = clip.read_bytes() if clip and clip.is_file() else None
        if not cached or len(cached) % 2:
            cached = None
        pause = bytes(int(_RATE * 0.18) * 2)
        pcm = pause.join(_process.render(part, cached) for part in _segments(text))
        if clip and cached is None:
            clip.parent.mkdir(parents=True, exist_ok=True)
            clip.write_bytes(pcm)
        out = io.BytesIO()
        rate = round(_RATE * speed)
        with wave.open(out, "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            wav.writeframes(pcm)
        return TTSResult(
            audio=out.getvalue(), format="wav", sample_rate=rate, voice_id="Sohee",
            duration_seconds=len(pcm) / (2 * rate),
        )
