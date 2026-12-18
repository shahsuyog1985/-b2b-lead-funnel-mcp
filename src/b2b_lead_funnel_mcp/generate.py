"""Generate a synthetic, HubSpot-style B2B lead funnel for a fictional packaging distributor.

Everything produced here is made up: company names, people, emails (on the reserved
``.example`` domain), campaigns and amounts. The generator is deterministic for a given
seed, so the committed CSVs in ``data/synthetic/`` can be reproduced exactly.

Deliberate data quality issues (surfaced by ``06_data_quality.sql``):

* paid search, paid social and email contacts with missing UTM fields
* duplicate contacts (same email with different casing or stray whitespace)
* contacts with no owner, and contacts with no company association
* first-contact timestamps earlier than the contact's create date
* lifecycle stage dates out of order (manual stage edits)
* deals with no primary contact, and open deals with no amount
"""

from __future__ import annotations

import argparse
import csv
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

DATA_START = date(2026, 1, 1)
DATA_END = date(2026, 12, 15)
AS_OF = datetime(2026, 12, 15, 23, 59, 59)
DEFAULT_SEED = 42
DEFAULT_COMPANIES = 400
DEFAULT_CONTACTS = 2500

OWNER_FIELDS = ["owner_id", "first_name", "last_name", "email", "team"]
COMPANY_FIELDS = [
    "company_id", "name", "domain", "industry", "employee_band", "annual_revenue",
    "city", "state", "hubspot_owner_id", "created_at",
]
CONTACT_FIELDS = [
    "contact_id", "first_name", "last_name", "email", "job_title", "company_id",
    "lead_source", "source_detail", "utm_source", "utm_medium", "utm_campaign",
    "lifecycle_stage", "hubspot_owner_id", "created_at", "owner_assigned_at",
    "first_contacted_at", "last_activity_at", "date_entered_lead", "date_entered_mql",
    "date_entered_sql", "date_entered_opportunity", "date_entered_won", "date_entered_lost",
]
DEAL_FIELDS = [
    "deal_id", "deal_name", "company_id", "primary_contact_id", "hubspot_owner_id",
    "pipeline", "dealstage", "amount", "created_at", "close_date", "closed_lost_reason",
]


@dataclass(frozen=True)
class Rep:
    owner_id: int
    first_name: str
    last_name: str
    team: str
    median_minutes_to_contact: float  # assignment -> first contact
    skill: float  # multiplier on stage progression


REPS = [
    Rep(101, "Maya", "Patel", "Inbound", 9, 1.10),
    Rep(102, "Jordan", "Reyes", "Inbound", 25, 1.00),
    Rep(103, "Chris", "Okafor", "Inbound", 95, 0.95),
    Rep(104, "Taylor", "Brooks", "Inbound", 420, 0.90),
    Rep(105, "Sam", "Lindqvist", "Outbound", 60, 1.00),
    Rep(106, "Alex", "Moreno", "Outbound", 180, 0.90),
    Rep(107, "Priya", "Nair", "Key Accounts", 45, 1.15),
    Rep(108, "Dana", "Whitfield", "Key Accounts", 240, 1.05),
]
INBOUND_REPS = [r for r in REPS if r.team == "Inbound"]
OUTBOUND_REPS = [r for r in REPS if r.team == "Outbound"]
KEY_ACCOUNT_REPS = [r for r in REPS if r.team == "Key Accounts"]
REPS_BY_ID = {r.owner_id: r for r in REPS}

