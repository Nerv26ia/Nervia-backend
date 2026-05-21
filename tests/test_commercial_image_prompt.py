"""Commercial-style default AI image prompts from post + campaign + plan context."""

from types import SimpleNamespace

from app.modules.ai.commercial_image_prompt import (
    build_default_ai_image_prompt_for_post,
    persist_default_ai_image_prompt_on_post,
)


def _campaign(**kwargs):
    base = {"name": "Brand", "description": None}
    base.update(kwargs)
    return SimpleNamespace(**base)


def _post(**kwargs):
    base = {
        "title": "Post",
        "content": "Body",
        "platform": "instagram",
        "content_objective": None,
        "communication_objective": None,
        "extra_data": None,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_burger_style_product_promotion():
    post = _post(
        title="Summer Burger Bash",
        content="Try our new signature smash burgers this weekend. #burger #foodie #local",
        platform="instagram",
        content_objective="product_promotion",
        extra_data={"campaign_goal_tag": "awareness"},
    )
    campaign = _campaign(name="Joe's Grill", description="Family-owned downtown restaurant.")
    plan = SimpleNamespace(generation_config={"campaign_goal_mix": ["sales", "awareness"]})
    p = build_default_ai_image_prompt_for_post(post, campaign, plan)
    low = p.lower()
    assert "no text" in low or "nothing readable" in low
    assert "burger" in low or "smash" in low
    assert "product" in low or "food" in low
    assert "joe" in low or "grill" in low


def test_dental_whitening_education():
    post = _post(
        title="Gentler Whitening, Same Bright Smile",
        content="Ask about our in-office whitening special. Safe for sensitive teeth.",
        platform="linkedin",
        content_objective="education",
        extra_data=None,
    )
    campaign = _campaign(name="BrightCare Dental", description="Family and cosmetic dentistry.")
    plan = SimpleNamespace(generation_config={})
    p = build_default_ai_image_prompt_for_post(post, campaign, plan)
    low = p.lower()
    assert "linkedin" in low or "professional" in low
    assert "whitening" in low or "bright" in low or "dental" in low
    assert "editorial" in low or "credible" in low or "approachable" in low


def test_respects_max_length():
    long_body = "word " * 2000
    post = _post(title="T", content=long_body, content_objective="brand_authority")
    campaign = _campaign(name="N", description="D" * 500)
    p = build_default_ai_image_prompt_for_post(post, campaign, None)
    assert len(p) <= 3900


def test_brand_awareness_objective_hint_in_prompt():
    post = _post(title="T", content="Body", content_objective="brand_awareness")
    campaign = _campaign()
    p = build_default_ai_image_prompt_for_post(post, campaign, None)
    low = p.lower()
    assert "emotional" in low or "awareness" in low or "brand" in low


def test_persist_default_prompt_sets_extra_and_column_without_changing_media_mode():
    post = _post(
        title="Service headline",
        content="Book our onboarding package.",
        content_objective="product_promotion",
        communication_objective="service_promotion",
        extra_data={"media_mode": "text_only", "hashtags": ["#x"]},
    )
    campaign = _campaign(name="Acme Co", description="B2B SaaS for teams.")
    persist_default_ai_image_prompt_on_post(post, campaign, None)
    assert post.extra_data.get("media_mode") == "text_only"
    assert post.extra_data.get("ai_image_prompt")
    assert post.ai_image_prompt == post.extra_data["ai_image_prompt"]
    low = post.ai_image_prompt.lower()
    assert "acme" in low or "b2b" in low
    assert "professional service" in low or "credible" in low


def test_communication_objective_overrides_planner_for_visual_hint():
    post = _post(
        title="Implementation support",
        content="Book our managed service for onboarding and SLA-backed support.",
        content_objective="product_promotion",
        communication_objective="service_promotion",
    )
    campaign = _campaign()
    p = build_default_ai_image_prompt_for_post(post, campaign, None)
    low = p.lower()
    assert "professional service" in low or "b2b" in low or "credible" in low
