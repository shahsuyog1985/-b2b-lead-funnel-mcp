"""Seed the synthetic CRM data into a HubSpot developer test account (and remove it again).

Why custom ``demo_*`` properties: HubSpot calculates most of the fields this funnel
analysis needs itself: original source, lifecycle "date entered" stamps, first
engagement and owner assignment dates. An API client can't back-date them. Owners
are real HubSpot users, so the eight fictional reps can't be created either. The seed
therefore:

* fills HubSpot's own writable properties where they exist (names, email, job title,
  domain, deal name / amount / stage / close date, lifecycle stage), so records look
  normal in the HubSpot UI;
* stores the synthetic history in a "Lead funnel demo (synthetic)" property group
  (``demo_*``), which ``hubspot.pull()`` reads back in preference to native values;
* creates company, contact and deal associations, resolving the association type IDs
  from the account at runtime instead of hard-coding them.

HubSpot keeps contact emails unique, so duplicate contacts (same email, different
casing) are created without a native email and keep the raw address in ``demo_email``.
That way the data quality checks still see them.

Safety: the seed only runs after you confirm the target account's portal ID, refuses
to run twice, and ``--purge`` archives every record it created (identified by
``demo_record_id``). Use a developer test account, never a production portal.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from typing import Any

from .generate import generate
from .hubspot import HubSpotClient, HubSpotError, hs_int

GROUP = "lead_funnel_demo"
GROUP_LABEL = "Lead funnel demo (synthetic)"
BATCH = 100
SAFE_ACCOUNT_TYPES = {"DEVELOPER_TEST", "SANDBOX", "STANDARD_SANDBOX", "DEVELOPMENT_SANDBOX"}

_STAGE_DATES = [f"demo_date_entered_{s}" for s in ("lead", "mql", "sql", "opportunity", "won", "lost")]
# property name -> HubSpot (type, fieldType)
DEMO_PROPERTIES: dict[str, dict[str, tuple[str, str]]] = {
    "contacts": {
        "demo_record_id": ("number", "number"),
        "demo_email": ("string", "text"),
        "demo_lead_source": ("string", "text"),
        "demo_source_detail": ("string", "text"),
        "demo_utm_source": ("string", "text"),
        "demo_utm_medium": ("string", "text"),
        "demo_utm_campaign": ("string", "text"),
        "demo_lifecycle_stage": ("string", "text"),
        "demo_owner_id": ("number", "number"),
        "demo_created_at": ("datetime", "date"),
        "demo_owner_assigned_at": ("datetime", "date"),
        "demo_first_contacted_at": ("datetime", "date"),
        "demo_last_activity_at": ("datetime", "date"),
        **{name: ("datetime", "date") for name in _STAGE_DATES},
    },
    "companies": {
        "demo_record_id": ("number", "number"),
        "demo_industry": ("string", "text"),
        "demo_employee_band": ("string", "text"),
        "demo_owner_id": ("number", "number"),
        "demo_created_at": ("datetime", "date"),
    },
    "deals": {
        "demo_record_id": ("number", "number"),
        "demo_owner_id": ("number", "number"),
        "demo_created_at": ("datetime", "date"),
    },
}
_PREFIX = {"companies": "company", "contacts": "contact", "deals": "deal"}
NATIVE_LIFECYCLE = {"lead": "lead", "mql": "marketingqualifiedlead", "sql": "salesqualifiedlead",
                    "opportunity": "opportunity", "won": "customer"}


def hs_datetime(value: str | None) -> str | None:
    """'YYYY-MM-DD HH:MM:SS' (UTC) -> HubSpot ISO-8601 datetime string."""
    if not value:
        return None
    moment = datetime.fromisoformat(value).replace(tzinfo=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _clean(props: dict[str, Any]) -> dict[str, str]:
    """HubSpot property values are strings; drop empties rather than sending nulls."""
    return {k: str(v) for k, v in props.items() if v not in (None, "")}


def company_input(row: dict[str, Any]) -> dict[str, Any]:
    return {"objectWriteTraceId": f"company-{row['company_id']}", "properties": _clean({
        "name": row["name"], "domain": row["domain"], "city": row["city"], "state": row["state"],
        "annualrevenue": row["annual_revenue"],
        "demo_record_id": row["company_id"], "demo_industry": row["industry"],
        "demo_employee_band": row["employee_band"], "demo_owner_id": row["hubspot_owner_id"],
        "demo_created_at": hs_datetime(row["created_at"]),
    })}


def contact_input(row: dict[str, Any], native_email: bool) -> dict[str, Any]:
    props = {
        "firstname": row["first_name"], "lastname": row["last_name"], "jobtitle": row["job_title"],
        "email": row["email"].strip().lower() if native_email else None,
        "lifecyclestage": NATIVE_LIFECYCLE.get(row["lifecycle_stage"]),
        "demo_record_id": row["contact_id"], "demo_email": row["email"],
        "demo_lead_source": row["lead_source"], "demo_source_detail": row["source_detail"],
        "demo_utm_source": row["utm_source"], "demo_utm_medium": row["utm_medium"],
        "demo_utm_campaign": row["utm_campaign"], "demo_lifecycle_stage": row["lifecycle_stage"],
        "demo_owner_id": row["hubspot_owner_id"],
        "demo_created_at": hs_datetime(row["created_at"]),
        "demo_owner_assigned_at": hs_datetime(row["owner_assigned_at"]),
        "demo_first_contacted_at": hs_datetime(row["first_contacted_at"]),
        "demo_last_activity_at": hs_datetime(row["last_activity_at"]),
        **{f"demo_date_entered_{s}": hs_datetime(row[f"date_entered_{s}"])
           for s in ("lead", "mql", "sql", "opportunity", "won", "lost")},
    }
    return {"objectWriteTraceId": f"contact-{row['contact_id']}", "properties": _clean(props)}


def deal_input(row: dict[str, Any]) -> dict[str, Any]:
    close = f"{row['close_date']} 00:00:00" if row["close_date"] else None
    return {"objectWriteTraceId": f"deal-{row['deal_id']}", "properties": _clean({
        "dealname": row["deal_name"], "amount": row["amount"], "pipeline": row["pipeline"],
        "dealstage": row["dealstage"], "closedate": hs_datetime(close),
        "closed_lost_reason": row["closed_lost_reason"],
        "demo_record_id": row["deal_id"], "demo_owner_id": row["hubspot_owner_id"],
        "demo_created_at": hs_datetime(row["created_at"]),
    })}


def _association(to_id: str, type_id: int) -> dict[str, Any]:
    return {"to": {"id": to_id}, "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": type_id}]}


def _chunks(items: list[Any], size: int = BATCH) -> Iterator[list[Any]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


class Seeder:
    def __init__(self, client: HubSpotClient, log: Callable[[str], None] = print) -> None:
        self.client = client
        self.log = log

    # ----- account checks -----
    def account(self) -> dict[str, Any]:
        return self.client._get("/account-info/v3/details", {})

    def check_account(self, confirm_portal_id: int | None) -> None:
        info = self.account()
        portal, kind = info.get("portalId"), info.get("accountType", "unknown")
        self.log(f"Connected to HubSpot portal {portal} (account type: {kind})")
        if confirm_portal_id is None or int(confirm_portal_id) != int(portal):
            raise SystemExit(f"Refusing to write: re-run with --portal-id {portal} to confirm this is your test account.")
        if kind not in SAFE_ACCOUNT_TYPES:
            self.log(f"WARNING: account type {kind!r} does not look like a test account or sandbox.")

    def seeded_count(self) -> int:
        body = {"filterGroups": [{"filters": [{"propertyName": "demo_record_id", "operator": "HAS_PROPERTY"}]}],
                "limit": 1}
        try:
            return int(self.client.post("/crm/v3/objects/contacts/search", body).get("total", 0))
        except HubSpotError as exc:
            if exc.status == 400:  # the property does not exist yet: never seeded
                return 0
            raise

    # ----- schema -----
    def ensure_properties(self) -> None:
        for kind, props in DEMO_PROPERTIES.items():
            self._create_ignoring_conflict(f"/crm/v3/properties/{kind}/groups",
                                           {"name": GROUP, "label": GROUP_LABEL})
            for name, (ptype, field) in props.items():
                label = name.removeprefix("demo_").replace("_", " ").capitalize() + " (demo)"
                self._create_ignoring_conflict(f"/crm/v3/properties/{kind}", {
                    "name": name, "label": label, "type": ptype, "fieldType": field, "groupName": GROUP})

    def _create_ignoring_conflict(self, path: str, body: dict[str, Any]) -> None:
        try:
            self.client.post(path, body)
        except HubSpotError as exc:
            if exc.status != 409:  # 409 = already exists
                raise

    def association_type(self, from_kind: str, to_kind: str) -> int:
        """Pick the 'Primary' association type if the pair has one, else the unlabeled default."""
        labels = self.client._get(f"/crm/v4/associations/{from_kind}/{to_kind}/labels", {}).get("results", [])
        defined = [r for r in labels if r.get("category") == "HUBSPOT_DEFINED"]
        for wanted in ("Primary", None):
            for r in defined:
                if r.get("label") == wanted:
                    return int(r["typeId"])
        raise RuntimeError(f"No HubSpot-defined association type from {from_kind} to {to_kind}.")

    # ----- records -----
    def batch_create(self, kind: str, inputs: list[dict[str, Any]],
                     fallback: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> dict[str, str]:
        """Create records 100 at a time; return objectWriteTraceId -> HubSpot id."""
        ids: dict[str, str] = {}
        for n, chunk in enumerate(_chunks(inputs), start=1):
            try:
                result = self.client.post(f"/crm/v3/objects/{kind}/batch/create", {"inputs": chunk})
            except HubSpotError as exc:
                if not (fallback and exc.status in (400, 409) and "email" in exc.message.lower()):
                    raise
                self.log(f"  {kind} batch {n}: HubSpot rejected an email ({exc.message[:80]}); "
                         "retrying with emails kept only in demo_email")
                result = self.client.post(f"/crm/v3/objects/{kind}/batch/create",
                                          {"inputs": [fallback(i) for i in chunk]})
            for record in result.get("results", []):
                trace = record.get("objectWriteTraceId") or (
                    f"{_PREFIX[kind]}-{hs_int(record['properties']['demo_record_id'])}")
                ids[trace] = record["id"]
            self.log(f"  {kind}: {min(n * BATCH, len(inputs)):,}/{len(inputs):,}")
            time.sleep(0.15)  # stay well under the burst limit
        missing = len(inputs) - len(ids)
        if missing:
            raise RuntimeError(f"{missing} {kind} were not created; check the HubSpot response.")
        return ids

    def seed(self, tables: dict[str, list[dict[str, Any]]]) -> dict[str, int]:
        if self.seeded_count():
            raise SystemExit("This account already holds seeded demo records. Run with --purge first.")
        self.log("Creating demo property group and properties ...")
        self.ensure_properties()
        contact_to_company = self.association_type("contacts", "companies")
        deal_to_contact = self.association_type("deals", "contacts")
        deal_to_company = self.association_type("deals", "companies")

        self.log("Creating companies ...")
        company_ids = self.batch_create("companies", [company_input(r) for r in tables["companies"]])

        self.log("Creating contacts ...")
        seen: set[str] = set()
        contact_inputs = []
        for row in tables["contacts"]:
            key = row["email"].strip().lower()
            item = contact_input(row, native_email=key not in seen)
            seen.add(key)
            if row["company_id"]:
                item["associations"] = [_association(company_ids[f"company-{row['company_id']}"], contact_to_company)]
            contact_inputs.append(item)

        def without_email(item: dict[str, Any]) -> dict[str, Any]:
            return {**item, "properties": {k: v for k, v in item["properties"].items() if k != "email"}}

        contact_ids = self.batch_create("contacts", contact_inputs, fallback=without_email)

        self.log("Creating deals ...")
        deal_inputs = []
        for row in tables["deals"]:
            item = deal_input(row)
            links = [_association(company_ids[f"company-{row['company_id']}"], deal_to_company)]
            if row["primary_contact_id"]:
                links.append(_association(contact_ids[f"contact-{row['primary_contact_id']}"], deal_to_contact))
            item["associations"] = links
            deal_inputs.append(item)
        self.batch_create("deals", deal_inputs)
        return {"companies": len(company_ids), "contacts": len(contact_ids), "deals": len(deal_inputs)}

    def purge(self) -> dict[str, int]:
        """Archive every record carrying demo_record_id (deals first, then contacts, then companies)."""
        counts = {}
        for kind in ("deals", "contacts", "companies"):
            ids: list[str] = []
            body: dict[str, Any] = {
                "filterGroups": [{"filters": [{"propertyName": "demo_record_id", "operator": "HAS_PROPERTY"}]}],
                "properties": ["demo_record_id"], "limit": 200}
            while True:
                try:
                    page = self.client.post(f"/crm/v3/objects/{kind}/search", body)
                except HubSpotError as exc:
                    if exc.status == 400:
                        break  # property never created
                    raise
                ids += [r["id"] for r in page.get("results", [])]
                after = page.get("paging", {}).get("next", {}).get("after")
                if not after:
                    break
                body["after"] = after
                time.sleep(0.25)  # the search API allows a few requests per second
            for chunk in _chunks(ids):
                self.client.post(f"/crm/v3/objects/{kind}/batch/archive", {"inputs": [{"id": i} for i in chunk]})
            counts[kind] = len(ids)
            self.log(f"Archived {len(ids):,} {kind}")
        return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed synthetic lead funnel data into a HubSpot test account.")
    parser.add_argument("--portal-id", type=int, help="your test account's portal ID, to confirm the target")
    parser.add_argument("--purge", action="store_true", help="archive all previously seeded demo records")
    args = parser.parse_args()
    token = os.getenv("HUBSPOT_ACCESS_TOKEN")
    if not token:
        sys.exit("Set HUBSPOT_ACCESS_TOKEN to an access token for your HubSpot developer test account.")
    seeder = Seeder(HubSpotClient(token))
    seeder.check_account(args.portal_id)
    if args.purge:
        seeder.purge()
        return
    created = seeder.seed(generate())
    print(f"Seeded {created}. HubSpot's search index can take a minute to catch up.")
    print("Next: b2b-lead-funnel-hubspot-pull --out data/hubspot")


if __name__ == "__main__":
    main()
