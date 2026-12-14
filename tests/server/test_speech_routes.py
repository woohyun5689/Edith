"""Tests for speech API endpoints."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

fastapi = pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402

from openjarvis.speech._stubs import TranscriptionResult  # noqa: E402


@pytest.fixture
def mock_speech_backend():
    backend = MagicMock()
    backend.backend_id = "mock"
    backend.health.return_value = True
    backend.transcribe.return_value = TranscriptionResult(
        text="Hello world",
        language="en",
        confidence=0.95,
        duration_seconds=1.5,
        segments=[],
    )
    return backend


@pytest.fixture
def app_with_speech(mock_speech_backend):
    from fastapi import FastAPI

    from openjarvis.server.api_routes import speech_router

    app = FastAPI()
    app.state.speech_backend = mock_speech_backend
    app.include_router(speech_router)
    return app


@pytest.fixture
def client(app_with_speech):
    return TestClient(app_with_speech)


def test_transcribe_endpoint(client, mock_speech_backend):
    response = client.post(
        "/v1/speech/transcribe",
        files={"file": ("test.wav", b"fake audio data", "audio/wav")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["text"] == "Hello world"
    assert data["language"] == "en"
    assert data["confidence"] == 0.95
    assert data["duration_seconds"] == 1.5


def test_transcribe_endpoint_offloads_backend_work(client, mock_speech_backend):
    expected = TranscriptionResult(
        text="Offloaded",
        language="en",
        confidence=0.9,
        duration_seconds=1.0,
        segments=[],
    )

    with patch(
        "openjarvis.server.api_routes.asyncio.to_thread",
        new_callable=AsyncMock,
    ) as mock_to_thread:
        mock_to_thread.return_value = expected
        response = client.post(
            "/v1/speech/transcribe",
            files={"file": ("test.wav", b"fake audio data", "audio/wav")},
        )

    assert response.status_code == 200
    mock_to_thread.assert_awaited_once()
    args, kwargs = mock_to_thread.await_args
    assert args == (mock_speech_backend.transcribe, b"fake audio data")
    assert kwargs == {"format": "wav", "language": None}
    assert response.json()["text"] == "Offloaded"


def test_transcribe_endpoint_surfaces_backend_error(client, mock_speech_backend):
    mock_speech_backend.transcribe.side_effect = RuntimeError("missing cublas64_12.dll")

    response = client.post(
        "/v1/speech/transcribe",
        files={"file": ("test.wav", b"fake audio data", "audio/wav")},
    )

    assert response.status_code == 500
    assert "missing cublas64_12.dll" in response.json()["detail"]


def test_transcribe_no_file(client):
    response = client.post("/v1/speech/transcribe")
    assert response.status_code == 400 or response.status_code == 422


def test_wake_clip_requires_local_backend(client, mock_speech_backend):
    assert client.post("/v1/speech/wake-transcribe").status_code == 409
    mock_speech_backend.transcribe.assert_not_called()
    mock_speech_backend.transcribe_wake.assert_not_called()


def test_wake_clip_uses_local_vocabulary_hint(client, mock_speech_backend):
    mock_speech_backend.backend_id = "faster-whisper"
    mock_speech_backend.transcribe_wake.return_value = "자비스"
    audio = b"RIFF\x00\x00\x00\x00WAVE"
    response = client.post(
        "/v1/speech/wake-transcribe",
        files={"file": ("wake.wav", audio, "audio/wav")},
        data={"wake_word": "자비스"},
    )
    assert response.json() == {"text": "자비스"}
    mock_speech_backend.transcribe_wake.assert_called_once_with(audio, "자비스")
    assert client.get("/v1/speech/health").json()["wake_word_available"]


def test_health_endpoint(client):
    response = client.get("/v1/speech/health")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert data["backend"] == "mock"


def test_health_endpoint_includes_unavailable_reason(client, mock_speech_backend):
    mock_speech_backend.health.return_value = False
    mock_speech_backend.last_error.return_value = (
        "Install with: uv sync --extra desktop"
    )

    response = client.get("/v1/speech/health")

    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False
    assert data["reason"] == "Install with: uv sync --extra desktop"


def test_health_no_backend():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.server.api_routes import speech_router

    app = FastAPI()
    app.state.speech_backend = None
    app.include_router(speech_router)
    client = TestClient(app)

    response = client.get("/v1/speech/health")
    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False


# ---------------------------------------------------------------------------
# Text-to-speech
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_tts_backend():
    from openjarvis.speech.tts import TTSResult

    backend = MagicMock()
    backend.backend_id = "mock_tts"
    backend.health.return_value = True
    backend.synthesize.return_value = TTSResult(
        audio=b"RIFFfake-wav-bytes",
        format="wav",
        duration_seconds=1.25,
        voice_id="mock-voice",
        sample_rate=22050,
    )
    return backend


def _tts_app(backend, *, config=None):
    from fastapi import FastAPI

    from openjarvis.server.api_routes import speech_router

    app = FastAPI()
    app.include_router(speech_router)
    # Pre-resolve so the route does not go through backend discovery.
    app.state.tts_backend = backend
    app.state.tts_resolved = True
    app.state.config = config
    return TestClient(app)


def _unresolved_tts_app():
    from fastapi import FastAPI

    from openjarvis.server.api_routes import speech_router

    app = FastAPI()
    app.include_router(speech_router)
    app.state.config = SimpleNamespace(
        speech=SimpleNamespace(
            tts_backend="kokoro", voice_id="bm_george", voice_speed=1.0
        )
    )
    return app


def test_synthesize_returns_wav(mock_tts_backend):
    client = _tts_app(mock_tts_backend)

    response = client.post("/v1/speech/synthesize", json={"text": "Hallo Welt"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["x-sample-rate"] == "22050"
    assert response.headers["x-voice-id"] == "mock-voice"
    assert response.content == b"RIFFfake-wav-bytes"
    assert mock_tts_backend.synthesize.call_args.kwargs["output_format"] == "wav"


def test_elevenlabs_uses_selected_voice_after_key_save_and_windows_voice_after_removal(
    monkeypatch, mock_tts_backend,
):
    from openjarvis.server.routes import router
    from openjarvis.speech import _tts_discovery, elevenlabs_tts

    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    mock_tts_backend.backend_id = "windows_sapi"

    def discover(preferred, *, fallback_order):
        assert preferred == "elevenlabs" and fallback_order == ("windows_sapi",)
        cloud = elevenlabs_tts.ElevenLabsTTSBackend()
        return cloud if cloud.health() else mock_tts_backend

    monkeypatch.setattr(_tts_discovery, "get_tts_backend", discover)
    synth = MagicMock(return_value=bytes(480))
    monkeypatch.setattr(elevenlabs_tts, "_elevenlabs_synthesize", synth)
    app = _unresolved_tts_app()
    app.include_router(router)
    app.state.config.speech = SimpleNamespace(
        tts_backend="elevenlabs", voice_id="library-voice", voice_name="Example",
        voice_speed=1.0, windows_fallback_voice_id="windows-voice",
    )
    client = TestClient(app)
    health = "/v1/speech/tts/health"
    reload = "/v1/cloud/reload"
    before = client.get(health).json()
    assert before["preferred_voice_id"] == "library-voice"
    assert before["voice_id"] == "windows-voice" and before["needs_api_key"]
    assert client.post(reload, json={"keys": {"ELEVENLABS_API_KEY": "test-key"}}).is_success
    after = client.get(health).json()
    assert after["backend"] == "elevenlabs" and not after["needs_api_key"]
    response = client.post("/v1/speech/synthesize", json={"text": "안녕하세요."})
    assert response.is_success and response.headers["x-voice-id"] == "library-voice"
    assert synth.call_args.kwargs["voice_id"] == "library-voice"
    assert client.post(reload, json={"keys": {"ELEVENLABS_API_KEY": ""}}).is_success
    assert client.get(health).json()["voice_id"] == "windows-voice"


def test_payment_failure_uses_local_voice_until_key_reload(monkeypatch, mock_tts_backend):
    from openjarvis.server.routes import router
    from openjarvis.speech._tts_discovery import get_tts_backend
    from openjarvis.speech.elevenlabs_tts import ElevenLabsHTTPError

    monkeypatch.setenv("ELEVENLABS_API_KEY", "test-key")
    config = SimpleNamespace(speech=SimpleNamespace(
        tts_backend="elevenlabs", voice_id="library", voice_speed=1.0,
        windows_fallback_voice_id="local-voice",
    ))
    cloud = MagicMock(backend_id="elevenlabs")
    cloud.synthesize.side_effect = ElevenLabsHTTPError(402)
    mock_tts_backend.backend_id = "windows_sapi"
    mock_tts_backend.synthesize.return_value.voice_id = "local-voice"
    client = _tts_app(cloud, config=config)
    client.app.include_router(router)
    endpoint = "/v1/speech/synthesize"
    lookup = "openjarvis.speech._tts_discovery.get_tts_backend"
    with patch(lookup, autospec=get_tts_backend, return_value=mock_tts_backend) as discover:
        for _ in range(2):
            response = client.post(endpoint, json={"text": "안녕하세요.", "speed": 1.1})
            assert response.is_success and response.headers["x-voice-id"] == "local-voice"
        discover.assert_called_once_with("windows_sapi", fallback_order=())
        cloud.synthesize.assert_called_once()
        assert mock_tts_backend.synthesize.call_args.kwargs["speed"] == 1.1
        health = client.get("/v1/speech/tts/health").json()
        assert health["backend"] == "windows_sapi" and not health["needs_api_key"]
        assert health["preferred_voice_id"] == "library" and health["fallback_reason"] == "payment_required"
        explicit = client.post(endpoint, json={"text": "Hello", "voice_id": "another-cloud-voice"})
        assert explicit.status_code == 502
    with patch(lookup, return_value=cloud):
        assert client.post("/v1/cloud/reload", json={"keys": {"ELEVENLABS_API_KEY": "new-test-key"}}).is_success
        refreshed = client.get("/v1/speech/tts/health").json()
        assert refreshed["backend"] == "elevenlabs" and "fallback_reason" not in refreshed


def test_synthesize_honours_request_overrides(mock_tts_backend):
    client = _tts_app(mock_tts_backend)

    client.post(
        "/v1/speech/synthesize",
        json={"text": "Hallo", "voice_id": "de_DE-thorsten-medium", "speed": 1.5},
    )

    kwargs = mock_tts_backend.synthesize.call_args.kwargs
    assert kwargs["voice_id"] == "de_DE-thorsten-medium"
    assert kwargs["speed"] == 1.5


def test_synthesize_rejects_empty_text(mock_tts_backend):
    client = _tts_app(mock_tts_backend)

    response = client.post("/v1/speech/synthesize", json={"text": "   "})

    assert response.status_code == 400
    mock_tts_backend.synthesize.assert_not_called()


def test_synthesize_rejects_oversized_text(mock_tts_backend):
    from openjarvis.server.api_routes import _MAX_TTS_CHARS

    client = _tts_app(mock_tts_backend)

    response = client.post(
        "/v1/speech/synthesize", json={"text": "a" * (_MAX_TTS_CHARS + 1)}
    )

    assert response.status_code == 413
    mock_tts_backend.synthesize.assert_not_called()


def test_synthesize_without_backend_returns_501():
    client = _tts_app(None)

    response = client.post("/v1/speech/synthesize", json={"text": "Hallo"})

    assert response.status_code == 501


def test_synthesize_surfaces_backend_failure(mock_tts_backend):
    mock_tts_backend.synthesize.side_effect = RuntimeError("voice model missing")
    client = _tts_app(mock_tts_backend)

    response = client.post("/v1/speech/synthesize", json={"text": "Hallo"})

    assert response.status_code == 500
    assert response.json()["detail"] == "Speech synthesis failed"


def test_synthesize_offloads_backend_work(mock_tts_backend):
    from openjarvis.speech.tts import TTSResult

    client = _tts_app(mock_tts_backend)
    expected = TTSResult(audio=b"RIFFoffloaded", format="wav", sample_rate=22050)

    with patch(
        "openjarvis.server.api_routes.asyncio.to_thread",
        new_callable=AsyncMock,
        return_value=expected,
    ) as to_thread:
        response = client.post("/v1/speech/synthesize", json={"text": "Hallo"})

    assert response.content == b"RIFFoffloaded"
    to_thread.assert_awaited_once()


def test_tts_health_reports_backend(mock_tts_backend):
    client = _tts_app(mock_tts_backend)

    data = client.get("/v1/speech/tts/health").json()

    assert data["available"] is True
    assert data["backend"] == "mock_tts"


def test_local_sohee_reports_the_same_voice_as_the_wav(mock_tts_backend):
    mock_tts_backend.backend_id = "qwen3_tts"
    mock_tts_backend.synthesize.return_value.voice_id = "Sohee"
    cfg = SimpleNamespace(speech=SimpleNamespace(
        tts_backend="qwen3_tts", voice_id="Sohee", voice_speed=1.0, tts_local_only=True,
    ))
    client = _tts_app(mock_tts_backend, config=cfg)
    status = client.get("/v1/speech/tts/health").json()
    assert status["backend"] == "qwen3_tts"
    assert status["preferred_voice_name"] == "소희"
    data = client.post("/v1/speech/synthesize", json={"text": "네, 듣고 있어요."})
    assert data.headers["x-voice-id"] == status["voice_id"] == "Sohee"
    assert mock_tts_backend.synthesize.call_args.kwargs["voice_id"] == "Sohee"
    missing = _tts_app(None, config=cfg).get("/v1/speech/tts/health").json()
    assert not missing["available"] and missing["preferred_backend"] == "qwen3_tts"


def test_tts_health_without_backend():
    client = _tts_app(None)

    data = client.get("/v1/speech/tts/health").json()

    assert data["available"] is False
    assert "reason" in data


def test_tts_health_retries_after_unavailable(mock_tts_backend):
    app = _unresolved_tts_app()
    client = TestClient(app)

    with patch(
        "openjarvis.speech._tts_discovery.get_tts_backend",
        side_effect=[None, mock_tts_backend],
    ) as discover:
        assert client.get("/v1/speech/tts/health").json()["available"] is False
        assert client.get("/v1/speech/tts/health").json()["available"] is True
        assert client.get("/v1/speech/tts/health").json()["available"] is True

    assert discover.call_count == 2


@pytest.mark.asyncio
async def test_concurrent_tts_health_requests_share_resolution(mock_tts_backend):
    app = _unresolved_tts_app()

    def discover(_preferred):
        time.sleep(0.05)
        return mock_tts_backend

    with patch(
        "openjarvis.speech._tts_discovery.get_tts_backend", side_effect=discover
    ) as mock_discover:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            responses = await asyncio.gather(
                *(client.get("/v1/speech/tts/health") for _ in range(3))
            )

    assert all(response.json()["available"] is True for response in responses)
    mock_discover.assert_called_once_with("kokoro")


@pytest.mark.asyncio
async def test_concurrent_unavailable_probes_share_attempt_then_retry(mock_tts_backend):
    app = _unresolved_tts_app()
    attempts = 0

    def discover(_preferred):
        nonlocal attempts
        attempts += 1
        time.sleep(0.05)
        return None if attempts == 1 else mock_tts_backend

    with patch(
        "openjarvis.speech._tts_discovery.get_tts_backend", side_effect=discover
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            responses = await asyncio.gather(
                *(client.get("/v1/speech/tts/health") for _ in range(3))
            )
            assert all(response.json()["available"] is False for response in responses)
            assert attempts == 1
            assert (await client.get("/v1/speech/tts/health")).json()["available"]

    assert attempts == 2


def test_invalid_synthesis_does_not_load_tts_backend():
    client = TestClient(_unresolved_tts_app())

    with patch("openjarvis.speech._tts_discovery.get_tts_backend") as discover:
        response = client.post("/v1/speech/synthesize", json={"text": "  "})

    assert response.status_code == 400
    discover.assert_not_called()


def test_voice_id_not_reused_across_backends(mock_tts_backend):
    """A configured voice belongs to its backend; a fallback uses its own."""
    from types import SimpleNamespace

    config = SimpleNamespace(
        speech=SimpleNamespace(
            tts_backend="kokoro", voice_id="bm_george", voice_speed=1.0
        )
    )
    client = _tts_app(mock_tts_backend, config=config)

    client.post("/v1/speech/synthesize", json={"text": "Hallo"})

    # Backend is mock_tts, not the configured kokoro, so bm_george must not leak.
    assert mock_tts_backend.synthesize.call_args.kwargs["voice_id"] != "bm_george"
