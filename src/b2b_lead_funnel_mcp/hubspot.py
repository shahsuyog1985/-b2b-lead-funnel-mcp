"""Optional: pull owners, companies, contacts and deals from a HubSpot account via the CRM v3 API.

Intended for a free HubSpot developer test account. It writes CSVs in exactly the same
layout as the synthetic generator, so the MCP server can point at them with
``LEAD_FUNNEL_DATA_DIR=data/hubspot``.

Auth: a private app (or service key) access token in ``HUBSPOT_ACCESS_TOKEN`` with the
``crm.objects.contacts.read``, ``crm.objects.companies.read``, ``crm.objects.deals.read``
and ``crm.objects.owners.read`` scopes. Never commit the token or the pulled data.

Mapping notes:
* Records created by ``hubspot_seed`` carry ``demo_*`` properties holding the synthetic
  history (HubSpot computes the native equivalents itself, so they can't be back-dated).
  When a record has them, they win over the native values.
* Otherwise native properties are used. HubSpot has no UTM fields on contacts or a "lost"
  lifecycle stage, so UTMs are parsed from ``hs_analytics_first_url``, and ``lost`` = an
  SQL/opportunity contact whose primary deal is closed lost (dated by the deal close
  date), or a contact with lead status ``UNQUALIFIED`` (undated).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .generate import REPS, write_csvs

API_BASE = "https://api.hubapi.com"
PAGE_SIZE = 100
MAX_RETRIES = 5

COMPANY_PROPERTIES = ["name", "domain", "industry", "numberofemployees", "annualrevenue",
                      "city", "state", "hubspot_owner_id", "createdate"]
CONTACT_PROPERTIES = [
    "firstname", "lastname", "email", "jobtitle", "associatedcompanyid",
    "hs_analytics_source", "hs_analytics_source_data_1", "hs_analytics_first_url",
    "lifecyclestage", "hs_lead_status", "hubspot_owner_id", "createdate",
    "hubspot_owner_assigneddate", "hs_sa_first_engagement_date",
    "hs_last_sales_activity_timestamp", "notes_last_updated",
    "hs_lifecyclestage_lead_date", "hs_lifecyclestage_marketingqualifiedlead_date",
    "hs_lifecyclestage_salesqualifiedlead_date", "hs_lifecyclestage_opportunity_date",
    "hs_lifecyclestage_customer_date",
]
DEAL_PROPERTIES = ["dealname", "amount", "dealstage", "pipeline", "createdate", "closedate",
                   "hubspot_owner_id", "closed_lost_reason"]
LIFECYCLE_MAP = {
    "subscriber": "lead", "lead": "lead", "other": "lead",
    "marketingqualifiedlead": "mql", "salesqualifiedlead": "sql",
    "opportunity": "opportunity", "customer": "won", "evangelist": "won",
}
# Read back the properties hubspot_seed writes (see hubspot_seed.DEMO_PROPERTIES).
DEMO_CONTACT = ["demo_record_id", "demo_email", "demo_lead_source", "demo_source_detail", "demo_utm_source",
                "demo_utm_medium", "demo_utm_campaign", "demo_lifecycle_stage", "demo_owner_id",
                "demo_created_at", "demo_owner_assigned_at", "demo_first_contacted_at", "demo_last_activity_at",
                *[f"demo_date_entered_{s}" for s in ("lead", "mql", "sql", "opportunity", "won", "lost")]]
DEMO_COMPANY = ["demo_record_id", "demo_industry", "demo_employee_band", "demo_owner_id", "demo_created_at"]
DEMO_DEAL = ["demo_record_id", "demo_owner_id", "demo_created_at"]
EMPLOYEE_BANDS = [(49, "1-49"), (199, "50-199"), (499, "200-499"), (999, "500-999")]


# ---------- pure mapping helpers (unit tested, no network) ----------

def hs_timestamp(value: str | None) -> str | None:
    """Convert a HubSpot ISO-8601 timestamp (UTC) or epoch-millis string to 'YYYY-MM-DD HH:MM:SS'."""
    if not value:
        return None
    if value.isdigit():
        moment = datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)
    else:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def hs_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def employee_band(count: Any) -> str | None:
    n = hs_int(count)
    if n is None:
        return None
    for upper, band in EMPLOYEE_BANDS:
        if n <= upper:
            return band
    return "1000+"


def utm_from_url(url: str | None) -> dict[str, str | None]:
    query = parse_qs(urlparse(url).query) if url else {}
    return {key: (query.get(key) or [None])[0] for key in ("utm_source", "utm_medium", "utm_campaign")}


def map_owner(owner: dict[str, Any]) -> dict[str, Any]:
    teams = owner.get("teams") or []
    return {
        "owner_id": hs_int(owner.get("id")),
        "first_name": owner.get("firstName"),
        "last_name": owner.get("lastName"),
        "email": owner.get("email"),
        "team": teams[0].get("name") if teams else None,
    }


def map_company(record: dict[str, Any]) -> dict[str, Any]:
    p = record.get("properties", {})
    demo = bool(p.get("demo_record_id"))
    return {
        "company_id": hs_int(record.get("id")),
        "name": p.get("name"),
        "domain": p.get("domain"),
        "industry": p.get("demo_industry") if demo else p.get("industry"),
        "employee_band": p.get("demo_employee_band") if demo else employee_band(p.get("numberofemployees")),
        "annual_revenue": hs_int(p.get("annualrevenue")),
        "city": p.get("city"),
        "state": p.get("state"),
        "hubspot_owner_id": hs_int(p.get("demo_owner_id") if demo else p.get("hubspot_owner_id")),
        "created_at": hs_timestamp(p.get("demo_created_at") if demo else p.get("createdate")),
    }


def _first_association(record: dict[str, Any], kind: str) -> int | None:
    results = record.get("associations", {}).get(kind, {}).get("results", [])
    return hs_int(results[0]["id"]) if results else None


def map_deal(record: dict[str, Any]) -> dict[str, Any]:
    p = record.get("properties", {})
    demo = bool(p.get("demo_record_id"))
    close = hs_timestamp(p.get("closedate"))
    return {
        "deal_id": hs_int(record.get("id")),
        "deal_name": p.get("dealname"),
        "company_id": _first_association(record, "companies"),
        "primary_contact_id": _first_association(record, "contacts"),
        "hubspot_owner_id": hs_int(p.get("demo_owner_id") if demo else p.get("hubspot_owner_id")),
        "pipeline": p.get("pipeline"),
        "dealstage": p.get("dealstage"),
        "amount": p.get("amount") or None,
        "created_at": hs_timestamp(p.get("demo_created_at") if demo else p.get("createdate")),
        "close_date": close[:10] if close else None,
        "closed_lost_reason": p.get("closed_lost_reason") or None,
    }


def map_contact(record: dict[str, Any], lost_on: dict[int, str | None] | None = None) -> dict[str, Any]:
    """Map a HubSpot contact. ``lost_on`` maps contact id -> close date of a closed-lost deal."""
    p = record.get("properties", {})
    contact_id = hs_int(record.get("id"))
    if p.get("demo_record_id"):
        return _map_demo_contact(contact_id, p)
    stage = LIFECYCLE_MAP.get((p.get("lifecyclestage") or "").lower(), "lead")
    date_lost = None
    lost_on = lost_on or {}
    if stage in ("sql", "opportunity") and contact_id in lost_on:
        stage, date_lost = "lost", lost_on[contact_id]
    elif p.get("hs_lead_status") == "UNQUALIFIED" and stage != "won":
        stage = "lost"
    created = hs_timestamp(p.get("createdate"))
    last_activity = max(
        (t for t in (hs_timestamp(p.get("hs_last_sales_activity_timestamp")),
                     hs_timestamp(p.get("notes_last_updated"))) if t),
        default=None,
    )
    return {
        "contact_id": contact_id,
        "first_name": p.get("firstname"),
        "last_name": p.get("lastname"),
        "email": p.get("email"),
        "job_title": p.get("jobtitle"),
        "company_id": hs_int(p.get("associatedcompanyid")),
        "lead_source": p.get("hs_analytics_source"),
        "source_detail": p.get("hs_analytics_source_data_1"),
        **utm_from_url(p.get("hs_analytics_first_url")),
        "lifecycle_stage": stage,
        "hubspot_owner_id": hs_int(p.get("hubspot_owner_id")),
        "created_at": created,
        "owner_assigned_at": hs_timestamp(p.get("hubspot_owner_assigneddate")),
        "first_contacted_at": hs_timestamp(p.get("hs_sa_first_engagement_date")),
        "last_activity_at": last_activity,
        "date_entered_lead": hs_timestamp(p.get("hs_lifecyclestage_lead_date")) or created,
        "date_entered_mql": hs_timestamp(p.get("hs_lifecyclestage_marketingqualifiedlead_date")),
        "date_entered_sql": hs_timestamp(p.get("hs_lifecyclestage_salesqualifiedlead_date")),
        "date_entered_opportunity": hs_timestamp(p.get("hs_lifecyclestage_opportunity_date")),
        "date_entered_won": hs_timestamp(p.get("hs_lifecyclestage_customer_date")),
        "date_entered_lost": f"{date_lost} 00:00:00" if date_lost else None,
    }


def _map_demo_contact(contact_id: int | None, p: dict[str, Any]) -> dict[str, Any]:
    return {
        "contact_id": contact_id,
        "first_name": p.get("firstname"),
        "last_name": p.get("lastname"),
        "email": p.get("demo_email") or p.get("email"),
        "job_title": p.get("jobtitle"),
        "company_id": hs_int(p.get("associatedcompanyid")),
        "lead_source": p.get("demo_lead_source"),
        "source_detail": p.get("demo_source_detail"),
        "utm_source": p.get("demo_utm_source"),
        "utm_medium": p.get("demo_utm_medium"),
        "utm_campaign": p.get("demo_utm_campaign"),
        "lifecycle_stage": p.get("demo_lifecycle_stage"),
        "hubspot_owner_id": hs_int(p.get("demo_owner_id")),
        "created_at": hs_timestamp(p.get("demo_created_at")),
        "owner_assigned_at": hs_timestamp(p.get("demo_owner_assigned_at")),
        "first_contacted_at": hs_timestamp(p.get("demo_first_contacted_at")),
        "last_activity_at": hs_timestamp(p.get("demo_last_activity_at")),
        **{f"date_entered_{s}": hs_timestamp(p.get(f"demo_date_entered_{s}"))
           for s in ("lead", "mql", "sql", "opportunity", "won", "lost")},
    }


def synthetic_owners() -> list[dict[str, Any]]:
    """The fictional reps referenced by demo_owner_id (HubSpot owners must be real users)."""
    return [{"owner_id": r.owner_id, "first_name": r.first_name, "last_name": r.last_name,
             "email": f"{r.first_name.lower()}.{r.last_name.lower()}@distributor.example", "team": r.team}
            for r in REPS]


# ---------- API access ----------

class HubSpotError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HubSpot API error {status}: {message}")
        self.status = status
        self.message = message


class HubSpotClient:
    def __init__(self, token: str) -> None:
        import requests  # optional dependency: pip install .[hubspot]

        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {token}"})

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None,
                 json: dict[str, Any] | None = None) -> dict[str, Any]:
        for attempt in range(MAX_RETRIES):
            response = self.session.request(method, f"{API_BASE}{path}", params=params, json=json, timeout=60)
            if response.status_code == 429 or response.status_code >= 500:  # back off and retry
                time.sleep(float(response.headers.get("Retry-After", 2 ** attempt)))
                continue
            if response.status_code >= 400:
                try:
                    message = response.json().get("message", response.text)
                except ValueError:
                    message = response.text
                raise HubSpotError(response.status_code, message)
            return response.json() if response.content else {}
        raise HubSpotError(429, f"HubSpot kept rate limiting {path}; try again later.")

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        return self._request("GET", path, params=params)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", path, json=body)

    def paginate(self, path: str, params: dict[str, Any]) -> Iterator[dict[str, Any]]:
        params = {**params, "limit": PAGE_SIZE}
        while True:
            page = self._get(path, params)
            yield from page.get("results", [])
            after = page.get("paging", {}).get("next", {}).get("after")
            if not after:
                return
            params["after"] = after

    def objects(self, kind: str, properties: list[str], associations: list[str] | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"properties": ",".join(properties), "archived": "false"}
        if associations:
            params["associations"] = ",".join(associations)
        return list(self.paginate(f"/crm/v3/objects/{kind}", params))


def pull(client: HubSpotClient) -> dict[str, list[dict[str, Any]]]:
    owners = [map_owner(o) for o in client.paginate("/crm/v3/owners", {})]
    companies = [map_company(c) for c in client.objects("companies", COMPANY_PROPERTIES + DEMO_COMPANY)]
    deals = [map_deal(d) for d in client.objects("deals", DEAL_PROPERTIES + DEMO_DEAL, ["contacts", "companies"])]
    lost_on = {d["primary_contact_id"]: d["close_date"] for d in deals
               if d["dealstage"] == "closedlost" and d["primary_contact_id"]}
    raw_contacts = client.objects("contacts", CONTACT_PROPERTIES + DEMO_CONTACT)
    contacts = [map_contact(c, lost_on) for c in raw_contacts]
    if any(c.get("properties", {}).get("demo_owner_id") for c in raw_contacts):
        real_ids = {o["owner_id"] for o in owners}
        owners += [o for o in synthetic_owners() if o["owner_id"] not in real_ids]
    return {"owners": owners, "companies": companies, "contacts": contacts, "deals": deals}


def main() -> None:
    parser = argparse.ArgumentParser(description="Pull CRM objects from a HubSpot test account into CSVs.")
    parser.add_argument("--out", type=Path, default=Path("data/hubspot"))
    args = parser.parse_args()
    token = os.getenv("HUBSPOT_ACCESS_TOKEN")
    if not token:
        sys.exit("Set HUBSPOT_ACCESS_TOKEN to a private app token from your HubSpot developer test account.")
    tables = pull(HubSpotClient(token))
    write_csvs(tables, args.out)
    for name, rows in tables.items():
        print(f"{name:<10} {len(rows):>6,} rows -> {args.out / (name + '.csv')}")
    print(f"Run the server on this data with: LEAD_FUNNEL_DATA_DIR={args.out} b2b-lead-funnel-mcp")


if __name__ == "__main__":
    main()
