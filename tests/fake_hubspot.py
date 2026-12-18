"""A small in-memory stand-in for the HubSpot CRM v3/v4 endpoints the seed and pull use.

It enforces the behaviors that matter for correctness:

* unknown properties are rejected;
* contact emails are unique (case-insensitive);
* batch results come back in a different order than the inputs;
* search on a property that doesn't exist yet fails;
* list endpoints paginate.
"""

from __future__ import annotations

import random
import re
from typing import Any

from b2b_lead_funnel_mcp.hubspot import HubSpotClient, HubSpotError

NATIVE = {
    "companies": {"name", "domain", "industry", "numberofemployees", "annualrevenue", "city", "state",
                  "hubspot_owner_id", "createdate"},
    "contacts": {"firstname", "lastname", "email", "jobtitle", "associatedcompanyid", "lifecyclestage",
                 "hs_lead_status", "hubspot_owner_id", "createdate", "hs_analytics_source",
                 "hs_analytics_source_data_1", "hs_analytics_first_url", "hubspot_owner_assigneddate",
                 "hs_sa_first_engagement_date", "hs_last_sales_activity_timestamp", "notes_last_updated",
                 "hs_lifecyclestage_lead_date", "hs_lifecyclestage_marketingqualifiedlead_date",
                 "hs_lifecyclestage_salesqualifiedlead_date", "hs_lifecyclestage_opportunity_date",
                 "hs_lifecyclestage_customer_date"},
    "deals": {"dealname", "amount", "dealstage", "pipeline", "createdate", "closedate", "hubspot_owner_id",
              "closed_lost_reason"},
}
LABELS = {
    ("contacts", "companies"): [{"category": "HUBSPOT_DEFINED", "typeId": 279, "label": None},
                                {"category": "HUBSPOT_DEFINED", "typeId": 1, "label": "Primary"}],
    ("deals", "contacts"): [{"category": "HUBSPOT_DEFINED", "typeId": 3, "label": None}],
    ("deals", "companies"): [{"category": "HUBSPOT_DEFINED", "typeId": 341, "label": None},
                             {"category": "HUBSPOT_DEFINED", "typeId": 5, "label": "Primary"}],
}


