import csv
from datetime import datetime
from pathlib import Path

from b2b_lead_funnel_mcp import generate

REPO_DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"


def test_generator_is_deterministic() -> None:
    assert generate.generate(seed=7, n_companies=50, n_contacts=200) == generate.generate(
        seed=7, n_companies=50, n_contacts=200
    )


def test_committed_csvs_match_generator(tmp_path: Path) -> None:
    generate.write_csvs(generate.generate(), tmp_path)
    for table in ("owners", "companies", "contacts", "deals"):
        assert (tmp_path / f"{table}.csv").read_text() == (REPO_DATA / f"{table}.csv").read_text(), (
            f"data/synthetic/{table}.csv is stale: run b2b-lead-funnel-generate"
        )


def test_only_reserved_example_domains() -> None:
    tables = generate.generate()
    emails = [r["email"] for r in tables["contacts"]] + [r["email"] for r in tables["owners"]]
    assert all(e.strip().lower().endswith(".example") for e in emails)
    assert all(c["domain"].endswith(".example") for c in tables["companies"])


def test_no_timestamps_after_as_of() -> None:
    for row in generate.generate()["contacts"]:
        for key, value in row.items():
            if key.endswith("_at") or key.startswith("date_entered_"):
                if value:
                    assert datetime.fromisoformat(value) <= generate.AS_OF, (key, value)


def test_data_quality_issues_are_planted() -> None:
    contacts = generate.generate()["contacts"]
    tracked = [c for c in contacts if c["lead_source"] in ("PAID_SEARCH", "PAID_SOCIAL", "EMAIL_MARKETING")]
    assert any(c["utm_campaign"] is None for c in tracked)
    keys = [c["email"].strip().lower() for c in contacts]
    assert len(keys) > len(set(keys))
    assert any(c["hubspot_owner_id"] is None for c in contacts)


def test_csv_null_cells_are_empty(tmp_path: Path) -> None:
    generate.write_csvs(generate.generate(seed=1, n_companies=20, n_contacts=50), tmp_path)
    with (tmp_path / "contacts.csv").open() as fh:
        rows = list(csv.DictReader(fh))
    assert "None" not in {v for row in rows for v in row.values()}
