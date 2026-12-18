# HubSpot: seed a test account and pull it back

The end-to-end demo puts the synthetic CRM data into a free HubSpot **developer test
account**, then pulls it back through the CRM v3 API exactly as you would from a real
portal. Nothing here touches a production HubSpot account.

> **Testing status.** The seed and pull are tested against an in-memory fake of the
> HubSpot API. The fake enforces unique emails, rejects unknown properties, returns batch
> results out of order and paginates. A full seed -> pull round trip reproduces every
> analysis exactly. The code has not yet been run against a live HubSpot account.
> Expect to check the first run by hand.

## 1. One-time setup

1. **Create a free HubSpot developer account** at [developers.hubspot.com](https://developers.hubspot.com).
2. **Create a developer test account** from the developer account (*Test accounts*,
   *Create app test account*). It's a full CRM with no customer data. Test accounts can
   expire after a period of inactivity, so re-create one if it disappears.
3. **Create an access token** inside the test account. In older accounts this is under
   *Settings -> Integrations -> Private Apps*. Newer accounts list private apps under
   *Development -> Legacy apps*, and may offer *Service keys* instead. Any of these work,
   as long as the token is sent as a Bearer token. Grant these scopes:
   - `crm.objects.contacts.read` / `.write`
   - `crm.objects.companies.read` / `.write`
   - `crm.objects.deals.read` / `.write`
   - `crm.schemas.contacts.write`, `crm.schemas.companies.write`, `crm.schemas.deals.write` (to create the demo properties)
   - `crm.objects.owners.read`

   If the account check below returns a 403, also grant the account-info scope offered in the list.
4. **Note your portal ID**: the number in the HubSpot URL (`app.hubspot.com/contacts/<portal ID>/...`).
5. Install: `pip install -e ".[hubspot]"` and set the token for your shell only:

```bash
export HUBSPOT_ACCESS_TOKEN=...      # PowerShell: $env:HUBSPOT_ACCESS_TOKEN="..."
```

Never paste the token into code, a notebook, a commit or a chat.

## 2. Seed, pull, (re)set

```bash
b2b-lead-funnel-hubspot-seed                  # prints the portal ID and account type, writes nothing
b2b-lead-funnel-hubspot-seed --portal-id 12345678   # creates ~3,400 records (about 75 API calls)
b2b-lead-funnel-hubspot-pull --out data/hubspot      # CSVs in the same layout as data/synthetic
LEAD_FUNNEL_DATA_DIR=data/hubspot b2b-lead-funnel-mcp  # optional: query the pull locally
b2b-lead-funnel-hubspot-seed --portal-id 12345678 --purge   # archive everything the seed created
```

Then load the pull into Fabric: see [fabric-and-power-bi.md](fabric-and-power-bi.md).
`data/hubspot/` is git-ignored.

## 3. What the seed writes, and why

HubSpot calculates many of the fields a funnel analysis needs, and an API client can't
back-date them. These include original source, the *date entered* stamp for each
lifecycle stage, first engagement date and owner assignment date. Owners must be real
HubSpot users, so the eight fictional reps can't be created either. The seed therefore
writes three kinds of data:

| Data | Where it goes in HubSpot |
| --- | --- |
| Names, email, job title, company name / domain / city / state / revenue, deal name / amount / stage / close date / lost reason, lifecycle stage | HubSpot's own properties, so the records look normal in the UI |
| Synthetic history: source, UTMs, lifecycle stage dates, owner, created / assigned / first-contact / last-activity times | Custom `demo_*` properties in a group named **Lead funnel demo (synthetic)** |
| Company <-> contact <-> deal links | Associations. Type IDs are looked up from the account (`/crm/v4/associations/.../labels`), preferring the *Primary* label |

`b2b-lead-funnel-hubspot-pull` prefers `demo_*` values when a record has them, and
falls back to HubSpot's native properties otherwise. The same pull therefore works on
contacts you create by hand.

**Duplicate contacts.** HubSpot keeps contact emails unique. The 75 planted duplicates,
which differ from the original email only in casing or whitespace, are created *without*
a native email, and their raw address is stored in `demo_email`. This keeps the
data quality checks meaningful. In a real portal, duplicates usually arrive as different
addresses for the same person.

**Safety rails:**

- Nothing is written until `--portal-id` matches the connected account.
- The seed warns if the account type doesn't look like a test account or sandbox.
- The seed refuses to run twice.
- `--purge` archives only records that carry `demo_record_id`.
- Archived records sit in HubSpot's recycle bin for a while before deletion.