# (channel, weight, HubSpot original source, lead->MQL base rate)
CHANNELS = [
    ("paid_search", 24, "PAID_SEARCH", 0.45),
    ("organic_search", 18, "ORGANIC_SEARCH", 0.40),
    ("paid_social", 12, "PAID_SOCIAL", 0.30),
    ("email", 11, "EMAIL_MARKETING", 0.36),
    ("referral", 9, "REFERRALS", 0.55),
    ("direct", 10, "DIRECT_TRAFFIC", 0.38),
    ("trade_show", 9, "OFFLINE", 0.50),
    ("outbound", 7, "OFFLINE", 0.25),
]
CAMPAIGNS = {
    "paid_search": [
        ("google", "cpc", "nonbrand_corrugated_boxes", 5),
        ("google", "cpc", "nonbrand_custom_mailers", 4),
        ("google", "cpc", "brand_search", 3),
        ("bing", "cpc", "nonbrand_stretch_film", 2),
    ],
    "paid_social": [
        ("linkedin", "paid_social", "abm_food_bev_brands", 3),
        ("linkedin", "paid_social", "sustainable_packaging_guide", 2),
    ],
    "email": [
        ("hubspot", "email", "monthly_newsletter", 3),
        ("hubspot", "email", "reorder_reminder", 2),
        ("hubspot", "email", "webinar_invite_q2", 1),
    ],
    "referral": [("partner_directory", "referral", "partner_program", 1)],
}
# Channel-level multipliers on later stages: (sql->opportunity, opportunity->won)
CHANNEL_LATE_STAGE = {
    "referral": (1.15, 1.25),
    "trade_show": (1.05, 1.10),
    "paid_social": (0.90, 0.85),
    "outbound": (0.95, 0.90),
}
MONTH_WEIGHTS = {1: 0.8, 2: 0.85, 3: 1.0, 4: 1.1, 5: 1.0, 6: 0.9,
                 7: 0.8, 8: 0.9, 9: 1.2, 10: 1.3, 11: 1.0, 12: 0.5}
TRADE_SHOWS = [
    ("trade_show_spring_2026", date(2026, 4, 15)),
    ("trade_show_fall_2026", date(2026, 10, 7)),
]

COMPANY_PREFIXES = [
    "Summit", "Harbor", "Blue Ridge", "Cedar", "Redline", "Pioneer", "Lakeshore", "Ironwood",
    "Silverleaf", "Granite", "Maple", "Northgate", "Riverbend", "Copper", "Evergreen",
    "Brightwater", "Oakmont", "Westfield", "Sunrise", "Keystone", "Prairie", "Bayview",
    "Highland", "Juniper", "Clearwater", "Foxglove", "Stonebridge", "Willow", "Aspen", "Coastal",
]
COMPANY_CORES = {
    "Foods": "Food & Beverage", "Brewing": "Food & Beverage", "Coffee Roasters": "Food & Beverage",
    "Bakery": "Food & Beverage", "Naturals": "Health & Beauty", "Cosmetics": "Health & Beauty",
    "Pharma": "Pharmaceutical", "Labs": "Pharmaceutical", "Supply": "Industrial",
    "Manufacturing": "Industrial", "Logistics": "3PL & Fulfillment", "Fulfillment": "3PL & Fulfillment",
    "Goods": "E-commerce Retail", "Outfitters": "E-commerce Retail", "Pet Co": "E-commerce Retail",
    "Home": "E-commerce Retail",
}
COMPANY_SUFFIXES = ["Inc", "LLC", "Co", ""]
EMPLOYEE_BANDS = [("1-49", 30), ("50-199", 35), ("200-499", 20), ("500-999", 10), ("1000+", 5)]
REVENUE_BY_BAND = {"1-49": 4e6, "50-199": 18e6, "200-499": 60e6, "500-999": 180e6, "1000+": 600e6}
LOCATIONS = [
    ("Columbus", "OH", 6), ("Chicago", "IL", 8), ("Dallas", "TX", 7), ("Atlanta", "GA", 6),
    ("Denver", "CO", 4), ("Phoenix", "AZ", 4), ("Charlotte", "NC", 5), ("Indianapolis", "IN", 4),
    ("Nashville", "TN", 4), ("Minneapolis", "MN", 4), ("Kansas City", "MO", 3), ("Portland", "OR", 3),
    ("Sacramento", "CA", 4), ("Pittsburgh", "PA", 3), ("Milwaukee", "WI", 3), ("Louisville", "KY", 3),
]
FIRST_NAMES = [
    "Avery", "Blake", "Casey", "Drew", "Elliot", "Finley", "Gray", "Harper", "Jamie", "Kendall",
    "Logan", "Morgan", "Noel", "Parker", "Quinn", "Riley", "Rowan", "Sage", "Skyler", "Tatum",
    "Ari", "Bailey", "Cameron", "Devon", "Emerson", "Frankie", "Hayden", "Jesse", "Kai", "Lane",
]
LAST_NAMES = [
    "Adler", "Bishop", "Castillo", "Dunn", "Ellison", "Farrow", "Gupta", "Hale", "Ibarra", "Jensen",
    "Kowalski", "Lam", "Mercer", "Nakamura", "Ortega", "Price", "Quintero", "Rasmussen", "Sato",
    "Tran", "Underwood", "Vance", "Walsh", "Xu", "Yilmaz", "Zimmer", "Abbott", "Byrne", "Chen", "Diaz",
]
JOB_TITLES = [
    ("Purchasing Manager", 6), ("Operations Manager", 5), ("Procurement Specialist", 4),
    ("Supply Chain Director", 3), ("Warehouse Manager", 3), ("Packaging Engineer", 2),
    ("Owner", 3), ("VP Operations", 1), ("Buyer", 4),
]
OPEN_DEAL_STAGES = ["appointmentscheduled", "qualifiedtobuy", "presentationscheduled",
                    "decisionmakerboughtin", "contractsent"]
