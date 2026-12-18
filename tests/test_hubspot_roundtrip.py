"""Seed the synthetic data into a fake HubSpot, pull it back, and check nothing was lost."""

from pathlib import Path

import pytest

from b2b_lead_funnel_mcp.analytics import LeadFunnel
from b2b_lead_funnel_mcp.generate import generate, write_csvs
from b2b_lead_funnel_mcp.hubspot import pull
from b2b_lead_funnel_mcp.hubspot_seed import Seeder

from .fake_hubspot import FakeHubSpot


def _quiet(_: str) -> None:
    pass


@pytest.fixture(scope="module")
def seeded() -> FakeHubSpot:
    fake = FakeHubSpot()
    Seeder(fake, log=_quiet).seed(generate())
    return fake


@pytest.fixture(scope="module")
def pulled(seeded: FakeHubSpot, tmp_path_factory: pytest.TempPathFactory) -> LeadFunnel:
    out = tmp_path_factory.mktemp("hubspot")
    write_csvs(pull(seeded), out)
    return LeadFunnel(out)


@pytest.fixture(scope="module")
def local() -> LeadFunnel:
    return LeadFunnel()


def test_every_record_was_created(seeded: FakeHubSpot) -> None:
    tables = generate()
    assert {k: len(v) for k, v in seeded.records.items()} == {
        "companies": len(tables["companies"]), "contacts": len(tables["contacts"]), "deals": len(tables["deals"])}


def test_duplicates_kept_without_native_email(seeded: FakeHubSpot) -> None:
    no_email = [r for r in seeded.records["contacts"].values() if "email" not in r["properties"]]
    assert len(no_email) == 75
    assert all(r["properties"]["demo_email"] for r in no_email)


@pytest.mark.parametrize(
    "method,kwargs",
    [
        ("leads_by_source_campaign", {"limit": 500}),
        ("stage_conversion", {}),
        ("speed_to_lead_by_rep", {}),
        ("funnel_by_channel", {}),
        ("data_quality", {}),
    ],
)
def test_round_trip_preserves_analysis(pulled: LeadFunnel, local: LeadFunnel, method: str, kwargs: dict) -> None:
    assert getattr(pulled, method)(**kwargs) == getattr(local, method)(**kwargs)


def test_round_trip_preserves_stalled_leads(pulled: LeadFunnel, local: LeadFunnel) -> None:
    def strip_ids(rows: list[dict]) -> list[dict]:
        return sorted((tuple((k, v) for k, v in r.items() if k != "contact_id") for r in rows), key=str)

    assert strip_ids(pulled.stalled_leads(limit=500)) == strip_ids(local.stalled_leads(limit=500))


def test_seed_refuses_to_run_twice(seeded: FakeHubSpot) -> None:
    with pytest.raises(SystemExit, match="--purge"):
        Seeder(seeded, log=_quiet).seed(generate())


def test_portal_id_must_be_confirmed() -> None:
    seeder = Seeder(FakeHubSpot(), log=_quiet)
    with pytest.raises(SystemExit, match="--portal-id 4242"):
        seeder.check_account(None)
    with pytest.raises(SystemExit):
        seeder.check_account(1)
    seeder.check_account(4242)


def test_warns_on_non_test_account() -> None:
    messages: list[str] = []
    Seeder(FakeHubSpot(account_type="STANDARD"), log=messages.append).check_account(4242)
    assert any("WARNING" in m for m in messages)


def test_rejected_emails_fall_back_to_demo_email(tmp_path: Path) -> None:
    fake = FakeHubSpot(reject_example_emails=True)
    Seeder(fake, log=_quiet).seed(generate(seed=3, n_companies=30, n_contacts=150))
    assert all("email" not in r["properties"] for r in fake.records["contacts"].values())
    write_csvs(pull(fake), tmp_path)
    assert LeadFunnel(tmp_path).dataset_info()["row_counts"]["contacts"] == len(fake.records["contacts"])


def test_purge_removes_everything() -> None:
    fake = FakeHubSpot()
    seeder = Seeder(fake, log=_quiet)
    seeder.seed(generate(seed=5, n_companies=20, n_contacts=120))
    counts = seeder.purge()
    assert counts["contacts"] > 100 and all(not v for v in fake.records.values())
    assert seeder.seeded_count() == 0
