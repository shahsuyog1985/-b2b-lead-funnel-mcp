# Microsoft Fabric: setup, loading, and a Power BI page

This repo can run the funnel analysis on a Fabric lakehouse instead of local DuckDB.
`b2b-lead-funnel-fabric-load` writes the four CRM tables to OneLake as Delta tables and
deploys the `contacts_clean` view. The MCP server then queries the lakehouse's SQL
analytics endpoint with `LEAD_FUNNEL_BACKEND=fabric`. Sign-in is always interactive, as
you: an existing `az login` is reused, otherwise a browser window opens.

> **Testing status.** The loader and the Fabric backend are covered by tests that write
> real Delta tables locally and run every translated query on SQL Server 2022 with
> Fabric's default collation (`Latin1_General_100_BIN2_UTF8`). The code has not yet been
> run against a live Fabric workspace. Expect to check the first run by hand.

## 1. One-time setup

1. **Get Fabric access.** Fabric needs a Microsoft Entra *work or school* account. A
   personal Gmail or Outlook.com address can't sign up. With a work or school account,
   start the free Fabric trial from [app.fabric.microsoft.com](https://app.fabric.microsoft.com)
   (profile menu, *Start trial*). The trial gives you a trial capacity for a limited time.
2. **Create a workspace** on the trial capacity, using a name without spaces (for
   example `lead_funnel_demo`). Then **create a lakehouse** in it, also without spaces
   (for example `crm_lakehouse`). If you'd rather keep spaces in either name, pass its
   GUID from the browser URL instead.
3. **Find the SQL analytics endpoint.** Open the lakehouse, switch to *SQL analytics
   endpoint*, open *Settings*, and copy the SQL connection string. It looks like
   `xxxxxxxx.datawarehouse.fabric.microsoft.com`.
4. **Check for schemas.** If the lakehouse's *Tables* folder shows a `dbo` folder,
   schemas are enabled. Pass `--table-schema dbo` when loading.
5. **Install on your machine:**
   - [Microsoft ODBC Driver 18 for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server)
   - `pip install -e ".[fabric]"`
   - Optionally the Azure CLI. Run `az login` once and the browser prompt is skipped.

## 2. Load the tables and deploy the view

```bash
# optional dry run: writes the same Delta tables to a local folder
b2b-lead-funnel-fabric-load --local-dir ./delta_preview

# synthetic data straight to Fabric ...
b2b-lead-funnel-fabric-load --workspace lead_funnel_demo --lakehouse crm_lakehouse \
    --sql-endpoint xxxxxxxx.datawarehouse.fabric.microsoft.com

# ... or the full pipeline: HubSpot test account -> Fabric (see docs/hubspot-setup.md)
b2b-lead-funnel-fabric-load --from data/hubspot --workspace lead_funnel_demo \
    --lakehouse crm_lakehouse --sql-endpoint xxxxxxxx.datawarehouse.fabric.microsoft.com
```

The command does three things:

1. **Writes the tables.** Each table goes to `Tables/<name>` in OneLake as Delta, with
   column types taken from [`00_schema.sql`](../src/b2b_lead_funnel_mcp/sql/00_schema.sql)
   and timestamps stored as UTC. Re-running overwrites them.
2. **Waits for the sync.** The SQL analytics endpoint picks up new tables in the
   background, so the command polls until it sees all of them, usually under a minute.
   If it times out, open the SQL analytics endpoint in the browser once and re-run.
3. **Deploys the view.** It runs `CREATE OR ALTER VIEW contacts_clean` and prints the
   de-duplicated contact count.

## 3. Run the MCP server on Fabric

```bash
LEAD_FUNNEL_BACKEND=fabric \
FABRIC_SQL_ENDPOINT=xxxxxxxx.datawarehouse.fabric.microsoft.com \
FABRIC_LAKEHOUSE=crm_lakehouse \
b2b-lead-funnel-mcp
```

The tools, their validation and the SQL files don't change. Each query opens a short-lived
connection with a fresh Entra ID token, so a long-running server doesn't hit token expiry.
`dataset_info` reports which backend answered.

## 4. How the SQL stays portable

The SQL files use only what DuckDB and T-SQL share: CTEs, joins, `CASE`, `COALESCE`,
`NULLIF`, `CONCAT`, `ROW_NUMBER()`, `CAST` and `OFFSET … FETCH NEXT … ROWS ONLY`.
[`dialect.py`](../src/b2b_lead_funnel_mcp/dialect.py) makes the only rewrites needed:

| Written as (DuckDB) | Sent to Fabric (T-SQL) |
| --- | --- |
| `$start_date` named parameter | `?` positional ODBC parameter, value bound in order |
| `DATEDIFF('minute', a, b)` | `DATEDIFF(minute, a, b)` |
| `CREATE VIEW` | `CREATE OR ALTER VIEW` |

Two T-SQL traps are avoided in the SQL itself:

- **Integer division.** `INT / INT` is an integer in T-SQL, so every rate starts with `100.0 *`.
- **Integer averages.** `AVG(int)` is truncated in T-SQL, so averages use `AVG(1.0 * x)`.

`tests/test_sql_portability.py` blocks DuckDB-only syntax. `tests/test_tsql_parity.py`
runs every query on SQL Server and requires identical results to DuckDB. Without the
`AVG(1.0 * x)` fix, for example, average minutes to assignment came back as `8`
instead of `8.91`.

## 5. Power BI page

**Model.** Build a semantic model on the lakehouse's SQL analytics endpoint with
`contacts_clean` (fact), `owners`, `companies`, `deals` and a date table. `contacts_clean`
is a SQL view, and Direct Lake reads Delta tables only, so a model that includes the view
falls back to DirectQuery for it. That's fine at this data size. Import mode also works.
Relationships:

- `contacts_clean[hubspot_owner_id]` -> `owners[owner_id]`
- `contacts_clean[company_id]` -> `companies[company_id]`
- `deals[primary_contact_id]` -> `contacts_clean[contact_id]`
- `Date[Date]` -> `contacts_clean[created_date]` (add a date column in the view, or use `CAST(created_at AS DATE)`)

**Measures (DAX):**

```DAX
Leads = COUNTROWS ( contacts_clean )
MQLs = CALCULATE ( [Leads], NOT ISBLANK ( contacts_clean[date_entered_mql] ) )
SQLs = CALCULATE ( [Leads], NOT ISBLANK ( contacts_clean[date_entered_sql] ) )
Opportunities = CALCULATE ( [Leads], NOT ISBLANK ( contacts_clean[date_entered_opportunity] ) )
Customers = CALCULATE ( [Leads], NOT ISBLANK ( contacts_clean[date_entered_won] ) )
Lead to MQL % = DIVIDE ( [MQLs], [Leads] )
MQL to SQL % = DIVIDE ( [SQLs], [MQLs] )
Won Revenue = CALCULATE ( SUM ( deals[amount] ), deals[dealstage] = "closedwon" )
Touched within 1h % =
    DIVIDE (
        COUNTROWS ( FILTER ( contacts_clean,
            NOT ISBLANK ( contacts_clean[first_contacted_at] )
                && contacts_clean[first_contacted_at] >= contacts_clean[created_at]
                && DATEDIFF ( contacts_clean[owner_assigned_at], contacts_clean[first_contacted_at], MINUTE ) <= 60 ) ),
        [Leads] )
```

**Page layout (one page, "Lead Funnel"):**

| Area | Visual | Fields |
| --- | --- | --- |
| Top row | Slicers: created date range, channel, team | Date, `channel`, `owners[team]` |
| KPI strip | Cards | Leads, MQLs, Lead -> MQL %, Customers, Won Revenue |
| Left | Funnel visual | Leads, MQLs, SQLs, Opportunities, Customers |
| Right | Bar chart, sorted | `channel` by Lead -> MQL % (tooltip: Won Revenue) |
| Bottom left | Scatter | Touched within 1h % (x) vs MQL to SQL % (y), details = rep, size = Leads |
| Bottom right | Table | Stalled list from a `v_stalled_leads` view (`04_stalled_leads.sql` with fixed 21 days) |
| Footer | Table | `06_data_quality.sql` as a view, conditional formatting on `status` |

Use one accent color for single-measure visuals and do not use a second y-axis. If you
need two measures with different scales, use two visuals (as the scatter does) or small multiples.
