"""One-time background warmup for a local desktop on a slower disk."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import httpx

from openjarvis.core.config import JarvisConfig
from openjarvis.engine.ollama import _default_num_ctx
from openjarvis.engine.ollama_game_mode import game_mode, is_local_ollama

logger = logging.getLogger(__name__)


def prepare_desktop(config: JarvisConfig, installed_model: str | None) -> None:
    """Warm the selected model once. No prompts, downloads or periodic keep-alives."""
    if config.speech.tts_backend == "qwen3_tts" and not game_mode.enabled:
        from openjarvis.speech.qwen3_tts import preload_sohee

        try:
            preload_sohee()
        except OSError as exc:
            logger.warning("Skipping Sohee import warmup: %s", type(exc).__name__)

    host = config.engine.ollama.host or os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434"
    if installed_model and is_local_ollama(host) and not game_mode.enabled:
        try:
            with httpx.Client(base_url=host, trust_env=False, timeout=90) as client:
                # Leave a busy runner (including another app's model) alone.
                running = client.get("/api/ps").raise_for_status().json()["models"]
                if not running and not game_mode.enabled:
                    client.post("/api/generate", json={
                        "model": installed_model,
                        "stream": False,
                        "keep_alive": "1m",
                        "options": {"num_ctx": _default_num_ctx(installed_model)},
                    }).raise_for_status()
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            logger.warning("Skipping local model warmup: %s", type(exc).__name__)

    # Read sequentially into the OS file cache. It can reclaim these pages
    # under memory pressure. No GPU speech model is allocated while listening.
    if config.speech.backend != "faster-whisper":
        return
    buffer = bytearray(2 * 1024 * 1024)
    for directory in (config.speech.wake_verifier_path, config.speech.model):
        path = Path(directory) / "model.bin"
        if not path.is_absolute() or not path.is_file():
            continue
        try:
            with path.open("rb", buffering=0) as source:
                while source.readinto(buffer):
                    if game_mode.enabled:
                        return
        except OSError as exc:
            logger.warning("Skipping local speech cache warmup: %s", type(exc).__name__)
