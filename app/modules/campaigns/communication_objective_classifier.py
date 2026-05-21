"""
Client-facing communication objective for a post (used for image briefs and reporting).

Derived automatically from planner ``content_objective`` plus light text heuristics.
Does not replace ``content_objective`` (planner slot taxonomy); complements it for creative alignment.
"""

from __future__ import annotations

import re
from typing import Optional

# Canonical values stored on ``Post.communication_objective``
COMMUNICATION_OBJECTIVE_BRAND_AWARENESS = "brand_awareness"
COMMUNICATION_OBJECTIVE_BRAND_EDUCATION = "brand_education"
COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS = "what_the_brand_offers"
COMMUNICATION_OBJECTIVE_SERVICE_PROMOTION = "service_promotion"
COMMUNICATION_OBJECTIVE_PRODUCT_PROMOTION = "product_promotion"

ALLOWED_COMMUNICATION_OBJECTIVES = frozenset(
    {
        COMMUNICATION_OBJECTIVE_BRAND_AWARENESS,
        COMMUNICATION_OBJECTIVE_BRAND_EDUCATION,
        COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS,
        COMMUNICATION_OBJECTIVE_SERVICE_PROMOTION,
        COMMUNICATION_OBJECTIVE_PRODUCT_PROMOTION,
    }
)

_SERVICE_LEXICON = re.compile(
    r"\b("
    r"service|services|servicio|servicios|consulting|consultoría|consultoria|"
    r"support|soporte|booking|book|agenda|appointment|cita|subscription|suscripción|"
    r"implementation|implementación|onboarding|mantenimiento|maintenance|warranty|garantía|"
    r"help\s+desk|helpdesk|sla|managed\s+service"
    r")\b",
    re.IGNORECASE,
)

_GOAL_TAG_AWARENESS = re.compile(r"awareness|notoriedad|visibilidad", re.IGNORECASE)
_GOAL_TAG_SALES = re.compile(r"sales|ventas|conversion|conversión|leads?", re.IGNORECASE)


def _norm(s: Optional[str]) -> str:
    return str(s or "").strip().lower().replace(" ", "_").replace("-", "_")


def classify_communication_objective(
    *,
    content_objective: Optional[str],
    title: Optional[str],
    content: Optional[str],
    campaign_goal_tag: Optional[str] = None,
) -> str:
    """
    Return one of ALLOWED_COMMUNICATION_OBJECTIVES.

    Uses existing planner objective first; disambiguates product vs service for
    ``product_promotion`` slots using title+body; falls back to ``campaign_goal_tag`` hints.
    """
    co = _norm(content_objective)
    blob = f"{title or ''}\n{content or ''}"
    tag = _norm(campaign_goal_tag)

    if co in ("education",):
        return COMMUNICATION_OBJECTIVE_BRAND_EDUCATION
    if co in ("lead_generation",):
        return COMMUNICATION_OBJECTIVE_BRAND_AWARENESS
    if co in ("brand_authority",):
        return COMMUNICATION_OBJECTIVE_BRAND_EDUCATION
    if co in ("positioning",):
        return COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS
    if co in ("conversion",):
        return COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS

    if co in ("product_promotion",):
        if _SERVICE_LEXICON.search(blob):
            return COMMUNICATION_OBJECTIVE_SERVICE_PROMOTION
        return COMMUNICATION_OBJECTIVE_PRODUCT_PROMOTION

    # Unknown / empty planner objective: soft signals
    if not co and _GOAL_TAG_AWARENESS.search(tag):
        return COMMUNICATION_OBJECTIVE_BRAND_AWARENESS
    if not co and _GOAL_TAG_SALES.search(tag):
        return COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS

    if not co and _SERVICE_LEXICON.search(blob):
        return COMMUNICATION_OBJECTIVE_SERVICE_PROMOTION

    # Safe default aligned with generic educational social copy
    if co in ALLOWED_COMMUNICATION_OBJECTIVES:
        return co
    return COMMUNICATION_OBJECTIVE_BRAND_EDUCATION