class FakeHubSpot(HubSpotClient):
    def __init__(self, account_type: str = "DEVELOPER_TEST", reject_example_emails: bool = False) -> None:
        self.account_type = account_type
        self.reject_example_emails = reject_example_emails
        self.groups: set[tuple[str, str]] = set()
        self.custom: dict[str, set[str]] = {k: set() for k in NATIVE}
        self.records: dict[str, dict[str, dict[str, Any]]] = {k: {} for k in NATIVE}
        self.next_id = 1_000_000_001
        self.calls: list[tuple[str, str]] = []
        self.rng = random.Random(0)

    # HubSpotClient routes every call through _request.
    def _request(self, method: str, path: str, params: dict[str, Any] | None = None,
                 json: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((method, path))
        params, json = params or {}, json or {}
        if path == "/account-info/v3/details":
            return {"portalId": 4242, "accountType": self.account_type}
        if path == "/crm/v3/owners":
            return self._page([{"id": "900001", "firstName": "Test", "lastName": "Owner",
                                "email": "owner@example.com", "teams": []}], params)
        if m := re.fullmatch(r"/crm/v4/associations/(\w+)/(\w+)/labels", path):
            return {"results": LABELS[(m.group(1), m.group(2))]}
        if m := re.fullmatch(r"/crm/v3/properties/(\w+)/groups", path):
            key = (m.group(1), json["name"])
            if key in self.groups:
                raise HubSpotError(409, "group exists")
            self.groups.add(key)
            return {}
        if m := re.fullmatch(r"/crm/v3/properties/(\w+)", path):
            kind, name = m.group(1), json["name"]
            if name in self.custom[kind]:
                raise HubSpotError(409, "property exists")
            if (kind, json["groupName"]) not in self.groups:
                raise HubSpotError(400, "group does not exist")
            self.custom[kind].add(name)
            return {}
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)/batch/create", path):
            return self._batch_create(m.group(1), json["inputs"])
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)/batch/archive", path):
            for item in json["inputs"]:
                self.records[m.group(1)].pop(item["id"], None)
            return {}
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)/search", path):
            return self._search(m.group(1), json)
        if m := re.fullmatch(r"/crm/v3/objects/(\w+)", path):
            return self._list(m.group(1), params)
        raise AssertionError(f"unexpected call {method} {path}")

    def _batch_create(self, kind: str, inputs: list[dict[str, Any]]) -> dict[str, Any]:
        if len(inputs) > 100:
            raise HubSpotError(400, "batch too large")
        allowed = NATIVE[kind] | self.custom[kind]
        existing = {r["properties"].get("email") for r in self.records[kind].values()}
        batch_emails: set[str] = set()
        for item in inputs:  # validate the whole batch first, like HubSpot
            unknown = set(item["properties"]) - allowed
            if unknown:
                raise HubSpotError(400, f"Property values were not valid: {sorted(unknown)}")
            email = item["properties"].get("email")
            if email is not None:
                if self.reject_example_emails and email.endswith(".example"):
                    raise HubSpotError(400, f"Email address {email} is invalid")
                if email.lower() in existing or email.lower() in batch_emails:
                    raise HubSpotError(409, f"Contact already exists. Existing email: {email}")
                batch_emails.add(email.lower())
        results = []
        for item in inputs:
            record_id = str(self.next_id)
            self.next_id += 1
            props = dict(item["properties"])
            if "email" in props:
                props["email"] = props["email"].lower()
            assoc = {}
            for link in item.get("associations", []):
                to_kind = {1: "companies", 279: "companies", 3: "contacts", 5: "companies", 341: "companies"}[
                    link["types"][0]["associationTypeId"]]
                assoc.setdefault(to_kind, []).append(link["to"]["id"])
                if kind == "contacts" and link["types"][0]["associationTypeId"] == 1:
                    props["associatedcompanyid"] = link["to"]["id"]
            self.records[kind][record_id] = {"id": record_id, "properties": props, "associations": assoc}
            results.append({"id": record_id, "properties": props,
                            "objectWriteTraceId": item.get("objectWriteTraceId")})
        self.rng.shuffle(results)  # HubSpot does not promise input order
        return {"status": "COMPLETE", "results": results}

    def _search(self, kind: str, body: dict[str, Any]) -> dict[str, Any]:
        prop = body["filterGroups"][0]["filters"][0]["propertyName"]
        if prop not in self.custom[kind] | NATIVE[kind]:
            raise HubSpotError(400, f"Property {prop} does not exist")
        hits = [r for r in self.records[kind].values() if r["properties"].get(prop) not in (None, "")]
        start = int(body.get("after", 0))
        page = hits[start:start + body.get("limit", 10)]
        out: dict[str, Any] = {"total": len(hits), "results": [{"id": r["id"]} for r in page]}
        if start + len(page) < len(hits):
            out["paging"] = {"next": {"after": str(start + len(page))}}
        return out

    def _list(self, kind: str, params: dict[str, Any]) -> dict[str, Any]:
        wanted = set(params.get("properties", "").split(","))
        kinds = [k for k in params.get("associations", "").split(",") if k]
        rows = []
        for r in self.records[kind].values():
            row = {"id": r["id"], "properties": {k: v for k, v in r["properties"].items() if k in wanted}}
            if kinds:
                row["associations"] = {k: {"results": [{"id": i, "type": "x"} for i in r["associations"][k]]}
                                       for k in kinds if r["associations"].get(k)}
            rows.append(row)
        return self._page(rows, params)

    @staticmethod
    def _page(rows: list[dict[str, Any]], params: dict[str, Any]) -> dict[str, Any]:
        start = int(params.get("after", 0))
        limit = int(params.get("limit", 100))
        out: dict[str, Any] = {"results": rows[start:start + limit]}
        if start + limit < len(rows):
            out["paging"] = {"next": {"after": str(start + limit)}}
        return out
