"""Unit tests for per-post communication objective classification."""

import pytest

from app.modules.campaigns.communication_objective_classifier import (
    ALLOWED_COMMUNICATION_OBJECTIVES,
    COMMUNICATION_OBJECTIVE_BRAND_AWARENESS,
    COMMUNICATION_OBJECTIVE_BRAND_EDUCATION,
    COMMUNICATION_OBJECTIVE_PRODUCT_PROMOTION,
    COMMUNICATION_OBJECTIVE_SERVICE_PROMOTION,
    COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS,
    classify_communication_objective,
)


@pytest.mark.parametrize(
    "content_objective,expected",
    [
        ("education", COMMUNICATION_OBJECTIVE_BRAND_EDUCATION),
        ("lead_generation", COMMUNICATION_OBJECTIVE_BRAND_AWARENESS),
        ("brand_authority", COMMUNICATION_OBJECTIVE_BRAND_EDUCATION),
        ("positioning", COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS),
        ("conversion", COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS),
    ],
)
def test_maps_planner_objectives(content_objective, expected):
    out = classify_communication_objective(
        content_objective=content_objective,
        title="T",
        content="Body",
        campaign_goal_tag=None,
    )
    assert out == expected
    assert out in ALLOWED_COMMUNICATION_OBJECTIVES


def test_product_promotion_service_lexicon():
    out = classify_communication_objective(
        content_objective="product_promotion",
        title="Our consulting package",
        content="Book a free consultation for implementation support.",
        campaign_goal_tag=None,
    )
    assert out == COMMUNICATION_OBJECTIVE_SERVICE_PROMOTION


def test_product_promotion_default_product():
    out = classify_communication_objective(
        content_objective="product_promotion",
        title="New espresso blend",
        content="Taste notes: chocolate, caramel. Available now.",
        campaign_goal_tag=None,
    )
    assert out == COMMUNICATION_OBJECTIVE_PRODUCT_PROMOTION


def test_empty_co_goal_tag_awareness():
    out = classify_communication_objective(
        content_objective=None,
        title="x",
        content="y",
        campaign_goal_tag="awareness push",
    )
    assert out == COMMUNICATION_OBJECTIVE_BRAND_AWARENESS


def test_empty_co_goal_tag_sales():
    out = classify_communication_objective(
        content_objective=None,
        title="x",
        content="y",
        campaign_goal_tag="drive sales",
    )
    assert out == COMMUNICATION_OBJECTIVE_WHAT_BRAND_OFFERS


def test_unknown_defaults_to_brand_education():
    out = classify_communication_objective(
        content_objective="legacy_unknown_slot",
        title="",
        content="",
        campaign_goal_tag=None,
    )
    assert out == COMMUNICATION_OBJECTIVE_BRAND_EDUCATION
