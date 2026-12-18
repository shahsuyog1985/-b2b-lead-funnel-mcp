"""Translate the repo's SQL (written for DuckDB) into T-SQL for the Fabric SQL analytics endpoint.

The SQL files deliberately use only syntax both engines share. Two mechanical
differences remain, and this module is the only place they are handled:

* named parameters ``$name`` (DuckDB) become positional ``?`` markers for ODBC;
* ``DATEDIFF('minute', a, b)`` (quoted date part) becomes ``DATEDIFF(minute, a, b)``.

``CREATE VIEW`` also becomes ``CREATE OR ALTER VIEW`` so the view can be re-deployed.
"""

from __future__ import annotations

import re
from typing import Any

PARAM_RE = re.compile(r"\$([a-z_]+)")
_DATEDIFF_RE = re.compile(r"DATEDIFF\(\s*'(minute|hour|day)'\s*,", re.IGNORECASE)
_CREATE_VIEW_RE = re.compile(r"\bCREATE\s+VIEW\b", re.IGNORECASE)


def strip_comments(sql: str) -> str:
    """Remove ``--`` line comments (the SQL files never put ``--`` inside string literals)."""
    return "\n".join(line.split("--", 1)[0] for line in sql.splitlines())


def used_params(sql: str) -> list[str]:
    """Parameter names in order of appearance (with repeats), ignoring comments."""
    return PARAM_RE.findall(strip_comments(sql))


def to_tsql(sql: str, params: dict[str, Any]) -> tuple[str, list[Any]]:
    """Return T-SQL text with ``?`` markers and the positional values in matching order."""
    body = strip_comments(sql).strip().rstrip(";").strip()
    names = PARAM_RE.findall(body)
    missing = sorted(set(names) - params.keys())
    if missing:
        raise ValueError(f"Missing parameters: {missing}")
    body = PARAM_RE.sub("?", body)
    body = _DATEDIFF_RE.sub(lambda m: f"DATEDIFF({m.group(1).lower()},", body)
    body = _CREATE_VIEW_RE.sub("CREATE OR ALTER VIEW", body)
    return body, [params[n] for n in names]
