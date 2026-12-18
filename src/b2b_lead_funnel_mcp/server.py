"""MCP tool definitions for the B2B lead funnel demo.

Each tool maps to one fixed SQL file. Tools accept only typed, validated parameters;
there is deliberately no tool that runs caller-supplied SQL.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .analytics import LeadFunnel

mcp = MCPServer("B2B Lead Funnel Analytics")


@lru_cache(maxsize=1)
def funnel() -> LeadFunnel:
    return LeadFunnel()


T = TypeVar("T")


def _validated(call: Callable[[], T]) -> T:
    """Run a query; turn input-validation errors into ToolError so the model sees why."""
    try:
        return call()
    except ValueError as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool()
def dataset_info() -> dict[str, Any]:
    """Describe the data source (local DuckDB or Fabric), row counts, valid date range, as-of time and allowed values.

    The data is synthetic (generated for a fictional packaging distributor), even when it was
    round-tripped through a HubSpot test account and loaded into Fabric.
    """
    return _validated(lambda: funnel().dataset_info())


@mcp.tool()
def leads_by_source_campaign(
    start_date: str | None = None,
    end_date: str | None = None,
    channel: str = "all",
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Leads created between start_date and end_date (inclusive, YYYY-MM-DD) by channel, source and campaign.

    Includes MQL, SQL and customer counts and closed-won revenue. channel is 'all' or one of the
    channels listed by dataset_info. limit is 1-500. Dates default to the full data range.
    """
    return _validated(lambda: funnel().leads_by_source_campaign(start_date, end_date, channel, limit))


@mcp.tool()
def stage_conversion(start_date: str | None = None, end_date: str | None = None) -> list[dict[str, Any]]:
    """Lead -> MQL -> SQL -> opportunity -> won conversion and average days between stages.

    Covers contacts created between start_date and end_date (inclusive, YYYY-MM-DD).
    """
    return _validated(lambda: funnel().stage_conversion(start_date, end_date))


@mcp.tool()
def speed_to_lead_by_rep(
    start_date: str | None = None,
    end_date: str | None = None,
    min_leads: int = 10,
) -> list[dict[str, Any]]:
    """Per-rep response time (assignment -> first touch), share touched within 1h/24h, and MQL -> SQL rate.

    Reps with fewer than min_leads assigned leads in the window are hidden.
    """
    return _validated(lambda: funnel().speed_to_lead_by_rep(start_date, end_date, min_leads))


@mcp.tool()
def stalled_leads(stage: str = "all", stale_days: int = 21, limit: int = 50) -> list[dict[str, Any]]:
    """Open MQLs, SQLs or opportunities with no activity for at least stale_days (1-365), oldest first.

    stage is 'all', 'mql', 'sql' or 'opportunity'. Measured against the dataset's as-of time.
    """
    return _validated(lambda: funnel().stalled_leads(stage, stale_days, limit))


@mcp.tool()
def funnel_by_channel(start_date: str | None = None, end_date: str | None = None) -> list[dict[str, Any]]:
    """Stage volumes, step conversion rates, win rate and won revenue per lead for each channel."""
    return _validated(lambda: funnel().funnel_by_channel(start_date, end_date))


@mcp.tool()
def data_quality_checks() -> list[dict[str, Any]]:
    """Run the CRM data quality checks (missing UTMs, duplicate contacts, orphaned records, bad timestamps)."""
    return _validated(lambda: funnel().data_quality())


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
