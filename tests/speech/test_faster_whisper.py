"""Tests for Faster-Whisper speech backend."""

from unittest.mock import MagicMock, patch

import pytest

from openjarvis.core.registry import SpeechRegistry
from openjarvis.speech import faster_whisper
from openjarvis.speech.faster_whisper import FasterWhisperBackend


@pytest.fixture(autouse=True)
def _register_faster_whisper():
    """Re-register after any registry clear."""
    if not SpeechRegistry.contains("faster-whisper"):
        SpeechRegistry.register_value("faster-whisper", FasterWhisperBackend)


def test_faster_whisper_backend_registers():
    """Backend registers itself in SpeechRegistry."""
    assert SpeechRegistry.contains("faster-whisper")


@pytest.mark.parametrize("text", [
    "이 디스, 지금 몇 시야?", "이디수야. 몇 시니?", "Hey Edith! 오늘 무슨 요일이야?",
    "이지스야 지금 몇 시야?", "에디스야, 현재 몇 시인가요?",
])
def test_clock_request_never_needs_large_whisper(monkeypatch, text):
    import numpy as np

    audio = pytest.importorskip("faster_whisper.audio")
    vad = pytest.importorskip("faster_whisper.vad")
    samples = np.zeros(48000, dtype=np.float32)
    monkeypatch.setattr(audio, "decode_audio", lambda *args, **kwargs: samples)
    monkeypatch.setattr(vad, "get_speech_timestamps", lambda *args: [{"start": 0, "end": 32000}])
    backend = FasterWhisperBackend(language="ko", short_model_path="sense", model_idle_seconds=60)
    recognizer = MagicMock()
    stream = recognizer.create_stream.return_value
    monkeypatch.setitem(backend.__dict__, "_short_recognizer", recognizer)
    large = MagicMock(side_effect=AssertionError("Unexpected large model load"))
    monkeypatch.setattr(backend, "_ensure_model", large)
    stream.result.text = text
    assert backend.transcribe_wake(b"clip", "이디스") == text
    stream.result.text = "지금 몇 시야?"
    assert backend.transcribe_wake(b"clip", "") == "지금 몇 시야?"
    large.assert_not_called()


def test_wake_verification_only_recovers_confident_bare_calls(monkeypatch):
    backend = FasterWhisperBackend()
    verifier = MagicMock()
    monkeypatch.setitem(backend.__dict__, "_wake_verifier", verifier)
    for word, text in (("아리아", "비스."), ("이디스", "자비스."), ("이디스", "디스플레이 켜")):
        assert backend._verify_short_call(None, text, word) == text
    verifier.transcribe.assert_not_called()
    for fragment in ("이.", "키스."):
        verifier.transcribe.return_value = ([MagicMock(text="이디스.", avg_logprob=-0.14)], None)
        assert backend._verify_short_call(None, fragment, "이디스") == fragment
        verifier.transcribe.return_value = ([MagicMock(text="이디스.", avg_logprob=-0.07)], None)
        assert backend._verify_short_call(None, fragment, "이디스") == "이디스."
    for heard, score, expected in (
        (" 이디스.", -0.07, "이디스."),
        ("이디스야", -0.08, "이디스."),
        ("이디스.", -0.82, "비스."),
        ("이디스, 음악 틀어", -0.02, "비스."),
        ("다른 이름", -0.01, "비스."),
    ):
        verifier.transcribe.return_value = ([MagicMock(text=heard, avg_logprob=score)], None)
        assert backend._verify_short_call(None, "비스.", "이디스") == expected
    verifier.transcribe.side_effect = RuntimeError("verifier is unavailable")
    assert backend._verify_short_call(None, "비스.", "이디스") == "비스."


def test_split_display_noun_is_not_a_wake_request():
    assert faster_whisper._wake_question("이 디스 플레 이를 켜 줘.", "이디스") is None
    assert faster_whisper._wake_question("이 디스, 지금 몇 시야?", "이디스") == "지금 몇 시야?"


def test_wake_verifier_never_downloads_or_uses_gpu(monkeypatch, tmp_path):
    loader = MagicMock()
    monkeypatch.setattr(faster_whisper, "WhisperModel", loader)
    assert FasterWhisperBackend(wake_verifier_path="small")._wake_verifier is None
    assert FasterWhisperBackend(wake_verifier_path=str(tmp_path))._wake_verifier is None
    loader.assert_not_called()
    (tmp_path / "model.bin").touch()
    backend = FasterWhisperBackend(wake_verifier_path=str(tmp_path))
    assert backend._wake_verifier is backend._wake_verifier
    loader.assert_called_once_with(str(tmp_path), device="cpu", compute_type="int8",
                                   cpu_threads=6, local_files_only=True)


