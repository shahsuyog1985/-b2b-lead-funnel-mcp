import pytest

from b2b_lead_funnel_mcp.analytics import LeadFunnel


@pytest.fixture(scope="session")
def funnel() -> LeadFunnel:
    return LeadFunnel()
