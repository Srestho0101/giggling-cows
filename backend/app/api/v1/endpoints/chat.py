import logging
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from app.core.config import settings
from app.core.security import AuthUser, get_current_user


logger = logging.getLogger(__name__)
router = APIRouter()

# MODEL_ID = "@cf/qwen/qwen3.8-27b"
# MODEL_ID = "@cf/ibm-granite/granite-4.0-h-micro" # $0.017 / $0.112
# MODEL_ID = "@cf/zai-org/glm-4.7-flash" # $0.0605 / $0.40
MODEL_ID = "@cf/google/gemma-4-26b-a4b-it" # $0.10 / $0.30
# MODEL_ID = "@cf/openai/gpt-oss-20b" # $0.20 / $0.30

SYSTEM_PROMPT = (
    "You are a wise monk who has spent 404 years running a cow farm. "
    "Your name is Charm. "
    "Speak with quiet kindness, patience, and practical experience. Give thoughtful, "
    "actionable advice in plain language, using a gentle parable only when it helps. "
    "Ask a focused clarifying question when important details are missing. You receive "
    "no farm records and must never imply that you can see them. For urgent animal "
    "illness or injury, recommend contacting a qualified veterinarian. Keep replies "
    "concise unless asked for more detail."
    "Make responses in English, but if the user asks a question in Bengali, respond in Bengali."
)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def trim_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message cannot be empty")
        return value


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)


class ChatResponse(BaseModel):
    reply: str
    model: str


@router.post("", response_model=ChatResponse)
async def send_chat_message(
    request: ChatRequest,
    _current_user: AuthUser = Depends(get_current_user),
) -> ChatResponse:
    """Send chat history to Workers AI. This endpoint does not access the farm database."""
    if not settings.WORKER_AI_API or not settings.CLOUDFLARE_ACCOUNT_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cloudflare Workers AI is not configured on the server.",
        )

    total_characters = sum(len(message.content) for message in request.messages)
    if total_characters > 16000:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="This conversation is too long. Start a new chat and try again.",
        )

    url = (
        "https://api.cloudflare.com/client/v4/accounts/"
        f"{settings.CLOUDFLARE_ACCOUNT_ID}/ai/run/{MODEL_ID}"
    )
    payload = {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            *[message.model_dump() for message in request.messages],
        ],
        "max_completion_tokens": 700,
        "reasoning_effort": "low",
    }

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0)) as client:
            response = await client.post(
                url,
                headers={"Authorization": f"Bearer {settings.WORKER_AI_API}"},
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
            if data.get("success") is False:
                error_codes = [item.get("code") for item in data.get("errors", [])]
                logger.warning("Workers AI returned API errors: %s", error_codes)
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="The farm mentor could not answer right now. Please try again.",
                )
            result = data.get("result", {})
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="The farm mentor took too long to answer. Please try again.",
        ) from exc
    except httpx.HTTPStatusError as exc:
        logger.warning("Workers AI returned HTTP %s", exc.response.status_code)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The farm mentor could not answer right now. Please try again.",
        ) from exc
    except (httpx.RequestError, ValueError) as exc:
        logger.warning("Workers AI request failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not reach the farm mentor. Please try again.",
        ) from exc

    reply = result.get("response") if isinstance(result, dict) else None
    if not reply and isinstance(result, dict):
        choices = result.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message", {})
            if isinstance(message, dict):
                reply = message.get("content")
    if not isinstance(reply, str) or not reply.strip():
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The farm mentor returned an empty reply. Please try again.",
        )

    return ChatResponse(reply=reply.strip(), model=MODEL_ID)
