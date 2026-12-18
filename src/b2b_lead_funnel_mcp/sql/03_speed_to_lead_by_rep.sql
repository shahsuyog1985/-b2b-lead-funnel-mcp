-- Speed to lead per sales rep: how fast assigned leads got a first touch, and whether
-- fast follow-up lines up with MQL -> SQL conversion. Response time is measured from
-- owner assignment; records whose first touch predates creation are excluded as bad data.
-- Parameters: $start_date (DATE), $end_date_excl (DATE, exclusive), $min_leads (INTEGER)
WITH assigned AS (
  SELECT
    hubspot_owner_id,
    first_contacted_at,
    date_entered_mql,
    date_entered_sql,
    DATEDIFF('minute', created_at, owner_assigned_at) AS minutes_to_assign,
    CASE
      WHEN first_contacted_at >= created_at
        THEN DATEDIFF('minute', owner_assigned_at, first_contacted_at)
    END AS minutes_to_first_touch
  FROM contacts_clean
  WHERE created_at >= $start_date
    AND created_at < $end_date_excl
    AND hubspot_owner_id IS NOT NULL
),
per_rep AS (
  SELECT
    hubspot_owner_id,
    COUNT(*) AS leads_assigned,
    SUM(CASE WHEN first_contacted_at IS NOT NULL THEN 1 ELSE 0 END) AS leads_contacted,
    SUM(CASE WHEN minutes_to_first_touch <= 60 THEN 1 ELSE 0 END) AS touched_within_1h,
    SUM(CASE WHEN minutes_to_first_touch <= 1440 THEN 1 ELSE 0 END) AS touched_within_24h,
    AVG(1.0 * minutes_to_assign) AS avg_minutes_to_assign,
    AVG(1.0 * minutes_to_first_touch) AS avg_minutes_to_first_touch,
    SUM(CASE WHEN date_entered_mql IS NOT NULL THEN 1 ELSE 0 END) AS mqls,
    SUM(CASE WHEN date_entered_mql IS NOT NULL AND date_entered_sql IS NOT NULL THEN 1 ELSE 0 END) AS mqls_to_sql
  FROM assigned
  GROUP BY hubspot_owner_id
)
SELECT
  o.owner_id,
  CONCAT(o.first_name, ' ', o.last_name) AS rep_name,
  o.team,
  r.leads_assigned,
  ROUND(r.avg_minutes_to_assign, 1) AS avg_minutes_to_assign,
  ROUND(r.avg_minutes_to_first_touch / 60.0, 1) AS avg_hours_to_first_touch,
  ROUND(100.0 * r.touched_within_1h / r.leads_assigned, 1) AS touched_within_1h_pct,
  ROUND(100.0 * r.touched_within_24h / r.leads_assigned, 1) AS touched_within_24h_pct,
  ROUND(100.0 * (r.leads_assigned - r.leads_contacted) / r.leads_assigned, 1) AS never_contacted_pct,
  r.mqls,
  ROUND(100.0 * r.mqls_to_sql / NULLIF(r.mqls, 0), 1) AS mql_to_sql_pct
FROM per_rep AS r
INNER JOIN owners AS o
  ON o.owner_id = r.hubspot_owner_id
WHERE r.leads_assigned >= $min_leads
ORDER BY touched_within_1h_pct DESC, o.owner_id;
