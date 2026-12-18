"""DuckDB-backed lead funnel analytics with validated, fixed queries.

Every query lives in ``sql/`` as a numbered file. Callers can only pick a query by
name and pass typed, validated parameters; no caller-supplied SQL is ever executed.
"""

from __future__ import annotations

import os
import re
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from importlib import resources
from pathlib import Path
from typing import Any

import duckdb

from . import generate

TABLES = ("owners", "companies", "contacts", "deals")
CHANNELS = ("paid_search", "organic_search", "paid_social", "email",
            "referral", "direct", "trade_show", "outbound", "other")
STALLED_STAGES = ("all", "mql", "sql", "opportunity")
QUERY_FILES = {
    "leads_by_source_campaign": "01_leads_by_source_campaign.sql",
    "stage_conversion": "02_stage_conversion.sql",
    "speed_to_lead_by_rep": "03_speed_to_lead_by_rep.sql",
    "stalled_leads": "04_stalled_leads.sql",
    "funnel_by_channel": "05_funnel_by_channel.sql",
    "data_quality": "06_data_quality.sql",
}
MAX_LIMIT = 500
_PARAM_RE = re.compile(r"\$([a-z_]+)")
_REPO_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "synthetic"


def read_sql(filename: str) -> str:
    """Return the text of a packaged SQL file."""
    return resources.files(__package__).joinpath("sql", filename).read_text(encoding="utf-8")


def _int_in_range(value: Any, name: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}.")
    return value


def validate_limit(limit: Any) -> int:
    return _int_in_range(limit, "limit", 1, MAX_LIMIT)


def validate_choice(value: Any, name: str, allowed: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{name} must be one of: {', '.join(allowed)}.")
    return value


def validate_date_range(start_date: Any, end_date: Any, min_date: date, max_date: date) -> tuple[date, date]:
    """Validate inclusive ISO dates and return (start, exclusive end)."""
    if not isinstance(start_date, str) or not isinstance(end_date, str):
        raise ValueError("Dates must be strings in YYYY-MM-DD format.")
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError as exc:
        raise ValueError("Dates must use YYYY-MM-DD format.") from exc
    if start > end:
        raise ValueError("start_date must be on or before end_date.")
    if start < min_date or end > max_date:
        raise ValueError(f"Dates must be between {min_date} and {max_date}.")
    return start, end + timedelta(days=1)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def resolve_data_dir(data_dir: str | Path | None = None) -> Path:
    """Pick the CSV folder: argument, then LEAD_FUNNEL_DATA_DIR, then the repo's synthetic data.

    If none of those exist (e.g. an installed wheel), the synthetic data is generated
    into a temporary folder using the fixed default seed.
    """
    chosen = data_dir or os.getenv("LEAD_FUNNEL_DATA_DIR")
    if chosen:
        path = Path(chosen)
        missing = [t for t in TABLES if not (path / f"{t}.csv").is_file()]
        if missing:
            raise ValueError(f"Data folder {path} is missing: {', '.join(m + '.csv' for m in missing)}")
        return path
    if all((_REPO_DATA_DIR / f"{t}.csv").is_file() for t in TABLES):
        return _REPO_DATA_DIR
    tmp = Path(tempfile.mkdtemp(prefix="lead_funnel_"))
    generate.write_csvs(generate.generate(), tmp)
    return tmp


class LeadFunnel:
    """Load the CRM extract into an in-memory DuckDB and run the fixed analyses."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = resolve_data_dir(data_dir)
        self.con = duckdb.connect(":memory:")
        self.con.execute(read_sql("00_schema.sql"))
        for table in TABLES:
            csv_path = str(self.data_dir / f"{table}.csv")
            # COPY into the typed tables; empty CSV cells load as NULL.
            self.con.execute(f"COPY {table} FROM '{csv_path.replace(chr(39), chr(39) * 2)}' (HEADER)")
        row = self.con.execute(
            """
            SELECT CAST(MIN(created_at) AS DATE), CAST(MAX(created_at) AS DATE),
                   MAX(GREATEST(created_at, COALESCE(last_activity_at, created_at)))
            FROM contacts
            """
        ).fetchone()
        if row is None or row[0] is None:
            raise ValueError("The contacts table is empty.")
        self.min_date: date = row[0]
        self.max_date: date = row[1]
        self.as_of: datetime = row[2]

    def _run(self, query: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        sql = read_sql(QUERY_FILES[query])
        used = set(_PARAM_RE.findall(sql))
        missing = used - params.keys()
        if missing:
            raise ValueError(f"Missing parameters for {query}: {sorted(missing)}")
        cursor = self.con.execute(sql, {k: v for k, v in params.items() if k in used})
        columns = [d[0] for d in cursor.description]
        return [{c: _jsonable(v) for c, v in zip(columns, row, strict=True)} for row in cursor.fetchall()]

    def _window(self, start_date: str | None, end_date: str | None) -> dict[str, date]:
        start, end_excl = validate_date_range(
            start_date or self.min_date.isoformat(),
            end_date or self.max_date.isoformat(),
            self.min_date,
            self.max_date,
        )
        return {"start_date": start, "end_date_excl": end_excl}

    def dataset_info(self) -> dict[str, Any]:
        counts = {t: self.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
        return {
            "data_dir": str(self.data_dir),
            "row_counts": counts,
            "created_date_range": [self.min_date.isoformat(), self.max_date.isoformat()],
            "as_of": self.as_of.isoformat(),
            "channels": list(CHANNELS),
            "stalled_stages": list(STALLED_STAGES),
        }

    def leads_by_source_campaign(self, start_date: str | None = None, end_date: str | None = None,
                                 channel: str = "all", limit: int = 25) -> list[dict[str, Any]]:
        params = {**self._window(start_date, end_date),
                  "channel": validate_choice(channel, "channel", ("all", *CHANNELS)),
                  "limit": validate_limit(limit)}
        return self._run("leads_by_source_campaign", params)

    def stage_conversion(self, start_date: str | None = None, end_date: str | None = None) -> list[dict[str, Any]]:
        return self._run("stage_conversion", self._window(start_date, end_date))

    def speed_to_lead_by_rep(self, start_date: str | None = None, end_date: str | None = None,
                             min_leads: int = 10) -> list[dict[str, Any]]:
        params = {**self._window(start_date, end_date),
                  "min_leads": _int_in_range(min_leads, "min_leads", 1, 10_000)}
        return self._run("speed_to_lead_by_rep", params)

    def stalled_leads(self, stage: str = "all", stale_days: int = 21, limit: int = 50) -> list[dict[str, Any]]:
        params = {"as_of": self.as_of,
                  "stage": validate_choice(stage, "stage", STALLED_STAGES),
                  "stale_days": _int_in_range(stale_days, "stale_days", 1, 365),
                  "limit": validate_limit(limit)}
        return self._run("stalled_leads", params)

    def funnel_by_channel(self, start_date: str | None = None, end_date: str | None = None) -> list[dict[str, Any]]:
        return self._run("funnel_by_channel", self._window(start_date, end_date))

    def data_quality(self) -> list[dict[str, Any]]:
        return self._run("data_quality", {})
