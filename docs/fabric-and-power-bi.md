# Moving to Microsoft Fabric and building a Power BI page

These are notes for taking the DuckDB demo to a Fabric lakehouse. They have not been run
against a live Fabric workspace, so treat them as a plan, not a tested deployment.

## 1. Land the data in a lakehouse

1. Create a workspace and a lakehouse (for example `lh_crm`).
2. Upload `data/synthetic/*.csv` to **Files/crm/** and use *Load to Tables*. Alternatively,
   run a notebook that reads the CSVs with the schema from
   [`00_schema.sql`](../src/b2b_lead_funnel_mcp/sql/00_schema.sql) and writes Delta tables.
   Keep the column names unchanged.
3. For real HubSpot data, swap the upload for a scheduled notebook or pipeline that runs
   `b2b_lead_funnel_mcp.hubspot.pull()` and writes the same four tables. Keep the token in
   Azure Key Vault, not in the notebook.

The lakehouse's **SQL analytics endpoint** is read-only T-SQL over those Delta tables.
Create the `contacts_clean` view there, or in a warehouse that reads the lakehouse.

## 2. Translate the SQL

The queries use CTEs, joins, `CASE`, `COALESCE`, `NULLIF`, `CONCAT`, `ROW_NUMBER()` and
`CAST`. All of these run unchanged in T-SQL. Only these items differ (a test,
`tests/test_sql_portability.py`, stops anything else from creeping in):

| DuckDB (this repo) | Fabric T-SQL |
| --- | --- |
| `$start_date` named parameters | `@start_date` (stored procedure or parameterized query) |
| `LIMIT $limit` at the end | `SELECT TOP (@limit) ...` (keep the `ORDER BY`) |
| `DATEDIFF('minute', a, b)` | `DATEDIFF(minute, a, b)` (date part unquoted) |
| `VARCHAR(n)` | `VARCHAR(n)` in a warehouse; lakehouse Delta tables expose strings as `VARCHAR(8000)` |
| `TIMESTAMP` | `DATETIME2(6)` |
| `CREATE TABLE` in `00_schema.sql` | Skip it: Delta tables come from the load step. Run only `CREATE VIEW contacts_clean`. |

Integer division: T-SQL divides `INT / INT` as an integer (DuckDB returns a decimal), so
every rate in the queries starts with `100.0 *` to give the same answer on both.

To keep the MCP server working against Fabric, swap `duckdb.connect` for `pyodbc` against
the SQL endpoint (ODBC Driver 18, Entra ID auth). Then apply the three rewrites above inside
`LeadFunnel._run`. The tool layer and its input validation stay the same.

## 3. Power BI page (Direct Lake semantic model)

**Model.** Build a semantic model on the lakehouse with `contacts_clean` (fact), `owners`,
`companies`, `deals` and a date table. Relationships:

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
