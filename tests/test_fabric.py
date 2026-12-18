import struct
from pathlib import Path
from typing import Any

import pytest

pa = pytest.importorskip("pyarrow")
deltalake = pytest.importorskip("deltalake")

from b2b_lead_funnel_mcp import backends, fabric  # noqa: E402
from b2b_lead_funnel_mcp.analytics import LeadFunnel  # noqa: E402
from b2b_lead_funnel_mcp.backends import TABLES, read_sql  # noqa: E402


class DeltaReadBackend(backends.DuckDBBackend):
    """Reads the written Delta tables back (as Fabric would) into DuckDB."""

    def __init__(self, tables_dir: Path) -> None:
        import duckdb

        self.description = f"delta tables in {tables_dir}"
        self.con = duckdb.connect(":memory:")
        self.con.execute("SET TimeZone = 'UTC'")
        self.con.execute(read_sql("00_schema.sql"))
        for name in TABLES:
            arrow = deltalake.DeltaTable(str(tables_dir / name)).to_pyarrow_table(engine="datafusion")
            self.con.register(f"{name}_delta", arrow)
            self.con.execute(f"INSERT INTO {name} SELECT * FROM {name}_delta")
        self.con.execute(read_sql("00_contacts_clean.sql"))


@pytest.fixture(scope="module")
def delta_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("onelake") / "Tables"
    fabric.write_delta_tables(fabric.arrow_tables(), str(out))
    return out


def test_arrow_types_match_fabric_expectations() -> None:
    tables = fabric.arrow_tables()
    contacts, deals = tables["contacts"].schema, tables["deals"].schema
    assert contacts.field("created_at").type == pa.timestamp("us", tz="UTC")
    assert contacts.field("contact_id").type == pa.int64()
    assert deals.field("amount").type == pa.decimal128(12, 2)
    assert deals.field("close_date").type == pa.date32()
    assert {n: t.num_rows for n, t in tables.items()} == {
        "owners": 8, "companies": 400, "contacts": 2575, "deals": 384}


def test_delta_tables_are_written(delta_dir: Path) -> None:
    for name in TABLES:
        table = deltalake.DeltaTable(str(delta_dir / name))
        assert table.version() == 0
        assert table.protocol().min_reader_version == 1  # readable by Fabric's Delta reader


def test_rewrite_overwrites(delta_dir: Path, tmp_path: Path) -> None:
    target = tmp_path / "Tables"
    fabric.write_delta_tables(fabric.arrow_tables(), str(target))
    fabric.write_delta_tables(fabric.arrow_tables(), str(target))
    table = deltalake.DeltaTable(str(target / "contacts"))
    assert table.version() == 1 and table.to_pyarrow_table(engine="datafusion").num_rows == 2575


@pytest.mark.parametrize("method", ["funnel_by_channel", "stage_conversion", "speed_to_lead_by_rep",
                                    "data_quality", "stalled_leads"])
def test_delta_round_trip_preserves_analysis(delta_dir: Path, method: str) -> None:
    from_delta = LeadFunnel(backend=DeltaReadBackend(delta_dir))
    local = LeadFunnel()
    assert getattr(from_delta, method)() == getattr(local, method)()
    assert from_delta.as_of == local.as_of


def test_onelake_uri() -> None:
    assert fabric.onelake_tables_uri("ws1", "crm_lh") == (
        "abfss://ws1@onelake.dfs.fabric.microsoft.com/crm_lh.Lakehouse/Tables")
    assert fabric.onelake_tables_uri("ws1", "crm_lh", "dbo").endswith("/Tables/dbo")
    for bad in ("my workspace", "a/b", "x@y", ""):
        with pytest.raises(ValueError):
            fabric.onelake_tables_uri(bad, "crm_lh")
    with pytest.raises(ValueError):
        fabric.onelake_tables_uri("ws1", "crm_lh", "dbo; DROP")


class FlakyBackend:
    description = "flaky"

    def __init__(self) -> None:
        self.calls = 0

    def run(self, sql: str, params: dict[str, Any]):
        self.calls += 1
        if self.calls <= 2:
            raise RuntimeError("Invalid object name 'contacts'")
        return ["n"], [(5,)]


def test_wait_for_tables_polls_until_synced() -> None:
    backend = FlakyBackend()
    fabric.wait_for_tables(backend, {"contacts": 5}, sleep=lambda _: None, log=lambda _: None)
    assert backend.calls == 3


def test_wait_for_tables_times_out() -> None:
    with pytest.raises(TimeoutError, match="SQL analytics endpoint"):
        fabric.wait_for_tables(FlakyBackend(), {"contacts": 6}, timeout_s=0,
                               sleep=lambda _: None, log=lambda _: None)


class FakeToken:
    token = "abc"


class FakeCredential:
    def __init__(self) -> None:
        self.scopes: list[str] = []

    def get_token(self, scope: str) -> FakeToken:
        self.scopes.append(scope)
        return FakeToken()


def test_fabric_backend_connects_with_entra_token(monkeypatch: pytest.MonkeyPatch) -> None:
    pyodbc = pytest.importorskip("pyodbc")
    seen: dict[str, Any] = {}

    class Cursor:
        description = [("n",)]

        def execute(self, sql, values):
            seen["sql"], seen["values"] = sql, values

        def fetchall(self):
            return [(1,)]

    class Conn:
        def cursor(self):
            return Cursor()

        def close(self):
            seen["closed"] = True

    def fake_connect(conn_str, attrs_before):
        seen["conn_str"], seen["attrs"] = conn_str, attrs_before
        return Conn()

    monkeypatch.setattr(pyodbc, "connect", fake_connect)
    credential = FakeCredential()
    backend = backends.fabric_backend("abc123.datawarehouse.fabric.microsoft.com", "crm_lh", credential)
    assert backend.run("SELECT $x WHERE DATEDIFF('day', a, b) > 0", {"x": 7}) == (["n"], [(1,)])
    assert credential.scopes == ["https://database.windows.net/.default"]
    assert "SERVER=abc123.datawarehouse.fabric.microsoft.com,1433;DATABASE=crm_lh" in seen["conn_str"]
    token = "abc".encode("utf-16-le")
    assert seen["attrs"] == {1256: struct.pack(f"<I{len(token)}s", len(token), token)}
    assert seen["sql"] == "SELECT ? WHERE DATEDIFF(day, a, b) > 0" and seen["values"] == [7]
    assert seen["closed"]


@pytest.mark.parametrize("host,lakehouse", [
    ("evil.example.com", "crm_lh"),
    ("abc.datawarehouse.fabric.microsoft.com;Driver=x", "crm_lh"),
    ("abc123.datawarehouse.fabric.microsoft.com", "lh;DROP"),
    ("", ""),
])
def test_fabric_target_validation(host: str, lakehouse: str) -> None:
    with pytest.raises(ValueError):
        backends.validate_fabric_target(host, lakehouse)


def test_backend_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LEAD_FUNNEL_BACKEND", "oracle")
    with pytest.raises(ValueError, match="duckdb' or 'fabric"):
        backends.backend_from_env()
    monkeypatch.setenv("LEAD_FUNNEL_BACKEND", "fabric")
    monkeypatch.delenv("FABRIC_SQL_ENDPOINT", raising=False)
    with pytest.raises(ValueError, match="FABRIC_SQL_ENDPOINT"):
        backends.backend_from_env()
