from datetime import date
from pathlib import Path

import pytest

from b2b_lead_funnel_mcp.analytics import (
    LeadFunnel,
    validate_choice,
    validate_date_range,
    validate_limit,
)

MIN, MAX = date(2026, 1, 1), date(2026, 12, 15)


def test_validate_date_range_returns_exclusive_end() -> None:
    assert validate_date_range("2026-03-01", "2026-03-31", MIN, MAX) == (date(2026, 3, 1), date(2026, 4, 1))


@pytest.mark.parametrize(
    "start,end",
    [
        ("2026-05-02", "2026-05-01"),  # reversed
        ("2025-12-31", "2026-01-31"),  # before data
        ("2026-01-01", "2026-12-16"),  # after data
        ("not-a-date", "2026-01-31"),
        ("2026-01-01'; DROP TABLE contacts; --", "2026-01-31"),
        (20260101, "2026-01-31"),
    ],
)
def test_invalid_date_ranges(start: object, end: object) -> None:
    with pytest.raises(ValueError):
        validate_date_range(start, end, MIN, MAX)


@pytest.mark.parametrize("limit", [0, 501, -1, "10", 2.5, True, None])
def test_invalid_limits(limit: object) -> None:
    with pytest.raises(ValueError):
        validate_limit(limit)


def test_validate_choice_rejects_unknown_values() -> None:
    assert validate_choice("mql", "stage", ("all", "mql")) == "mql"
    with pytest.raises(ValueError):
        validate_choice("mql' OR '1'='1", "stage", ("all", "mql"))


def test_dataset_info(funnel: LeadFunnel) -> None:
    info = funnel.dataset_info()
    assert info["row_counts"]["contacts"] > 2000
    assert info["created_date_range"] == ["2026-01-01", "2026-12-15"]


def test_dedup_view_removes_duplicate_emails(funnel: LeadFunnel) -> None:
    raw, clean, distinct = funnel.backend.con.execute(
        """
        SELECT (SELECT COUNT(*) FROM contacts),
               (SELECT COUNT(*) FROM contacts_clean),
               (SELECT COUNT(DISTINCT LOWER(TRIM(email))) FROM contacts)
        """
    ).fetchone()
    assert raw > clean == distinct


def test_leads_by_source_campaign_totals_match_cohort(funnel: LeadFunnel) -> None:
    rows = funnel.leads_by_source_campaign(limit=500)
    total = funnel.backend.con.execute("SELECT COUNT(*) FROM contacts_clean").fetchone()[0]
    assert sum(r["leads"] for r in rows) == total
    assert any(r["campaign"] == "(missing utm)" for r in rows)


def test_channel_filter(funnel: LeadFunnel) -> None:
    rows = funnel.leads_by_source_campaign(channel="paid_search", limit=500)
    assert rows and {r["channel"] for r in rows} == {"paid_search"}
    with pytest.raises(ValueError):
        funnel.leads_by_source_campaign(channel="tiktok")


def test_stage_conversion_is_a_funnel(funnel: LeadFunnel) -> None:
    rows = funnel.stage_conversion()
    assert [r["stage"] for r in rows] == ["lead", "mql", "sql", "opportunity", "won"]
    counts = [r["contacts"] for r in rows]
    assert counts == sorted(counts, reverse=True)
    assert rows[0]["conversion_from_lead_pct"] == 100.0


def test_stage_conversion_respects_window(funnel: LeadFunnel) -> None:
    q1 = funnel.stage_conversion("2026-01-01", "2026-03-31")[0]["contacts"]
    full = funnel.stage_conversion()[0]["contacts"]
    assert 0 < q1 < full


def test_speed_to_lead_by_rep(funnel: LeadFunnel) -> None:
    rows = funnel.speed_to_lead_by_rep(min_leads=10)
    assert len(rows) == 8
    fastest, slowest = rows[0], rows[-1]
    assert fastest["touched_within_1h_pct"] > slowest["touched_within_1h_pct"]
    assert fastest["mql_to_sql_pct"] > slowest["mql_to_sql_pct"]
    assert funnel.speed_to_lead_by_rep(min_leads=10_000) == []


def test_stalled_leads(funnel: LeadFunnel) -> None:
    rows = funnel.stalled_leads(stage="sql", stale_days=30, limit=500)
    assert rows and all(r["lifecycle_stage"] == "sql" and r["days_since_last_touch"] >= 30 for r in rows)
    silence = [r["days_since_last_touch"] for r in rows]
    assert silence == sorted(silence, reverse=True)
    assert "email" not in rows[0]
    assert len(funnel.stalled_leads(limit=3)) == 3
    with pytest.raises(ValueError):
        funnel.stalled_leads(stale_days=0)


def test_funnel_by_channel(funnel: LeadFunnel) -> None:
    rows = funnel.funnel_by_channel()
    assert {r["channel"] for r in rows} == {
        "paid_search", "organic_search", "paid_social", "email",
        "referral", "direct", "trade_show", "outbound",
    }
    for r in rows:
        assert r["leads"] >= r["mqls"] >= r["sqls"] >= r["opportunities"] >= r["customers"]


def test_data_quality_flags_planted_issues(funnel: LeadFunnel) -> None:
    checks = {r["check_name"]: r for r in funnel.data_quality()}
    assert len(checks) == 9
    for name in ("missing_utm_campaign_on_tracked_channel", "duplicate_contact_email",
                 "contact_without_owner", "first_contact_before_created", "deal_without_primary_contact"):
        assert checks[name]["status"] == "fail" and checks[name]["failing_rows"] > 0


def test_missing_data_dir_files(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="missing"):
        LeadFunnel(tmp_path)
