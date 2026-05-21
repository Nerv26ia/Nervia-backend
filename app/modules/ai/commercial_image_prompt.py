"""
Default prompts for OpenAI Images when the user did not supply an override.

Builds a single English commercial-photography brief from post + campaign + plan context.
Does not call LLMs and does not touch post captions.
"""

from __future__ import annotations

import re
from typing import Dict, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.modules.campaigns.models import Campaign, MonthlyPlan, Post

# OpenAI images cap in image_gen is 4000; stay safely under.
_MAX_PROMPT_CHARS = 3900

_OBJECTIVE_VISUAL_HINTS: Dict[str, str] = {
    "lead_generation": "aspirational lifestyle photography, relatable hero subject, inviting and trustworthy mood",
    "education": "clean editorial look, approachable expert tone, clear focal subject, modern and credible",
    "product_promotion": "premium product or food photography, studio-grade lighting, crisp detail, appetizing and commercial-ready",
    "brand_authority": "polished corporate editorial image, confident composition, refined palette, thought-leadership aesthetic",
    "conversion": "strong retail-hero visual, clear focal product or offer moment, persuasive but tasteful",
    "positioning": "distinctive brand-forward scene, memorable composition, contemporary and upscale",
    # Marketing labels / extended angles (stored on posts or from future model output)
    "brand_awareness": "wide brand-world establishing shot, memorable mood, emotional resonance, iconic but subtle branding feel without logos",
    "brand_education": "instructive visual metaphor, clean diagram-like clarity without text, trustworthy expert context",
    "what_the_brand_offers": "hero composition showing value delivery, service context, human benefit in a real setting",
    "service_promotion": "professional service photography, authentic team or delivery moment, crisp environment, credible B2B polish",
}


def _platform_label(post: "Post") -> str:
    raw = getattr(post, "platform", None)
    s = (raw.value if hasattr(raw, "value") else str(raw or "")).strip().lower()
    if s == "instagram":
        return "Instagram feed (square-friendly composition)"
    if s == "linkedin":
        return "LinkedIn feed (professional B2B polish)"
    return "social feed"


def _one_line(text: Optional[str], max_len: int = 220) -> str:
    if not text or not isinstance(text, str):
        return ""
    t = " ".join(text.split())
    t = t.strip()
    if len(t) > max_len:
        t = t[: max_len - 1].rstrip() + "…"
    return t


def _strip_hashtag_lines(snippet: str) -> str:
    """Drop lines that are mostly hashtags so the image model focuses on the scene brief."""
    lines = []
    for line in snippet.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#") and len(s.split()) <= 3:
            continue
        lines.append(s)
    return " ".join(lines)


def _content_snippet_for_image(post: "Post", max_len: int = 480) -> str:
    body = getattr(post, "content", None) or ""
    body = _strip_hashtag_lines(str(body).replace("\r\n", "\n"))
    body = re.sub(r"#\w+", "", body)
    body = " ".join(body.split()).strip()
    if len(body) > max_len:
        body = body[: max_len - 1].rstrip() + "…"
    return body


def _normalize_objective_key(raw: Optional[str]) -> str:
    s = str(raw or "").strip().lower().replace(" ", "_").replace("-", "_")
    # Common synonyms → canonical keys
    synonyms = {
        "awareness": "brand_awareness",
        "brandawareness": "brand_awareness",
        "thought_leadership": "brand_authority",
        "education_brand": "brand_education",
        "offering": "what_the_brand_offers",
        "offerings": "what_the_brand_offers",
        "value_prop": "what_the_brand_offers",
        "value_proposition": "what_the_brand_offers",
    }
    return synonyms.get(s, s)


def _image_objective_key(post: "Post") -> str:
    """Prefer client communication objective when set; else planner content_objective."""
    comm = getattr(post, "communication_objective", None)
    if isinstance(comm, str) and comm.strip():
        return _normalize_objective_key(comm)
    return _normalize_objective_key(getattr(post, "content_objective", None))


def _objective_hint(post: "Post") -> str:
    key = _image_objective_key(post)
    if key in _OBJECTIVE_VISUAL_HINTS:
        return _OBJECTIVE_VISUAL_HINTS[key]
    return "contemporary commercial photography, polished and brand-safe"


