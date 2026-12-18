from pathlib import Path

from b2b_lead_funnel_mcp import hubspot
from b2b_lead_funnel_mcp.analytics import LeadFunnel
from b2b_lead_funnel_mcp.generate import write_csvs

CONTACT = {
    "id": "51",
    "properties": {
        "firstname": "Test", "lastname": "Lead", "email": "test.lead@example.com",
        "associatedcompanyid": "9001", "hs_analytics_source": "PAID_SEARCH",
        "hs_analytics_source_data_1": "google",
        "hs_analytics_first_url": "https://shop.example/boxes?utm_source=google&utm_medium=cpc&utm_campaign=boxes",
        "lifecyclestage": "opportunity", "hubspot_owner_id": "77",
        "createdate": "2026-03-02T14:05:00.000Z",
        "hubspot_owner_assigneddate": "2026-03-02T14:10:00Z",
        "hs_sa_first_engagement_date": "1772461200000",
        "hs_last_sales_activity_timestamp": "2026-04-01T09:00:00Z",
        "hs_lifecyclestage_marketingqualifiedlead_date": "2026-03-04T10:00:00Z",
        "hs_lifecyclestage_salesqualifiedlead_date": "2026-03-10T10:00:00Z",
        "hs_lifecyclestage_opportunity_date": "2026-03-20T10:00:00Z",
    },
}
DEAL = {
    "id": "301",
    "properties": {"dealname": "Boxes", "amount": "12000", "dealstage": "closedlost",
                   "pipeline": "default", "createdate": "2026-03-20T10:00:00Z",
                   "closedate": "2026-04-15T00:00:00Z", "hubspot_owner_id": "77"},
    "associations": {"contacts": {"results": [{"id": "51", "type": "deal_to_contact"}]},
                     "companies": {"results": [{"id": "9001", "type": "deal_to_company"}]}},
}


def test_timestamps() -> None:
    assert hubspot.hs_timestamp("2026-03-02T14:05:00.000Z") == "2026-03-02 14:05:00"
    assert hubspot.hs_timestamp("1772461200000") == "2026-03-02 14:20:00"
    assert hubspot.hs_timestamp(None) is None


def test_employee_band_and_utms() -> None:
    assert hubspot.employee_band("120") == "50-199"
    assert hubspot.employee_band("5000") == "1000+"
    assert hubspot.employee_band(None) is None
    assert hubspot.utm_from_url(None) == {"utm_source": None, "utm_medium": None, "utm_campaign": None}


def test_map_contact_and_lost_from_deal() -> None:
    deal = hubspot.map_deal(DEAL)
    assert deal["primary_contact_id"] == 51 and deal["company_id"] == 9001
    contact = hubspot.map_contact(CONTACT, {51: deal["close_date"]})
    assert contact["lifecycle_stage"] == "lost"
    assert contact["date_entered_lost"] == "2026-04-15 00:00:00"
    assert contact["utm_campaign"] == "boxes"
    assert contact["date_entered_lead"] == contact["created_at"]
    assert contact["first_contacted_at"] == "2026-03-02 14:20:00"


class FakeClient(hubspot.HubSpotClient):
    """Serves canned pages so pull() can be tested without the network."""

    def __init__(self) -> None:
        self.pages = {
            "/crm/v3/owners": [{"id": "77", "firstName": "Ann", "lastName": "Rep",
                                "email": "ann@example.com", "teams": [{"name": "Inbound"}]}],
            "/crm/v3/objects/companies": [{"id": "9001", "properties": {"name": "Box Co",
                                                                         "numberofemployees": "60"}}],
            "/crm/v3/objects/deals": [DEAL],
            "/crm/v3/objects/contacts": [CONTACT],
        }

    def _get(self, path: str, params: dict) -> dict:
        results = self.pages[path]
        if "after" not in params:  # first page holds the record, second page is empty
            return {"results": results, "paging": {"next": {"after": "1"}}}
        return {"results": []}


def test_pull_writes_loadable_csvs(tmp_path: Path) -> None:
    write_csvs(hubspot.pull(FakeClient()), tmp_path)
    funnel = LeadFunnel(tmp_path)
    assert funnel.dataset_info()["row_counts"] == {"owners": 1, "companies": 1, "contacts": 1, "deals": 1}
    assert funnel.funnel_by_channel()[0]["channel"] == "paid_search"