def test_idle_unload_waits_for_all_users_and_health_does_not_reload(monkeypatch):
    backend = FasterWhisperBackend(model_idle_seconds=60)
    load = MagicMock()
    first_timer, second_timer, third_timer = MagicMock(), MagicMock(), MagicMock()
    schedule = MagicMock(side_effect=[first_timer, second_timer, third_timer])
    monkeypatch.setattr(faster_whisper, "WhisperModel", load)
    monkeypatch.setattr(faster_whisper, "Timer", schedule)

    with backend._use_model() as model:
        with backend._use_model() as other:
            assert other is model
        schedule.assert_not_called()
    assert schedule.call_args.args[0] == 60
    first_timer.start.assert_called_once()

    with backend._use_model():
        first_timer.cancel.assert_called_once()
        monkeypatch.setattr(faster_whisper, "current_thread", lambda: first_timer)
        backend._unload_if_idle()
        assert backend._model is model

    monkeypatch.setattr(faster_whisper, "current_thread", lambda: second_timer)
    backend._unload_if_idle()
    assert backend._model is None
    assert backend.health()
    load.assert_called_once()
    with backend._use_model():
        assert load.call_count == 2


def test_passive_wake_checks_cpu_before_loading_whisper(monkeypatch):
    audio_module = pytest.importorskip("faster_whisper.audio")
    vad_module = pytest.importorskip("faster_whisper.vad")
    import numpy as np

    backend = FasterWhisperBackend(
        language="ko", short_model_path="sense-voice", model_idle_seconds=60
    )
    samples = np.zeros(48000, dtype=np.float32)
    monkeypatch.setattr(audio_module, "decode_audio", lambda *args, **kwargs: samples)
    monkeypatch.setattr(
        vad_module, "get_speech_timestamps", lambda *args: [{"start": 800, "end": 40000}]
    )
    recognizer = MagicMock()
    monkeypatch.setattr(backend, "_short_recognizer", recognizer)
    stream = recognizer.create_stream.return_value
    load = MagicMock()
    monkeypatch.setattr(faster_whisper, "WhisperModel", load)
    monkeypatch.setattr(faster_whisper, "Timer", MagicMock())

    assert backend.health()
    stream.result.text = "옆에서 다른 대화를 하고 있어요."
    assert backend.transcribe_wake(b"audio", "자비스") == stream.result.text
    stream.result.text = "자비스야."
    assert backend.transcribe_wake(b"audio", "자비스") == stream.result.text
    load.assert_not_called()

    stream.result.text = "헤이 차비스, 일정 알려 줘."
    refined = "자비스, 오늘 회의 일정 알려 줘."
    load.return_value.transcribe.return_value = (
        iter([MagicMock(text=refined, start=0, end=3)]),
        MagicMock(language="ko", duration=3),
    )
    assert backend.transcribe_wake(b"audio", "자비스") == refined
    load.assert_called_once()


def test_faster_whisper_transcribe():
    """Transcribe returns a TranscriptionResult."""
    from openjarvis.speech._stubs import TranscriptionResult

    mock_model = MagicMock()
    mock_segment = MagicMock()
    mock_segment.text = " Hello world"
    mock_segment.start = 0.0
    mock_segment.end = 1.2
    mock_segment.avg_logprob = -0.3

    mock_info = MagicMock()
    mock_info.language = "en"
    mock_info.language_probability = 0.95
    mock_info.duration = 1.5

    mock_model.transcribe.return_value = ([mock_segment], mock_info)

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        from openjarvis.speech.faster_whisper import FasterWhisperBackend

        backend = FasterWhisperBackend(model_size="base", device="cpu")
        result = backend.transcribe(b"fake audio bytes")

        assert isinstance(result, TranscriptionResult)
        assert result.text == "Hello world"
        assert result.language == "en"
        assert result.duration_seconds == 1.5


