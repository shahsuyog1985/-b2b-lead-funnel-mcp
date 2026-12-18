"""Load the CRM tables into a Microsoft Fabric lakehouse and deploy the reporting view.

What ``b2b-lead-funnel-fabric-load`` does:

1. reads the CSVs (synthetic, or a HubSpot pull) into typed Arrow tables, with types
   taken from ``sql/00_schema.sql`` via DuckDB, so there is one source of truth;
2. writes each one as a Delta table under the lakehouse's ``Tables/`` folder in OneLake.
   Timestamps are stored as UTC, which the SQL analytics endpoint exposes as
   ``datetime2(6)``;
3. waits for the lakehouse's SQL analytics endpoint to pick the tables up, then creates
   (or alters) the ``contacts_clean`` view and checks the row counts.

Sign-in is interactive (see ``backends.interactive_credential``): an existing ``az login``
is reused, otherwise a browser window opens. Nothing is stored on disk by this code.
"""

from __future__ import annotations

import argparse
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .backends import TABLES, Backend, DuckDBBackend, fabric_backend, interactive_credential, read_sql

ONELAKE_HOST = "onelake.dfs.fabric.microsoft.com"
STORAGE_SCOPE = "https://storage.azure.com/.default"
_ONELAKE_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,255}$")


def arrow_tables(data_dir: str | Path | None = None) -> dict[str, Any]:
    """Typed Arrow tables for the four CRM tables, timestamps tagged as UTC."""
    import pyarrow as pa

    backend = DuckDBBackend(data_dir)
    tables = {}
    for name in TABLES:
        table = backend.con.sql(f"SELECT * FROM {name}").to_arrow_table()
        fields = [pa.field(f.name, pa.timestamp("us", tz="UTC")) if pa.types.is_timestamp(f.type) else f
                  for f in table.schema]
        tables[name] = table.cast(pa.schema(fields))
    return tables


def onelake_tables_uri(workspace: str, lakehouse: str, table_schema: str | None = None) -> str:
    for label, value in (("workspace", workspace), ("lakehouse", lakehouse)):
        if not _ONELAKE_NAME_RE.fullmatch(value or ""):
            raise ValueError(f"{label} must be a name without spaces or slashes, or its GUID.")
    if table_schema is not None and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", table_schema):
        raise ValueError("table_schema must be a simple identifier such as dbo.")
    root = f"abfss://{workspace}@{ONELAKE_HOST}/{lakehouse}.Lakehouse/Tables"
    return f"{root}/{table_schema}" if table_schema else root


def write_delta_tables(tables: dict[str, Any], tables_uri: str,
                       storage_options: dict[str, str] | None = None) -> None:
    from deltalake import write_deltalake

    for name, table in tables.items():
        write_deltalake(f"{tables_uri}/{name}", table, mode="overwrite", schema_mode="overwrite",
                        storage_options=storage_options)


def wait_for_tables(backend: Backend, expected: dict[str, int], timeout_s: float = 300,
                    sleep: Callable[[float], None] = time.sleep, log: Callable[[str], None] = print) -> None:
    """The SQL endpoint syncs lakehouse metadata in the background; poll until counts match."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            seen = {t: backend.run(f"SELECT COUNT(*) FROM {t}", {})[1][0][0] for t in expected}
        except Exception as exc:  # table not visible yet
            seen = {"error": str(exc)[:120]}
        if seen == expected:
            return
        if time.monotonic() > deadline:
            raise TimeoutError(f"SQL endpoint still shows {seen}, expected {expected}. "
                               "Open the lakehouse's SQL analytics endpoint once to trigger a sync, then re-run.")
        log(f"  waiting for the SQL analytics endpoint to sync ... ({seen})")
        sleep(15)


def deploy_view(backend: Backend) -> None:
    backend.run(read_sql("00_contacts_clean.sql"), {})


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the CRM tables into a Fabric lakehouse.")
    parser.add_argument("--from", dest="data_dir", type=Path, default=None,
                        help="CSV folder (default: data/synthetic; use data/hubspot after a HubSpot pull)")
    parser.add_argument("--workspace", help="Fabric workspace name (no spaces) or GUID")
    parser.add_argument("--lakehouse", help="lakehouse name (no spaces) or GUID")
    parser.add_argument("--sql-endpoint", help="SQL analytics endpoint host, <id>.datawarehouse.fabric.microsoft.com")
    parser.add_argument("--table-schema", default=None,
                        help="set to dbo if your lakehouse has schemas enabled (Tables shows a dbo folder)")
    parser.add_argument("--local-dir", type=Path, default=None,
                        help="dry run: write the Delta tables to this local folder instead of OneLake")
    args = parser.parse_args()

    tables = arrow_tables(args.data_dir)
    counts = {name: t.num_rows for name, t in tables.items()}
    print("Prepared " + ", ".join(f"{n} {c:,}" for n, c in counts.items()))

    if args.local_dir:
        write_delta_tables(tables, str(args.local_dir.resolve()))
        print(f"Dry run: Delta tables written under {args.local_dir}")
        return
    if not (args.workspace and args.lakehouse and args.sql_endpoint):
        parser.error("--workspace, --lakehouse and --sql-endpoint are required (or use --local-dir)")

    credential = interactive_credential()
    uri = onelake_tables_uri(args.workspace, args.lakehouse, args.table_schema)
    token = credential.get_token(STORAGE_SCOPE).token
    print(f"Writing Delta tables to {uri} ...")
    write_delta_tables(tables, uri, {"bearer_token": token, "use_fabric_endpoint": "true"})

    backend = fabric_backend(args.sql_endpoint, args.lakehouse, credential)
    wait_for_tables(backend, counts)
    deploy_view(backend)
    clean = backend.run("SELECT COUNT(*) FROM contacts_clean", {})[1][0][0]
    print(f"View contacts_clean deployed ({clean:,} de-duplicated contacts).")
    print("Run the MCP server on Fabric with:\n"
          f"  LEAD_FUNNEL_BACKEND=fabric FABRIC_SQL_ENDPOINT={args.sql_endpoint} "
          f"FABRIC_LAKEHOUSE={args.lakehouse} b2b-lead-funnel-mcp")


if __name__ == "__main__":
    main()
