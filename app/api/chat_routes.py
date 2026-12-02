"""Chat-Endpunkt für den KI-Assistenten."""

import logging
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.basic_auth import verify_basic_auth
from app.config import settings
from app.services.chat_service import ask_kicagem_assistant

logger = logging.getLogger("app")
router = APIRouter(prefix=settings.API_PREFIX, tags=["AI Assistant"])


class ChatRequest(BaseModel):
    messages: List[Dict[str, Any]]


class ChatResponse(BaseModel):
    reply: str


@router.post("/chat", response_model=ChatResponse)
async def chat_with_data(
    payload: ChatRequest,
    _user: str = Depends(verify_basic_auth),
):
    """Beantwortet Fragen zu Raumklima, Wetter, Berichten und Prognosen via Ollama."""
    try:
        answer = await ask_kicagem_assistant(payload.messages)
        return ChatResponse(reply=answer)
    except Exception as exc:
        logger.exception("Fehler im /api/chat Endpunkt")
        raise HTTPException(
            status_code=502,
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc