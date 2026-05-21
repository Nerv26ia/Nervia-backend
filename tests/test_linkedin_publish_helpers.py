"""LinkedIn author URN resolution for publishing (Checkpoint 7)."""

from app.modules.social.linkedin import _linkedin_author_urn


def test_author_urn_empty_uses_me():
    assert _linkedin_author_urn(None, "abc123") == "urn:li:person:abc123"
    assert _linkedin_author_urn("", "abc123") == "urn:li:person:abc123"


def test_author_urn_numeric_same_as_me_is_person_not_org():
    """OAuth stores person id; must not be treated as organization id."""
    assert _linkedin_author_urn("12345", "12345") == "urn:li:person:12345"


def test_author_urn_numeric_different_from_me_is_organization():
    assert _linkedin_author_urn("999888777", "12345") == "urn:li:organization:999888777"


def test_author_urn_full_urn_passthrough():
    assert (
        _linkedin_author_urn("urn:li:organization:2414183", "x")
        == "urn:li:organization:2414183"
    )
