from app.modules.campaigns.service import CampaignService

from tests.helpers import create_campaign_for_tests, make_tenant_agency_client_user


def test_create_campaign(db):
    """Campaign creation uses client_id and agency_id (not tenant_id)."""
    tenant, agency, client, user = make_tenant_agency_client_user(db, email_prefix="campaign")

    campaign = create_campaign_for_tests(
        db,
        agency_id=agency.id,
        user_id=user.id,
        client_id=client.id,
        name="Test Campaign",
        description="Test Description",
        language="es",
    )

    assert campaign.name == "Test Campaign"
    assert campaign.description == "Test Description"
    assert campaign.language == "es"
    assert campaign.tenant_id == tenant.id
    assert campaign.client_id == client.id


def test_get_campaigns_filters_by_agency(db):
    """Listing campaigns is scoped to the agency (multi-tenant)."""
    _, agency, client, user = make_tenant_agency_client_user(db, email_prefix="list")
    c1 = create_campaign_for_tests(
        db, agency_id=agency.id, user_id=user.id, client_id=client.id, name="C1"
    )
    _, agency2, client2, user2 = make_tenant_agency_client_user(db, email_prefix="other")
    c2 = create_campaign_for_tests(
        db, agency_id=agency2.id, user_id=user2.id, client_id=client2.id, name="C2"
    )

    ours = CampaignService.get_campaigns(db, agency.id)
    ids = {c.id for c in ours}
    assert c1.id in ids
    assert c2.id not in ids