LOST_REASONS = [("Price", 5), ("Went with incumbent supplier", 4), ("No decision", 3),
                ("Lead time too long", 2), ("Minimum order quantity", 2)]


def _weighted(rng: random.Random, items: list[Any], weights: list[float]) -> Any:
    return rng.choices(items, weights=weights, k=1)[0]


def _business_time(rng: random.Random, day: date) -> datetime:
    hour = _weighted(rng, list(range(24)),
                     [1, 1, 1, 1, 1, 2, 4, 8, 12, 14, 14, 12, 10, 12, 13, 12, 10, 7, 5, 4, 3, 2, 2, 1])
    return datetime(day.year, day.month, day.day, hour, rng.randrange(60), rng.randrange(60))


def _random_day(rng: random.Random) -> date:
    span = (DATA_END - DATA_START).days + 1
    days = [DATA_START + timedelta(days=i) for i in range(span)]
    weights = [MONTH_WEIGHTS[d.month] * (0.35 if d.weekday() >= 5 else 1.0) for d in days]
    return _weighted(rng, days, weights)


def _lognormal_minutes(rng: random.Random, median: float, sigma: float = 1.0) -> float:
    return rng.lognormvariate(math.log(median), sigma)


def _fmt(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    return value.isoformat()


def _slug(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _make_owners() -> list[dict[str, Any]]:
    return [
        {"owner_id": r.owner_id, "first_name": r.first_name, "last_name": r.last_name,
         "email": f"{r.first_name.lower()}.{r.last_name.lower()}@distributor.example", "team": r.team}
        for r in REPS
    ]


def _make_companies(rng: random.Random, n: int) -> list[dict[str, Any]]:
    names: set[str] = set()
    companies = []
    cores = list(COMPANY_CORES)
    while len(companies) < n:
        prefix, core = rng.choice(COMPANY_PREFIXES), rng.choice(cores)
        base = f"{prefix} {core}"
        if base in names:
            continue
        names.add(base)
        suffix = rng.choice(COMPANY_SUFFIXES)
        band = _weighted(rng, [b for b, _ in EMPLOYEE_BANDS], [w for _, w in EMPLOYEE_BANDS])
        city, state, _ = _weighted(rng, LOCATIONS, [w for *_, w in LOCATIONS])
        revenue = round(REVENUE_BY_BAND[band] * rng.uniform(0.5, 1.6), -4)
        owner = rng.choice(KEY_ACCOUNT_REPS).owner_id if band in ("500-999", "1000+") else None
        created = DATA_START - timedelta(days=rng.randrange(30, 900))
        companies.append({
            "company_id": 5001 + len(companies),
            "name": f"{base} {suffix}".strip(),
            "domain": f"{_slug(base)}.example",
            "industry": COMPANY_CORES[core],
            "employee_band": band,
            "annual_revenue": int(revenue),
            "city": city,
            "state": state,
            "hubspot_owner_id": owner,
            "created_at": _fmt(_business_time(rng, created)),
        })
    return companies


def _pick_channel(rng: random.Random) -> tuple[str, str, float]:
    channel, _, source, mql_rate = _weighted(rng, CHANNELS, [c[1] for c in CHANNELS])
    return channel, source, mql_rate


def _attribution(rng: random.Random, channel: str, created_day: date) -> dict[str, str | None]:
    out: dict[str, str | None] = {"source_detail": None, "utm_source": None,
                                  "utm_medium": None, "utm_campaign": None}
    if channel in CAMPAIGNS:
        options = CAMPAIGNS[channel]
        utm_source, utm_medium, utm_campaign, _ = _weighted(rng, options, [o[3] for o in options])
        if channel == "email" and utm_campaign == "webinar_invite_q2" and created_day.month not in (4, 5, 6):
            utm_campaign = "monthly_newsletter"
        out.update(source_detail=utm_source, utm_source=utm_source,
                   utm_medium=utm_medium, utm_campaign=utm_campaign)
        if channel in ("paid_search", "paid_social", "email"):
            roll = rng.random()
            if roll < 0.10:  # DQ: tracking parameters stripped entirely
                out.update(utm_source=None, utm_medium=None, utm_campaign=None)
            elif roll < 0.14:  # DQ: campaign tag missing
                out["utm_campaign"] = None
        if channel == "referral":
            out["source_detail"] = "partnerdirectory.example"
    elif channel == "organic_search":
        out["source_detail"] = rng.choice(["google", "google", "google", "bing", "duckduckgo"])
    elif channel == "trade_show":
        out["source_detail"] = min(TRADE_SHOWS, key=lambda s: abs((s[1] - created_day).days))[0]
    elif channel == "outbound":
        out["source_detail"] = rng.choice(["CRM_UI", "IMPORT"])
    return out


def _created_day(rng: random.Random, channel: str) -> date:
    if channel == "trade_show":
        _, show_day = rng.choice(TRADE_SHOWS)
        return show_day + timedelta(days=rng.randrange(1, 10))
    return _random_day(rng)


def _assign_owner(rng: random.Random, channel: str, company: dict[str, Any] | None) -> Rep:
    if company and company["hubspot_owner_id"]:
        return REPS_BY_ID[company["hubspot_owner_id"]]
    if channel == "outbound":
        return rng.choice(OUTBOUND_REPS)
    return rng.choice(INBOUND_REPS)


def _speed_multiplier(minutes: float | None) -> float:
    if minutes is None:
        return 0.25
    if minutes <= 60:
        return 1.30
    if minutes <= 24 * 60:
        return 1.0
    return 0.65


def generate(seed: int = DEFAULT_SEED, n_companies: int = DEFAULT_COMPANIES,
             n_contacts: int = DEFAULT_CONTACTS) -> dict[str, list[dict[str, Any]]]:
    """Return synthetic owners, companies, contacts and deals as lists of row dicts."""
    rng = random.Random(seed)
    owners = _make_owners()
    companies = _make_companies(rng, n_companies)
    company_weights = [{"1-49": 1, "50-199": 2, "200-499": 3, "500-999": 3, "1000+": 4}[c["employee_band"]]
                       for c in companies]
    contacts: list[dict[str, Any]] = []
    deals: list[dict[str, Any]] = []
    used_emails: set[str] = set()

    for i in range(n_contacts):
        channel, lead_source, mql_rate = _pick_channel(rng)
        created = _business_time(rng, _created_day(rng, channel))
        attribution = _attribution(rng, channel, created.date())

        company = None if rng.random() < 0.012 else _weighted(rng, companies, company_weights)
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        domain = company["domain"] if company else rng.choice(["gmail.example", "outlook.example"])
        email = f"{first.lower()}.{last.lower()}@{domain}"
        n = 2
        while email in used_emails:
            email = f"{first.lower()}.{last.lower()}{n}@{domain}"
            n += 1
        used_emails.add(email)

        rep = _assign_owner(rng, channel, company)
        unassigned = rng.random() < 0.02
        assigned_at = None if unassigned else created + timedelta(minutes=_lognormal_minutes(rng, 6, 0.9))
        first_contacted = None
        minutes_to_contact = None
        never_contact_p = 0.04 + (0.10 if rep.median_minutes_to_contact > 200 else 0.0)
        if assigned_at and rng.random() > never_contact_p:
            minutes_to_contact = _lognormal_minutes(rng, rep.median_minutes_to_contact, 1.0)
            first_contacted = assigned_at + timedelta(minutes=minutes_to_contact)
            if first_contacted > AS_OF:
                first_contacted, minutes_to_contact = None, None
        if first_contacted and rng.random() < 0.006:  # DQ: activity logged before the record existed
            first_contacted = created - timedelta(hours=rng.uniform(2, 72))

        stage_dates: dict[str, datetime | None] = {s: None for s in
                                                   ("lead", "mql", "sql", "opportunity", "won", "lost")}
        stage_dates["lead"] = created
        stage = "lead"
        late_sql_opp, late_won = CHANNEL_LATE_STAGE.get(channel, (1.0, 1.0))
        skill = 1.0 if unassigned else rep.skill
        current = created

        def advance(mean_days: float) -> datetime:
            return current + timedelta(days=rng.expovariate(1 / mean_days), minutes=rng.randrange(600))

        if rng.random() < mql_rate:
            nxt = advance(4)
            if nxt <= AS_OF:
                stage, current, stage_dates["mql"] = "mql", nxt, nxt
        if stage == "mql" and rng.random() < min(0.95, 0.52 * _speed_multiplier(minutes_to_contact) * skill):
            nxt = advance(6 if (minutes_to_contact or 0) < 1440 else 11)
            if nxt <= AS_OF:
                stage, current, stage_dates["sql"] = "sql", nxt, nxt
        if stage == "sql":
            if rng.random() < min(0.95, 0.66 * skill * late_sql_opp):
                nxt = advance(10)
                if nxt <= AS_OF:
                    stage, current, stage_dates["opportunity"] = "opportunity", nxt, nxt
            elif rng.random() < 0.5:
                nxt = advance(25)
                if nxt <= AS_OF:
                    stage, current, stage_dates["lost"] = "lost", nxt, nxt
        if stage == "opportunity":
            close = current + timedelta(days=rng.uniform(20, 75))
            if close <= AS_OF:
                won = rng.random() < min(0.95, 0.40 * skill * late_won)
                stage = "won" if won else "lost"
                stage_dates[stage] = close
                current = close

        if stage_dates["sql"] and stage_dates["mql"] and rng.random() < 0.02:
            # DQ: a rep moved the stage manually, back-dating SQL before MQL
            stage_dates["sql"] = stage_dates["mql"] - timedelta(days=rng.uniform(1, 5))

        if stage in ("won", "lost"):
            last_activity = current
        elif stage in ("mql", "sql", "opportunity"):
            if rng.random() < 0.40:  # goes quiet shortly after entering the stage
                last_activity = current + timedelta(days=rng.uniform(0, 3))
            else:
                last_activity = AS_OF - timedelta(days=rng.uniform(0, 12))
        else:
            last_activity = first_contacted or created
        last_activity = min(max(last_activity, created), AS_OF)

        contact = {
            "contact_id": 10001 + i,
            "first_name": first,
            "last_name": last,
            "email": email,
            "job_title": _weighted(rng, [t for t, _ in JOB_TITLES], [w for _, w in JOB_TITLES]),
            "company_id": company["company_id"] if company else None,
            "lead_source": lead_source,
            **attribution,
            "lifecycle_stage": stage,
            "hubspot_owner_id": None if unassigned else rep.owner_id,
            "created_at": _fmt(created),
            "owner_assigned_at": _fmt(assigned_at),
            "first_contacted_at": _fmt(first_contacted),
            "last_activity_at": _fmt(last_activity),
            **{f"date_entered_{s}": _fmt(d) for s, d in stage_dates.items()},
        }
        contacts.append(contact)

        if stage_dates["opportunity"] and company:
            deals.append(_make_deal(rng, len(deals), contact, company, rep, stage, stage_dates))

    # DQ: deals that lost their contact association
    for deal in rng.sample(deals, k=min(6, len(deals))):
        deal["primary_contact_id"] = None

    contacts.extend(_make_duplicates(rng, contacts, start_id=10001 + n_contacts))
    return {"owners": owners, "companies": companies, "contacts": contacts, "deals": deals}


def _make_deal(rng: random.Random, index: int, contact: dict[str, Any], company: dict[str, Any],
               rep: Rep, stage: str, stage_dates: dict[str, datetime | None]) -> dict[str, Any]:
    created = stage_dates["opportunity"]
    assert created is not None
    size = {"1-49": 6000, "50-199": 14000, "200-499": 30000, "500-999": 55000, "1000+": 90000}
    amount: int | None = int(round(rng.lognormvariate(math.log(size[company["employee_band"]]), 0.5), -2))
    if stage == "won":
        dealstage, close = "closedwon", stage_dates["won"]
    elif stage == "lost":
        dealstage, close = "closedlost", stage_dates["lost"]
    else:
        age = (AS_OF - created).days
        dealstage = OPEN_DEAL_STAGES[min(len(OPEN_DEAL_STAGES) - 1, age // 12)]
        close = created + timedelta(days=60)
        if rng.random() < 0.08:  # DQ: open deal with no amount
            amount = None
    reason = (_weighted(rng, [r for r, _ in LOST_REASONS], [w for _, w in LOST_REASONS])
              if dealstage == "closedlost" else None)
    return {
        "deal_id": 9001 + index,
        "deal_name": f"{company['name']} - {rng.choice(['Corrugated', 'Mailers', 'Stretch Film', 'Labels', 'Void Fill'])}",
        "company_id": company["company_id"],
        "primary_contact_id": contact["contact_id"],
        "hubspot_owner_id": contact["hubspot_owner_id"] or rep.owner_id,
        "pipeline": "default",
        "dealstage": dealstage,
        "amount": amount,
        "created_at": _fmt(created),
        "close_date": _fmt(close.date() if close else None),
        "closed_lost_reason": reason,
    }


def _make_duplicates(rng: random.Random, contacts: list[dict[str, Any]], start_id: int) -> list[dict[str, Any]]:
    """Re-submissions of the same person: email casing/whitespace differs, created later."""
    dupes = []
    for j, original in enumerate(rng.sample(contacts, k=int(len(contacts) * 0.03))):
        created = datetime.fromisoformat(original["created_at"]) + timedelta(days=rng.uniform(1, 60))
        if created > AS_OF:
            created = AS_OF - timedelta(hours=1)
        email = original["email"]
        email = email.title() if rng.random() < 0.6 else f" {email} "
        channel, lead_source, _ = _pick_channel(rng)
        dupe = {k: None for k in CONTACT_FIELDS}
        dupe.update({
            "contact_id": start_id + j,
            "first_name": original["first_name"],
            "last_name": original["last_name"],
            "email": email,
            "job_title": original["job_title"],
            "company_id": original["company_id"],
            "lead_source": lead_source,
            **_attribution(rng, channel, created.date()),
            "lifecycle_stage": "lead",
            "hubspot_owner_id": original["hubspot_owner_id"],
            "created_at": _fmt(created),
            "owner_assigned_at": _fmt(created + timedelta(minutes=5)) if original["hubspot_owner_id"] else None,
            "last_activity_at": _fmt(created),
            "date_entered_lead": _fmt(created),
        })
        dupes.append(dupe)
    return dupes


def write_csvs(tables: dict[str, list[dict[str, Any]]], out_dir: Path) -> None:
    """Write each table to ``<out_dir>/<table>.csv`` (empty cell = NULL)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    fields = {"owners": OWNER_FIELDS, "companies": COMPANY_FIELDS,
              "contacts": CONTACT_FIELDS, "deals": DEAL_FIELDS}
    for name, columns in fields.items():
        with (out_dir / f"{name}.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(tables[name])


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the synthetic lead funnel CSVs.")
    parser.add_argument("--out", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    tables = generate(seed=args.seed)
    write_csvs(tables, args.out)
    for name, rows in tables.items():
        print(f"{name:<10} {len(rows):>6,} rows -> {args.out / (name + '.csv')}")


if __name__ == "__main__":
    main()
