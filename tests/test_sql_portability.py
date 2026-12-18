"""Guard the 'portable SQL' promise: no DuckDB-only syntax beyond the documented exceptions.

Documented exceptions (see README, "Moving to Microsoft Fabric"): $named parameters,
LIMIT, and DATEDIFF('part', ...) with a quoted date part.
"""

import re
from importlib import resources

import pytest

SQL_DIR = resources.files("b2b_lead_funnel_mcp").joinpath("sql")
SQL_FILES = sorted(p.name for p in SQL_DIR.iterdir() if p.name.endswith(".sql"))

FORBIDDEN = {
    "postgres-style cast": r"::",
    "string concat operator": r"\|\|",
    "QUALIFY": r"\bQUALIFY\b",
    "aggregate FILTER clause": r"\bFILTER\s*\(",
    "ILIKE": r"\bILIKE\b",
    "DuckDB date functions": r"\b(date_diff|date_trunc|strftime|epoch)\s*\(",
    "GROUP BY ALL": r"GROUP BY ALL",
    "boolean literal": r"\b(TRUE|FALSE)\b",
    "DOUBLE type": r"\bDOUBLE\b",
    "string formatting placeholder": r"\{[a-z_]*\}|%s",
}


def test_all_numbered_queries_present() -> None:
    assert SQL_FILES == [
        "00_schema.sql", "01_leads_by_source_campaign.sql", "02_stage_conversion.sql",
        "03_speed_to_lead_by_rep.sql", "04_stalled_leads.sql", "05_funnel_by_channel.sql",
        "06_data_quality.sql",
    ]


@pytest.mark.parametrize("filename", SQL_FILES)
def test_no_dialect_specific_syntax(filename: str) -> None:
    code = "\n".join(
        line.split("--", 1)[0] for line in SQL_DIR.joinpath(filename).read_text().splitlines()
    )
    for label, pattern in FORBIDDEN.items():
        assert not re.search(pattern, code, re.IGNORECASE), f"{filename}: {label}"
    for match in re.finditer(r"DATEDIFF\(\s*([^,]+),", code, re.IGNORECASE):
        assert match.group(1).strip() in ("'minute'", "'hour'", "'day'"), match.group(0)
