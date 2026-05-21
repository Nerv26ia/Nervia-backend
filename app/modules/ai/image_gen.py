"""OpenAI Images API for campaign post visuals (Milestone 4)."""

from __future__ import annotations

import base64
import logging
from typing import Any, Dict

import requests

from app.config import settings

logger = logging.getLogger(__name__)

_TIMEOUT = (10.0, 600.0)


class AiImageGenerationError(Exception):
    """Configuration or provider failure for image generation."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def generate_image_bytes(*, prompt: str, size: str = "1024x1024") -> tuple[bytes, str]:
    """
    Returns (image_bytes, mime_type). Prefers PNG from b64_json when available.
    """
    key = (settings.AI_API_KEY or "").strip()
    if not key:
        raise AiImageGenerationError("AI_API_KEY is not configured; cannot generate images")

    model = (getattr(settings, "OPENAI_IMAGE_MODEL", None) or "gpt-image-1-mini").strip()
    logger.info("OPENAI_IMAGE_MODEL=%s", model)
    url = f"{(settings.AI_API_URL or 'https://api.openai.com/v1').rstrip('/')}/images/generations"
    body: Dict[str, Any] = {
        "model": model,
        "prompt": prompt[:4000],
        "n": 1,
        "size": size,
    }

    r = requests.post(
        url,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=body,
        timeout=_TIMEOUT,
    )
    if r.status_code != 200:
        raise AiImageGenerationError(
            f"OpenAI images error: {r.text[:600]}",
            status_code=r.status_code,
        )
    data = r.json() if r.content else {}
    items = data.get("data")
    if not isinstance(items, list) or not items:
        raise AiImageGenerationError("OpenAI images response missing data[]")

    first = items[0]
    if not isinstance(first, dict):
        raise AiImageGenerationError("OpenAI images response malformed")

    b64 = first.get("b64_json")
    if isinstance(b64, str) and b64.strip():
        raw = base64.b64decode(b64)
        return raw, "image/png"

    img_url = first.get("url")
    if isinstance(img_url, str) and img_url.strip():
        gr = requests.get(img_url.strip(), timeout=_TIMEOUT)
        if gr.status_code != 200 or not gr.content:
            raise AiImageGenerationError("Could not download generated image URL")
        ct = (gr.headers.get("Content-Type") or "image/png").split(";")[0].strip().lower()
        return gr.content, ct if ct.startswith("image/") else "image/png"

    raise AiImageGenerationError("OpenAI images response had no b64_json or url")
