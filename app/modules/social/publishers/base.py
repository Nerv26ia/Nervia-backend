from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class PublishResult:
    """Normalized result from a network publish call."""

    external_post_id: Optional[str]
    raw: Dict[str, Any]
    http_status: Optional[int] = None
