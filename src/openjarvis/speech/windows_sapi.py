"""Synthesize WAV audio in memory with voices installed in Windows."""

from __future__ import annotations

import io
import math
import re
import wave
from functools import wraps

import pythoncom
import winerror
from win32com.client import Dispatch

from openjarvis.core.registry import TTSRegistry
from openjarvis.speech.tts import TTSBackend, TTSResult

_SAFT_22KHZ_16BIT_MONO = 22
_SVSF_IS_NOT_XML = 16
_SAMPLE_RATE = 22050
# Heami inserts long runs of digital silence at commas and sentence boundaries.
# Match only exact zeros lasting at least 200 ms in 16-bit mono PCM.
_LONG_SILENCE = re.compile(rb"\x00{%d,}" % (2 * _SAMPLE_RATE // 5))


def _shorten_heami_pauses(samples: bytes) -> bytes:
    """Keep the voice and short breath sounds intact, trimming only silence."""
    def shorten(gap: re.Match[bytes]) -> bytes:
        size = gap.end() - gap.start()
        if gap.end() == len(samples):
            keep_ms = 100
        elif size >= _SAMPLE_RATE:  # at least half a second
            keep_ms = 240
        else:
            keep_ms = 85
        # A nonzero sample on either side can contribute a single zero byte.
        boundary_bytes = gap.start() % 2 + gap.end() % 2
        return bytes(2 * (_SAMPLE_RATE * keep_ms // 1000) + boundary_bytes)

    return _LONG_SILENCE.sub(shorten, samples)


def _com_call(method):
    @wraps(method)
    def wrapped(*args, **kwargs):
        # Worker threads may already have a COM apartment. Only balance our initialization.
        initialized = False
        try:
            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            initialized = True
        except pythoncom.com_error as exc:
            if exc.hresult != winerror.RPC_E_CHANGED_MODE:
                raise
        try:
            # All COM references stay in the inner frame and are released before teardown.
            return method(*args, **kwargs)
        finally:
            if initialized:
                pythoncom.CoUninitialize()
    return wrapped


def _token_id(token) -> str:
    return token.Id.rsplit("\\", 1)[-1]


@_com_call
def _render_pcm(text: str, voice_id: str, speed: float) -> tuple[str, bytes]:
    speaker = Dispatch("SAPI.SpVoice")
    token = stream = fmt = None
    try:
        if voice_id:
            for token in speaker.GetVoices():
                if _token_id(token).casefold() == voice_id.casefold():
                    speaker.Voice = token
                    break
            else:
                raise ValueError("The selected Windows speech voice is not installed.")
        speaker.Rate = max(-10, min(10, round(5 * math.log2(speed))))
        stream = Dispatch("SAPI.SpMemoryStream")
        fmt = Dispatch("SAPI.SpAudioFormat")
        fmt.Type = _SAFT_22KHZ_16BIT_MONO
        stream.Format = fmt
        speaker.AllowAudioOutputFormatChangesOnNextSet = False
        speaker.AudioOutputStream = stream
        speaker.Speak(text, _SVSF_IS_NOT_XML)
        return _token_id(speaker.Voice), bytes(stream.GetData())
    finally:
        # An exception's traceback also retains its frame. Release the interfaces in
        # that case before the worker returns to the pool.
        del speaker, token, stream, fmt


@TTSRegistry.register("windows_sapi")
class WindowsSapiBackend(TTSBackend):
    backend_id = "windows_sapi"

    @_com_call
    def available_voices(self) -> list[str]:
        return [_token_id(token) for token in Dispatch("SAPI.SpVoice").GetVoices()]

    def health(self) -> bool:
        return bool(self.available_voices())

    def synthesize(
        self, text: str, *, voice_id: str = "", speed: float = 1.0, output_format: str = "wav"
    ) -> TTSResult:
        if output_format != "wav":
            raise ValueError("Windows speech synthesis supports WAV output.")
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError("Voice speed must be positive.")
        selected, samples = _render_pcm(text, voice_id, speed)
        if not samples:
            raise RuntimeError("Windows returned an empty speech stream.")
        if selected.casefold() == "tts_ms_ko-kr_heami_11.0":
            samples = _shorten_heami_pauses(samples)
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setparams((1, 2, _SAMPLE_RATE, 0, "NONE", "not compressed"))
            wav.writeframes(samples)
        return TTSResult(
            audio=buffer.getvalue(),
            format="wav",
            duration_seconds=len(samples) / (2 * _SAMPLE_RATE),
            voice_id=selected,
            sample_rate=_SAMPLE_RATE,
        )
