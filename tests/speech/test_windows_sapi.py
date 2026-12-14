"""Check Heami's pacing without using speakers or requiring an installed voice."""

import io
import wave

import pytest

pytest.importorskip("win32com.client")
from openjarvis.speech import windows_sapi as sapi  # noqa: E402


def silence(ms):
    return bytes(2 * (sapi._SAMPLE_RATE * ms // 1000))


def test_only_long_zero_runs_are_shortened():
    # The ends of these low-level samples abut the silence on odd byte offsets.
    sound = b"\x00\x04\x01\x00" * 40
    quiet = b"\x01\x00" * 8000
    voice = sound + silence(80) + sound + quiet
    pcm = voice + silence(330) + sound + silence(720) + sound + silence(705)
    assert sapi._shorten_heami_pauses(pcm) == (
        voice + silence(85) + sound + silence(240) + sound + silence(100)
    )


@pytest.mark.parametrize("heami", [True, False])
def test_selected_voice_controls_pacing_and_wav_duration(monkeypatch, heami):
    selected = "TTS_MS_KO-KR_HEAMI_11.0" if heami else "OTHER"
    sound = b"\x01\x02" * 2205
    monkeypatch.setattr(sapi, "_render_pcm", lambda *_: (selected, sound + silence(700)))
    result = sapi.WindowsSapiBackend().synthesize("네, 듣고 있어요.")
    with wave.open(io.BytesIO(result.audio)) as stream:
        frames = stream.getnframes()
        assert stream.readframes(frames) == sound + silence(100 if heami else 700)
        assert result.duration_seconds == frames / stream.getframerate()
    assert result.voice_id == selected