def _planning_goals_line(plan: Optional["MonthlyPlan"]) -> str:
    if not plan or not getattr(plan, "generation_config", None):
        return ""
    gc = plan.generation_config
    if not isinstance(gc, dict):
        return ""
    mix = gc.get("campaign_goal_mix")
    if isinstance(mix, list) and mix:
        parts = [str(x).strip() for x in mix[:4] if str(x).strip()]
        if parts:
            return "Campaign content mix goals: " + ", ".join(parts) + "."
    return ""


def _post_goal_tag_line(post: "Post") -> str:
    ex = getattr(post, "extra_data", None)
    if not isinstance(ex, dict):
        return ""
    tag = ex.get("campaign_goal_tag")
    if isinstance(tag, str) and tag.strip():
        return f"Slot goal tag: {tag.strip()}."
    return ""


def build_default_ai_image_prompt_for_post(
    post: "Post",
    campaign: "Campaign",
    monthly_plan: Optional["MonthlyPlan"] = None,
) -> str:
    """
    Full default prompt for realistic marketing stills (no text in frame).

    Uses: campaign name/description, plan generation_config (goal mix), post title/content
    snippet, communication_objective when set else content_objective (mapped to visual hints),
    platform, optional campaign_goal_tag.
    """
    title = _one_line(getattr(post, "title", None) or "", 180)
    snippet = _content_snippet_for_image(post)
    camp_name = _one_line(getattr(campaign, "name", None) or "Campaign", 120)
    camp_desc = _one_line(getattr(campaign, "description", None) or "", 200)
    goals = _planning_goals_line(monthly_plan)
    tag_line = _post_goal_tag_line(post)
    objective_line = _objective_hint(post)
    channel = _platform_label(post)

    parts = [
        "Photorealistic high-end marketing photograph for paid social media (1:1 square composition).",
        "No text, lettering, logos, watermarks, or UI in the image; nothing readable as words; worldwide brand-safe.",
        "Natural color, believable materials, sharp hero subject, tasteful contemporary styling.",
        "",
        f"Campaign: {camp_name}.",
    ]
    if camp_desc:
        parts.append(f"Business context: {camp_desc}")
    if goals:
        parts.append(goals)
    if tag_line:
        parts.append(tag_line)
    parts.append(f"Visual intent (communication objective): {objective_line}.")
    parts.append(f"Channel: {channel}.")
    parts.append("")
    if title:
        parts.append(f"Hero subject / scene headline: {title}.")
    if snippet:
        parts.append(f"Scene and action (infer setting only, do not render copy as text): {snippet}")
    parts.append("")
    parts.append(
        "Lighting: soft natural daylight or controlled studio light; shallow depth of field optional; "
        "avoid surreal distortion; should look like a real advertising still."
    )

    out = "\n".join(parts).strip()
    if len(out) > _MAX_PROMPT_CHARS:
        out = out[: _MAX_PROMPT_CHARS - 1].rstrip() + "…"
    return out


# Stored on Post / extra_data (OpenAI Images and DB row limits); keep under image_gen caps.
_AI_IMAGE_PROMPT_MAX_STORED = 4000


def persist_default_ai_image_prompt_on_post(
    post: "Post",
    campaign: "Campaign",
    monthly_plan: Optional["MonthlyPlan"] = None,
) -> str:
    """
    Build the default commercial-style image brief for this post and save it.

    Writes ``extra_data['ai_image_prompt']`` and syncs the ``Post.ai_image_prompt`` column.
    Does not change ``media_mode`` or image URLs (safe when the plan is still text-only).
    """
    from app.modules.posts.post_media_state import sync_post_media_columns_from_extra

    raw = build_default_ai_image_prompt_for_post(post, campaign, monthly_plan)
    stored = (
        raw[:_AI_IMAGE_PROMPT_MAX_STORED]
        if len(raw) > _AI_IMAGE_PROMPT_MAX_STORED
        else raw
    )
    ex = dict(post.extra_data) if isinstance(post.extra_data, dict) else {}
    ex["ai_image_prompt"] = stored
    post.extra_data = ex
    sync_post_media_columns_from_extra(post)
    return stored