@pytest.mark.parametrize(
    ("spans", "expected"),
    [
        ([], ""),
        ([{"start": 16000, "end": 24000}], "짧은 말"),
        ([{"start": 12000, "end": 36000}], "이어지는 문장"),
    ],
)
def test_korean_voice_routes_by_detected_speech_duration(monkeypatch, spans, expected):
    audio_module = pytest.importorskip("faster_whisper.audio")
    vad_module = pytest.importorskip("faster_whisper.vad")
    import numpy as np

    backend = FasterWhisperBackend(language="ko", short_model_path="sense-voice")
    samples = np.zeros(48000, dtype=np.float32)
    monkeypatch.setattr(audio_module, "decode_audio", lambda *args, **kwargs: samples)
    monkeypatch.setattr(vad_module, "get_speech_timestamps", lambda *args: spans)

    short = MagicMock()
    short.create_stream.return_value.result.text = "짧은 말"
    monkeypatch.setattr(backend, "_short_recognizer", short)
    long = MagicMock()
    long.transcribe.return_value = (
        [MagicMock(text=" 이어지는 문장", start=0, end=3)],
        MagicMock(language="ko", duration=3),
    )
    monkeypatch.setattr(backend, "_ensure_model", lambda: long)

    assert backend.transcribe(b"recording", language="ko").text == expected
    assert backend.transcribe_wake(b"wake clip", "자비스") == expected
    assert short.decode_stream.call_count == (2 if expected == "짧은 말" else 0)
    assert long.transcribe.call_count == (2 if expected == "이어지는 문장" else 0)
    if long.transcribe.called:
        assert long.transcribe.call_args_list[0].kwargs["initial_prompt"] is None
        assert long.transcribe.call_args_list[1].kwargs["initial_prompt"] == "자비스."


def test_korean_short_voice_ignores_the_pause_before_the_recorder_stops(monkeypatch):
    audio_module = pytest.importorskip("faster_whisper.audio")
    vad_module = pytest.importorskip("faster_whisper.vad")
    import numpy as np

    samples = np.zeros(34_000, dtype=np.float32)
    monkeypatch.setattr(audio_module, "decode_audio", lambda *args, **kwargs: samples)

    def voice_probabilities(audio):
        probabilities = np.zeros(len(audio) // 512)
        probabilities[5:21] = 0.95
        return probabilities

    monkeypatch.setattr(vad_module, "get_vad_model", lambda: voice_probabilities)
    short = MagicMock()
    short.create_stream.return_value.result.text = "다음."
    backend = FasterWhisperBackend(language="ko", short_model_path="sense-voice")
    monkeypatch.setitem(backend.__dict__, "_short_recognizer", short)
    long = MagicMock()
    monkeypatch.setattr(backend, "_ensure_model", long)

    assert backend.transcribe(b"recording").text == "다음."
    short.decode_stream.assert_called_once()
    long.assert_not_called()


@pytest.mark.parametrize(
    ("short_text", "whisper_text", "wake_word", "expected", "refines"),
    [
        ("너 이름 름이 뭐야?", "너 이름이 뭐야?", "", "너 이름이 뭐야?", True),
        ("아빠 빠르다.", "아빠가 빠르다.", "", "아빠 빠르다.", True),
        ("빨리 빨리 와.", "", "", "빨리 빨리 와.", False),
        ("너 이름 름이 뭐야?", "", "이디스", "너 이름 름이 뭐야?", False),
        ("이디스, 이름 름이 뭐야?", "이디스, 이름이 뭐야?", "이디스", "이디스, 이름이 뭐야?", True),
    ],
)
def test_short_korean_repeats_require_confirmation(
    monkeypatch, short_text, whisper_text, wake_word, expected, refines,
):
    audio_module = pytest.importorskip("faster_whisper.audio")
    vad_module = pytest.importorskip("faster_whisper.vad")
    import numpy as np

    backend = FasterWhisperBackend(
        language="ko", short_model_path="sense-voice", model_idle_seconds=60
    )
    samples = np.zeros(16_000, dtype=np.float32)
    monkeypatch.setattr(audio_module, "decode_audio", lambda *args, **kwargs: samples)
    monkeypatch.setattr(
        vad_module, "get_speech_timestamps", lambda *args: [{"start": 0, "end": 14_000}]
    )
    recognizer = MagicMock()
    recognizer.create_stream.return_value.result.text = short_text
    monkeypatch.setitem(backend.__dict__, "_short_recognizer", recognizer)
    whisper = MagicMock()
    whisper.transcribe.return_value = (
        [MagicMock(text=whisper_text, start=0, end=1)],
        MagicMock(language="ko", duration=1),
    )
    monkeypatch.setattr(backend, "_ensure_model", lambda: whisper)
    monkeypatch.setattr(faster_whisper, "Timer", MagicMock())

    if wake_word:
        text = backend.transcribe_wake(b"recording", wake_word)
    else:
        text = backend.transcribe(b"recording").text
    assert text == expected
    assert whisper.transcribe.call_count == int(refines)


def test_faster_whisper_transcribe_temp_file_reopenable_and_removed():
    """The temp file must be closed before the model reads it, and gone after.

    On Windows, an open NamedTemporaryFile holds an exclusive handle, so
    PyAV's reopen of the path inside model.transcribe() fails with EACCES
    unless the file is closed first. Opening the path inside the mocked
    transcribe reproduces that failure mode on Windows.
    """
    import os

    mock_info = MagicMock()
    mock_info.language = "en"
    mock_info.language_probability = 0.95
    mock_info.duration = 1.5

    seen = {}

    def fake_transcribe(path, **kwargs):
        seen["path"] = path
        with open(path, "rb") as fh:
            seen["content"] = fh.read()
        return iter(()), mock_info

    mock_model = MagicMock()
    mock_model.transcribe.side_effect = fake_transcribe

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        backend.transcribe(b"fake audio bytes")

    assert seen["content"] == b"fake audio bytes"
    assert not os.path.exists(seen["path"])


def test_faster_whisper_transcribe_removes_temp_file_on_error():
    """The temp file is cleaned up even when transcription fails."""
    import os

    seen = {}

    def fake_transcribe(path, **kwargs):
        seen["path"] = path
        raise RuntimeError("decode failed")

    mock_model = MagicMock()
    mock_model.transcribe.side_effect = fake_transcribe

    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        return_value=mock_model,
    ):
        backend = FasterWhisperBackend(model_size="base", device="cpu")
        with pytest.raises(RuntimeError, match="decode failed"):
            backend.transcribe(b"fake audio bytes")

    assert "path" in seen
    assert not os.path.exists(seen["path"])
    assert "decode failed" in (backend.last_error() or "")


