"""CPU-only Ollama profile and bounded conversation history for game mode."""

from __future__ import annotations

import json
import threading
from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

import httpx

from openjarvis.core.types import Message, Role
from openjarvis.engine._base import estimate_prompt_tokens

GAME_CONTEXT_LENGTH = 8192
GAME_CPU_THREADS = 6
GAME_HISTORY_CHARS = 320


def is_local_ollama(host: str) -> bool:
    url = urlsplit(host)
    return url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}


def _short_history(messages: Sequence[Message]) -> Sequence[Message]:
    """Keep instructions, the previous exchange, and the entire active turn."""
    user_turns = [index for index, message in enumerate(messages) if message.role == Role.USER]
    if len(user_turns) < 2:
        return messages

    previous, current = user_turns[-2:]
    instructions = [message for message in messages[:current] if message.role == Role.SYSTEM]
    old_user = replace(messages[previous], content=messages[previous].text[:GAME_HISTORY_CHARS], images=None)
    old_answer = next(
        (message for message in reversed(messages[previous + 1 : current])
         if message.role == Role.ASSISTANT and message.text and not message.tool_calls),
        None,
    )
    history = [old_user]
    if old_answer is not None:
        history.append(replace(old_answer, content=old_answer.text[:GAME_HISTORY_CHARS], images=None))
    return [*instructions, *history, *messages[current:]]


class OllamaGameMode:
    """Apply the profile to local Ollama without changing game or driver settings."""

    def __init__(self) -> None:
        self.enabled = False
        self._lock = threading.Lock()

    def applies_to(self, host: str) -> bool:
        return self.enabled and is_local_ollama(host)

    def cpu_options(self, host: str) -> dict[str, int]:
        return {"num_gpu": 0, "num_thread": GAME_CPU_THREADS} if self.applies_to(host) else {}

    def set_enabled(self, enabled: bool, *, host: str, model: str) -> None:
        with self._lock:
            if enabled == self.enabled:
                return
            if not enabled:
                self.enabled = False
                return

            # Apply CPU placement before warming so simultaneous chats use the same runner.
            self.enabled = True
            try:
                with httpx.Client(base_url=host, trust_env=False, timeout=30) as client:
                    client.post(
                        "/api/generate",
                        json={
                            "model": model,
                            "options": {
                                "num_gpu": 0,
                                "num_thread": GAME_CPU_THREADS,
                                "num_ctx": GAME_CONTEXT_LENGTH,
                            },
                        },
                    ).raise_for_status()
                    models = client.get("/api/ps").raise_for_status().json()["models"]
                if ":" not in model.rsplit("/", 1)[-1]:
                    model += ":latest"
                if not any(
                    entry["name"].casefold() == model.casefold() and entry.get("size_vram") == 0
                    for entry in models
                ):
                    raise RuntimeError("Ollama did not load the model on CPU.")
            except Exception:
                self.enabled = False
                raise

    def prepare(
        self, host: str, messages: Sequence[Message], options: dict[str, Any]
    ) -> tuple[Sequence[Message], dict[str, Any]]:
        cpu_options = self.cpu_options(host)
        if not cpu_options:
            return messages, options

        messages = _short_history(messages)
        options = {**options, **cpu_options}
        options.setdefault("think", False)
        tool_chars = len(json.dumps(options.get("tools") or [], ensure_ascii=False))
        estimated_size = 2 * estimate_prompt_tokens(messages) + tool_chars // 2
        # Keep the usual context size for a long current request, images, or a large toolkit.
        if estimated_size <= GAME_CONTEXT_LENGTH - 768 and not any(m.images for m in messages):
            options["num_ctx"] = min(int(options.get("num_ctx") or GAME_CONTEXT_LENGTH), GAME_CONTEXT_LENGTH)
        return messages, options


game_mode = OllamaGameMode()
