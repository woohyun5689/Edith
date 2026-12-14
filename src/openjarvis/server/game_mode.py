"""Local desktop controls for the Ollama game profile."""

import logging
import os

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from openjarvis.engine.ollama_game_mode import game_mode, is_local_ollama
from openjarvis.server.chat_local_tools import trusted_desktop_request
from openjarvis.server.routes import _engine_key_for_model

router = APIRouter(prefix="/v1/desktop/game-mode")
logger = logging.getLogger(__name__)


class GameModeUpdate(BaseModel):
    enabled: bool


def _settings(request: Request) -> tuple[str, str, bool]:
    if not trusted_desktop_request(request):
        raise HTTPException(403, "게임 모드는 로컬 이디스에서만 사용할 수 있어요.")
    state = request.app.state
    config = getattr(getattr(state.config, "engine", None), "ollama", None)
    host = getattr(config, "host", "") or os.environ.get("OLLAMA_HOST") or "http://localhost:11434"
    model = state.model or ""
    available = bool(model and is_local_ollama(host) and _engine_key_for_model(state.engine, model) == "ollama")
    return host, model, available


@router.get("")
def get_game_mode(request: Request):
    _, _, available = _settings(request)
    return {"enabled": game_mode.enabled, "available": available}


@router.put("")
def update_game_mode(body: GameModeUpdate, request: Request):
    host, model, available = _settings(request)
    if body.enabled and not available:
        raise HTTPException(409, "게임 모드를 켜려면 로컬 Ollama 모델이 필요해요.")
    try:
        game_mode.set_enabled(body.enabled, host=host, model=model)
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Game mode activation failed: %s", exc)
        raise HTTPException(503, "CPU에서 이디스 모델을 시작하지 못했어요.") from exc
    return {"enabled": game_mode.enabled, "available": available}
