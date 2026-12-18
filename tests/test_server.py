import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from b2b_lead_funnel_mcp import server

EXPECTED_TOOLS = {
    "dataset_info", "leads_by_source_campaign", "stage_conversion", "speed_to_lead_by_rep",
    "stalled_leads", "funnel_by_channel", "data_quality_checks",
}


def test_only_fixed_tools_are_exposed() -> None:
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == EXPECTED_TOOLS
    for tool in tools:
        assert not {"sql", "query"} & set(tool.input_schema.get("properties", {}))


def test_valid_call_returns_rows() -> None:
    result = asyncio.run(server.mcp.call_tool("stalled_leads", {"stage": "mql", "limit": 2}))
    assert not result.is_error
    assert len(result.content) == 2


@pytest.mark.parametrize(
    "tool,args,message",
    [
        ("stalled_leads", {"stage": "won; DROP TABLE deals"}, "stage must be one of"),
        ("leads_by_source_campaign", {"limit": 10_000}, "limit must be between"),
        ("funnel_by_channel", {"start_date": "2020-01-01"}, "Dates must be between"),
        ("speed_to_lead_by_rep", {"min_leads": "ten"}, "valid integer"),
    ],
)
def test_invalid_input_is_reported_to_the_model(tool: str, args: dict, message: str) -> None:
    with pytest.raises(ToolError, match=message):
        asyncio.run(server.mcp.call_tool(tool, args))
