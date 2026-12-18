"""Run every query as T-SQL on a real SQL Server and compare with DuckDB, row for row.

The Fabric SQL analytics endpoint speaks T-SQL, so a SQL Server database created with
Fabric's default collation (Latin1_General_100_BIN2_UTF8, case-sensitive) is the closest
local stand-in. Skipped unless LEAD_FUNNEL_TEST_MSSQL holds an ODBC connection string, e.g.

  docker run -d -e ACCEPT_EULA=Y -e MSSQL_SA_PASSWORD=... -p 1433:1433 mcr.microsoft.com/mssql/server:2022-latest
  export LEAD_FUNNEL_TEST_MSSQL="DRIVER={ODBC Driver 18 for SQL Server};SERVER=localhost,1433;UID=sa;PWD=...;TrustServerCertificate=yes"
"""

import os
import re

import pytest

from b2b_lead_funnel_mcp.analytics import LeadFunnel
from b2b_lead_funnel_mcp.backends import TABLES, DuckDBBackend, TSqlBackend, read_sql
from b2b_lead_funnel_mcp.dialect import to_tsql

CONN = os.getenv("LEAD_FUNNEL_TEST_MSSQL")
pytestmark = pytest.mark.skipif(not CONN, reason="set LEAD_FUNNEL_TEST_MSSQL to run against SQL Server")
DB = "lead_funnel_parity"


@pytest.fixture(scope="module")
def funnels() -> tuple[LeadFunnel, LeadFunnel]:
    pyodbc = pytest.importorskip("pyodbc")
    duck = DuckDBBackend()
    admin = pyodbc.connect(CONN, autocommit=True)
    admin.execute(f"DROP DATABASE IF EXISTS {DB}")
    admin.execute(f"CREATE DATABASE {DB} COLLATE Latin1_General_100_BIN2_UTF8")
    admin.close()

    def connect():
        return pyodbc.connect(f"{CONN};DATABASE={DB}")

    conn = connect()
    ddl = re.sub(r"\bTIMESTAMP\b", "DATETIME2(6)", read_sql("00_schema.sql"))
    for statement in filter(str.strip, ddl.split(";")):
        conn.execute(statement)
    for table in TABLES:
        columns, rows = duck.run(f"SELECT * FROM {table}", {})
        cursor = conn.cursor()
        cursor.fast_executemany = True
        cursor.executemany(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", rows
        )
    view_sql, _ = to_tsql(read_sql("00_contacts_clean.sql"), {})
    conn.execute(view_sql)
    conn.commit()
    conn.close()
    return LeadFunnel(backend=duck), LeadFunnel(backend=TSqlBackend(connect, "sql server parity"))


def _normalize(rows: list[dict]) -> list[dict]:
    return [{k: (round(v, 6) if isinstance(v, float) else v) for k, v in r.items()} for r in rows]


@pytest.mark.parametrize(
    "method,kwargs",
    [
        ("leads_by_source_campaign", {"limit": 500}),
        ("leads_by_source_campaign", {"channel": "paid_search", "limit": 5}),
        ("stage_conversion", {}),
        ("stage_conversion", {"start_date": "2026-01-01", "end_date": "2026-06-30"}),
        ("speed_to_lead_by_rep", {"min_leads": 10}),
        ("stalled_leads", {"stage": "all", "stale_days": 21, "limit": 500}),
        ("stalled_leads", {"stage": "opportunity", "stale_days": 7, "limit": 10}),
        ("funnel_by_channel", {}),
        ("data_quality", {}),
    ],
)
def test_tsql_matches_duckdb(funnels, method: str, kwargs: dict) -> None:
    duck, tsql = funnels
    expected = _normalize(getattr(duck, method)(**kwargs))
    actual = _normalize(getattr(tsql, method)(**kwargs))
    assert actual == expected


def test_metadata_matches(funnels) -> None:
    duck, tsql = funnels
    assert (tsql.min_date, tsql.max_date, tsql.as_of) == (duck.min_date, duck.max_date, duck.as_of)
