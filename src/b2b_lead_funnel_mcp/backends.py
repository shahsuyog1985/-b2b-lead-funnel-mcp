"""Query backends: local DuckDB (default) and the Microsoft Fabric SQL analytics endpoint.

Both run the same SQL files. A backend only knows how to execute one statement with
bound parameters and return column names plus rows.
"""

from __future__ import annotations

import os
import re
import struct
import tempfile
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any, Protocol

from . import generate
from .dialect import to_tsql, used_params

TABLES = ("owners", "companies", "contacts", "deals")
_REPO_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "synthetic"
_FABRIC_HOST_RE = re.compile(r"^[a-z0-9-]+\.datawarehouse\.fabric\.microsoft\.com$")
_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ -]{0,127}$")
SQL_COPT_SS_ACCESS_TOKEN = 1256  # ODBC pre-connect attribute for an Entra ID access token


def read_sql(filename: str) -> str:
    """Return the text of a packaged SQL file."""
    return resources.files(__package__).joinpath("sql", filename).read_text(encoding="utf-8")


class Backend(Protocol):
    description: str

    def run(self, sql: str, params: dict[str, Any]) -> tuple[list[str], list[tuple[Any, ...]]]: ...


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


class DuckDBBackend:
    """Load the CRM CSVs into an in-memory DuckDB database."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        import duckdb

        self.data_dir = resolve_data_dir(data_dir)
        self.description = f"duckdb (in memory) loaded from {self.data_dir}"
        self.con = duckdb.connect(":memory:")
        self.con.execute(read_sql("00_schema.sql"))
        for table in TABLES:
            csv_path = str(self.data_dir / f"{table}.csv").replace("'", "''")
            # COPY into the typed tables; empty CSV cells load as NULL.
            self.con.execute(f"COPY {table} FROM '{csv_path}' (HEADER)")
        self.con.execute(read_sql("00_contacts_clean.sql"))

    def run(self, sql: str, params: dict[str, Any]) -> tuple[list[str], list[tuple[Any, ...]]]:
        names = set(used_params(sql))
        missing = sorted(names - params.keys())
        if missing:
            raise ValueError(f"Missing parameters: {missing}")
        cursor = self.con.execute(sql, {k: v for k, v in params.items() if k in names})
        return [d[0] for d in cursor.description], cursor.fetchall()


class TSqlBackend:
    """Run the SQL files as T-SQL over ODBC. ``connect`` returns a new pyodbc connection."""

    def __init__(self, connect: Callable[[], Any], description: str) -> None:
        self._connect = connect
        self.description = description

    def run(self, sql: str, params: dict[str, Any]) -> tuple[list[str], list[tuple[Any, ...]]]:
        text, values = to_tsql(sql, params)
        conn = self._connect()
        try:
            cursor = conn.cursor()
            cursor.execute(text, values)
            if cursor.description is None:  # DDL such as CREATE OR ALTER VIEW
                conn.commit()
                return [], []
            return [d[0] for d in cursor.description], [tuple(r) for r in cursor.fetchall()]
        finally:
            conn.close()


def interactive_credential() -> Any:
    """Sign in as yourself: reuse an Azure CLI login if there is one, else open a browser."""
    from azure.identity import AzureCliCredential, ChainedTokenCredential, InteractiveBrowserCredential

    return ChainedTokenCredential(AzureCliCredential(), InteractiveBrowserCredential())


def validate_fabric_target(sql_endpoint: str, lakehouse: str) -> None:
    if not _FABRIC_HOST_RE.fullmatch(sql_endpoint or ""):
        raise ValueError("FABRIC_SQL_ENDPOINT must look like <id>.datawarehouse.fabric.microsoft.com")
    if not _NAME_RE.fullmatch(lakehouse or ""):
        raise ValueError("FABRIC_LAKEHOUSE must be the lakehouse name (letters, digits, _, -, space).")


def fabric_backend(sql_endpoint: str | None = None, lakehouse: str | None = None,
                   credential: Any = None) -> TSqlBackend:
    """Backend for a Fabric lakehouse's SQL analytics endpoint, signed in interactively."""
    import pyodbc

    sql_endpoint = sql_endpoint or os.getenv("FABRIC_SQL_ENDPOINT", "")
    lakehouse = lakehouse or os.getenv("FABRIC_LAKEHOUSE", "")
    validate_fabric_target(sql_endpoint, lakehouse)
    credential = credential or interactive_credential()
    conn_str = (
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={sql_endpoint},1433;DATABASE={lakehouse};Encrypt=yes;TrustServerCertificate=no"
    )

    def connect() -> Any:
        # A fresh token per connection; azure-identity caches and refreshes it.
        token = credential.get_token("https://database.windows.net/.default").token.encode("utf-16-le")
        return pyodbc.connect(conn_str, attrs_before={
            SQL_COPT_SS_ACCESS_TOKEN: struct.pack(f"<I{len(token)}s", len(token), token)})

    return TSqlBackend(connect, f"fabric sql endpoint {sql_endpoint} / {lakehouse}")


def backend_from_env() -> Backend:
    kind = os.getenv("LEAD_FUNNEL_BACKEND", "duckdb").lower()
    if kind == "duckdb":
        return DuckDBBackend()
    if kind == "fabric":
        return fabric_backend()
    raise ValueError("LEAD_FUNNEL_BACKEND must be 'duckdb' or 'fabric'.")
