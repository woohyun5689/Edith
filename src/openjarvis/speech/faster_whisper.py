"""Faster-Whisper speech-to-text backend (local, CTranslate2-based)."""

from __future__ import annotations

import io
import logging
import os
import re
import tempfile
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path
from threading import Lock, Timer, current_thread
from typing import List, Optional

from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech._stubs import Segment, SpeechBackend, TranscriptionResult

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None  # type: ignore[assignment, misc]

try:
    import ctranslate2
except ImportError:
    ctranslate2 = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)
_VAD_PARAMETERS = {"min_speech_duration_ms": 120, "speech_pad_ms": 200}
_SAMPLE_RATE = 16_000
_SHORT_UTTERANCE_SECONDS = 1.25
_ADJACENT_KOREAN_WORDS = re.compile(r"(?<![가-힣])([가-힣]{2,})(?=\s+([가-힣]{2,}))")


def _transcript_key(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()


def _partial_repeat_candidates(text: str) -> set[str]:
    """Find plausible merges of overlapping syllables across a word boundary."""
    candidates = set()
    for match in _ADJACENT_KOREAN_WORDS.finditer(text):
        left, right = match.groups()
        for overlap in range(1, min(len(left), len(right))):
            if left.endswith(right[:overlap]):
                candidate = text[:match.end(1)] + text[match.start(2) + overlap:]
                candidates.add(_transcript_key(candidate))
    return candidates


def _wake_question(text: str, wake_word: str) -> str | None:
    """Match a direct address, distinguishing a bare call from unrelated speech."""
    name = "".join(unicodedata.normalize("NFKC", wake_word).split())
    if not name:
        return None
    aliases = {
        "자비스": ("자비스", "차비스", "Jarvis"),
        "이디스": ("이디스", "Edith", "에디스", "이디쓰", "이디수야", "이지스야", "이비스야"),
    }.get(name, (name,))
    names = "|".join(
        r"\s*".join(re.escape(char) for char in alias) for alias in aliases
    )
    text = unicodedata.normalize("NFKC", text)
    if name == "이디스" and re.match(r"^이\s+디\s*스\s+플\s*레\s*이", text.strip()):
        return None
    match = re.match(
        rf"^[\W_]*(?:(?:헤이|hey)[\W_]+)?(?:{names})(?:\s*[야아])?(?=$|[\W_])[\W_]*",
        text,
        re.IGNORECASE,
    )
    return text[match.end() :].strip() if match else None


# These are complete, unambiguous questions the console can answer locally.
_CLOCK_QUERY = re.compile(
    r"(?:(?:지금은?|현재는?)?몇시(?:야|냐|니|지|예요|에요|인가요|입니까)?"
    r"|(?:오늘은?)?무슨요일(?:이야|이냐|이니|이지|이에요|인가요|입니까)?)"
)
_UNCERTAIN_EDITH = {"이디", "이디수", "이디즈", "이디시", "이비", "비스", "디스", "이스", "히디스", "이", "키스"}


@SpeechRegistry.register("faster-whisper")
class FasterWhisperBackend(SpeechBackend):
    """Local speech-to-text using Faster-Whisper (CTranslate2)."""

    backend_id = "faster-whisper"

    def __init__(
        self,
        model_size: str = "base",
        device: str = "auto",
        compute_type: str = "float16",
        language: str = "",
        short_model_path: str = "",
        model_idle_seconds: int = 0,
        wake_verifier_path: str = "",
    ) -> None:
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self._language = language
        self._short_model_path = short_model_path
        self._wake_verifier_path = wake_verifier_path
        self._model_idle_seconds = model_idle_seconds
        self._model: Optional[WhisperModel] = None
        self._whisper_available = False
        self._model_lock = Lock()
        self._model_users = 0
        self._idle_timer: Optional[Timer] = None
        self._last_error: Optional[str] = None

    def _resolve_compute_type(self) -> str:
        """Pick a CTranslate2 compute type supported by the configured device."""
        if ctranslate2 is None:
            return self._compute_type

        try:
            supported = set(ctranslate2.get_supported_compute_types(self._device))
        except Exception as exc:
            logger.debug(
                "Could not inspect CTranslate2 compute types for %s: %s",
                self._device,
                exc,
            )
            return self._compute_type

        if self._compute_type in supported:
            return self._compute_type

        preferences = (
            ("int8", "float32", "int8_float32", "int16")
            if self._compute_type == "float16"
            else ("float32", "int8", "int8_float32", "int16")
        )
        fallback = next((value for value in preferences if value in supported), None)
        if fallback is None:
            return self._compute_type

        logger.warning(
            "CTranslate2 compute_type=%r is not supported on device=%r; "
            "using %r instead",
            self._compute_type,
            self._device,
            fallback,
        )
        return fallback

    def _ensure_model(self) -> WhisperModel:
        """Lazy-load the Whisper model on first use."""
        if self._model is None:
            if WhisperModel is None:
                self._last_error = (
                    "faster-whisper is not installed. "
                    "Install with: uv sync --extra desktop"
                )
                raise ImportError(self._last_error)
            compute_type = self._resolve_compute_type()
            self._model = WhisperModel(
                self._model_size,
                device=self._device,
                compute_type=compute_type,
            )
        self._whisper_available = True
        self._last_error = None
        return self._model

    @contextmanager
    def _use_model(self) -> Iterator[WhisperModel]:
        """Keep Whisper resident until every active transcription has finished."""
        with self._model_lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            model = self._ensure_model()
            self._model_users += 1
        try:
            yield model
        finally:
            with self._model_lock:
                self._model_users -= 1
                if self._model_users == 0 and self._model_idle_seconds > 0:
                    self._idle_timer = Timer(
                        self._model_idle_seconds, self._unload_if_idle
                    )
                    self._idle_timer.daemon = True
                    self._idle_timer.start()

    def _unload_if_idle(self) -> None:
        with self._model_lock:
            # A cancelled timer may have reached this lock before the next use.
            if self._idle_timer is not current_thread():
                return
            self._idle_timer = None
            self._model = None

    def transcribe(
        self,
        audio: bytes,
        *,
        format: str = "wav",
        language: Optional[str] = None,
    ) -> TranscriptionResult:
        """Transcribe audio bytes using Faster-Whisper."""
        if self._short_model_path and (language or self._language) == "ko":
            return self._transcribe_korean(audio)
        try:
            # Write audio to a temp file (faster-whisper needs a file path).
            # delete=False + manual unlink: on Windows an open
            # NamedTemporaryFile holds an exclusive handle, so PyAV's reopen
            # of tmp.name inside model.transcribe() fails with EACCES.
            suffix = f".{format}" if not format.startswith(".") else format
            tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
            try:
                with tmp:
                    tmp.write(audio)

                kwargs = {}
                if language:
                    kwargs["language"] = language

                with self._use_model() as model:
                    segments_iter, info = model.transcribe(tmp.name, **kwargs)
                    segments_list = list(segments_iter)
            finally:
                try:
                    os.unlink(tmp.name)
                except OSError as unlink_exc:
                    logger.debug(
                        "Could not remove temp audio file %s: %s",
                        tmp.name,
                        unlink_exc,
                    )
        except Exception as exc:
            self._last_error = str(exc)
            raise

        self._last_error = None
        return self._result(segments_list, info)

    @staticmethod
    def _result(segments_list, info) -> TranscriptionResult:
        text = "".join(seg.text for seg in segments_list).strip()
        segments = [
            Segment(
                text=seg.text.strip(),
                start=seg.start,
                end=seg.end,
                confidence=None,
            )
            for seg in segments_list
        ]

        return TranscriptionResult(
            text=text,
            language=getattr(info, "language", None),
            confidence=getattr(info, "language_probability", None),
            duration_seconds=getattr(info, "duration", 0.0),
            segments=segments,
        )

    @cached_property
    def _short_recognizer(self):
        if not self._short_model_path:
            return None
        path = Path(self._short_model_path)
        model = path / "model.int8.onnx"
        tokens = path / "tokens.txt"
        try:
            if not model.is_file() or not tokens.is_file():
                raise FileNotFoundError(f"SenseVoice model files not found in {path}")
            from sherpa_onnx import OfflineRecognizer

            return OfflineRecognizer.from_sense_voice(
                model=str(model),
                tokens=str(tokens),
                language="ko",
                use_itn=True,
                num_threads=4,
            )
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Could not load the configured SenseVoice model: %s", exc)
            return None

    @staticmethod
    def _recognize_short(recognizer, samples) -> str:
        stream = recognizer.create_stream()
        stream.accept_waveform(_SAMPLE_RATE, samples)
        recognizer.decode_stream(stream)
        return stream.result.text.strip()

    @cached_property
    def _wake_verifier(self):
        if not self._wake_verifier_path or WhisperModel is None:
            return None
        path = Path(self._wake_verifier_path)
        if not path.is_absolute() or not (path / "model.bin").is_file():
            return None
        try:
            return WhisperModel(
                str(path), device="cpu", compute_type="int8",
                cpu_threads=6, local_files_only=True,
            )
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Local wake verifier unavailable: %s", exc)
            return None

    def _verify_short_call(self, samples, text: str, word: str) -> str:
        """Only recover a bare call. A retry must never infer an action."""
        candidate = _transcript_key(text)
        if _transcript_key(word) != "이디스" or candidate not in _UNCERTAIN_EDITH:
            return text
        verifier = self._wake_verifier
        if verifier is None:
            return text
        try:
            segments, _ = verifier.transcribe(
                samples, language="ko", initial_prompt="이디스.", beam_size=1,
                temperature=0, without_timestamps=True, condition_on_previous_text=False,
                max_new_tokens=18,
            )
            parts = list(segments)
            # A vocabulary hint can bias very short clips. Reject uncertain
            # matches and any extra words, even if they start with the name.
            threshold = -0.10 if candidate in {"이", "키스"} else -0.16
            if len(parts) == 1 and parts[0].avg_logprob >= threshold and (
                _transcript_key(parts[0].text) in {"이디스", "이디스야"}
            ):
                return "이디스."
        except (RuntimeError, ValueError) as exc:
            logger.warning("Local wake verification failed: %s", exc)
        return text

    def _transcribe_korean(
        self, audio: bytes, wake_word: str = ""
    ) -> TranscriptionResult:
        from faster_whisper.audio import decode_audio
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        samples = decode_audio(io.BytesIO(audio), sampling_rate=_SAMPLE_RATE)
        duration = len(samples) / _SAMPLE_RATE
        speech = get_speech_timestamps(
            samples,
            # The recorder can end before the default two seconds of silence.
            VadOptions(
                min_speech_duration_ms=80,
                min_silence_duration_ms=300,
                speech_pad_ms=0,
            ),
        )
        if not speech:
            return TranscriptionResult(
                text="", language="ko", duration_seconds=duration
            )

        # Time spent waiting at the microphone does not count as speech.
        spoken = (speech[-1]["end"] - speech[0]["start"]) / _SAMPLE_RATE
        short_recognizer = self._short_recognizer
        watching = bool(wake_word) and self._model_idle_seconds > 0
        short_text = None
        quick_check = self._model_idle_seconds > 0 and spoken <= 3.0
        if short_recognizer is not None and (
            watching or quick_check or spoken <= _SHORT_UTTERANCE_SECONDS
        ):
            short_text = self._recognize_short(short_recognizer, samples)
            if watching and spoken <= _SHORT_UTTERANCE_SECONDS and duration <= 3:
                short_text = self._verify_short_call(samples, short_text, wake_word)

        question = _wake_question(short_text or "", wake_word)
        if quick_check and not watching and spoken > _SHORT_UTTERANCE_SECONDS:
            # Follow-ups use an empty wake word. Keep full dictation quality
            # for everything except a recognized local clock question.
            if not _CLOCK_QUERY.fullmatch(_transcript_key(short_text or "")):
                short_text = None
        has_wake_question = bool(question)
        refine_wake_question = (
            watching and spoken > _SHORT_UTTERANCE_SECONDS and has_wake_question
            and not _CLOCK_QUERY.fullmatch(_transcript_key(question or ""))
        )
        # Only accept a correction when Whisper independently hears the merged syllables.
        # Unaddressed background audio does not trigger this extra inference.
        candidates = (
            _partial_repeat_candidates(short_text)
            if short_text and (not wake_word or has_wake_question)
            else set()
        )
        # Screen passive microphone clips on the CPU. A longer addressed
        # question still gets the full Whisper transcription.
        if short_text is None or refine_wake_question or candidates:
            try:
                with self._use_model() as model:
                    segments, info = model.transcribe(
                        samples,
                        language="ko",
                        initial_prompt=f"{wake_word}." if wake_word else None,
                        condition_on_previous_text=False,
                        without_timestamps=True,
                        vad_filter=True,
                        vad_parameters=_VAD_PARAMETERS,
                    )
                    result = self._result(list(segments), info)
                if (
                    short_text is None
                    or (refine_wake_question and _wake_question(result.text, wake_word))
                    or _transcript_key(result.text) in candidates
                ):
                    return result
            except (ImportError, RuntimeError, ValueError) as exc:
                self._last_error = str(exc)
                if short_recognizer is None:
                    raise
                logger.warning(
                    "Whisper transcription failed; using SenseVoice: %s", exc
                )

        text = (
            short_text
            if short_text is not None
            else self._recognize_short(short_recognizer, samples)
        )
        segments = []
        if text:
            segments.append(Segment(
                text=text,
                start=speech[0]["start"] / _SAMPLE_RATE,
                end=speech[-1]["end"] / _SAMPLE_RATE,
            ))
        return TranscriptionResult(
            text=text,
            language="ko",
            duration_seconds=duration,
            segments=segments,
        )

    def health(self) -> bool:
        """Check if model is loaded or loadable."""
        if self._model_idle_seconds > 0 and (
            self._whisper_available or self._short_recognizer is not None
        ):
            return True
        try:
            with self._use_model():
                return True
        except Exception as exc:
            self._last_error = str(exc)
            logger.debug("Faster-Whisper health check failed: %s", exc)
            return self._language == "ko" and self._short_recognizer is not None

    def transcribe_wake(self, audio: bytes, wake_word: str) -> str:
        """Decode a short Korean microphone clip in memory on the local model."""
        if self._short_model_path:
            return self._transcribe_korean(audio, wake_word).text
        with self._use_model() as model:
            segments, _ = model.transcribe(
                io.BytesIO(audio),
                language="ko",
                initial_prompt=f"{wake_word}." if wake_word else None,
                condition_on_previous_text=False,
                vad_filter=True,
                vad_parameters=_VAD_PARAMETERS,
            )
            return "".join(segment.text for segment in segments).strip()

    def last_error(self) -> Optional[str]:
        """Return the last model load or transcription error, if any."""
        return self._last_error

    def supported_formats(self) -> List[str]:
        """Supported audio formats (same as ffmpeg/Whisper)."""
        return ["wav", "mp3", "m4a", "ogg", "flac", "webm"]