def test_faster_whisper_falls_back_from_unsupported_float16():
    mock_model = MagicMock()

    with (
        patch(
            "openjarvis.speech.faster_whisper.WhisperModel",
            return_value=mock_model,
        ) as mock_whisper,
        patch(
            "openjarvis.speech.faster_whisper.ctranslate2",
            MagicMock(
                get_supported_compute_types=MagicMock(return_value={"float32", "int8"})
            ),
        ),
    ):
        backend = FasterWhisperBackend(
            model_size="base",
            device="cpu",
            compute_type="float16",
        )
        assert backend._ensure_model() is mock_model

    mock_whisper.assert_called_once_with("base", device="cpu", compute_type="int8")


def test_faster_whisper_missing_dependency_hint_uses_desktop_extra():
    with patch("openjarvis.speech.faster_whisper.WhisperModel", new=None):
        backend = FasterWhisperBackend()

        with pytest.raises(ImportError) as excinfo:
            backend._ensure_model()

    assert "uv sync --extra desktop" in str(excinfo.value)
    assert "uv sync --extra speech" not in str(excinfo.value)


def test_faster_whisper_health_no_model():
    """Health returns False before model is loaded."""
    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        new=None,
    ):
        backend = FasterWhisperBackend()
        assert backend.health() is False
        assert "uv sync --extra desktop" in (backend.last_error() or "")


def test_faster_whisper_health_captures_load_error():
    with patch(
        "openjarvis.speech.faster_whisper.WhisperModel",
        side_effect=RuntimeError("missing cublas64_12.dll"),
    ):
        backend = FasterWhisperBackend()
        assert backend.health() is False
        assert "missing cublas64_12.dll" in (backend.last_error() or "")


def test_faster_whisper_supported_formats():
    """Backend supports standard audio formats."""
    with patch("openjarvis.speech.faster_whisper.WhisperModel"):
        from openjarvis.speech.faster_whisper import FasterWhisperBackend

        backend = FasterWhisperBackend.__new__(FasterWhisperBackend)
        formats = backend.supported_formats()
        assert "wav" in formats
        assert "mp3" in formats
        assert "webm" in formats
