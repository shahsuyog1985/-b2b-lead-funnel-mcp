-- Stage-to-stage conversion for contacts created in the window. A contact counts at a
-- stage if it ever entered that stage (HubSpot "date entered" properties), so skipped
-- or reverted stages do not hide progress. Recent cohorts are still maturing.
-- Parameters: $start_date (DATE), $end_date_excl (DATE, exclusive)
WITH cohort AS (
  SELECT
    date_entered_lead, date_entered_mql, date_entered_sql,
    date_entered_opportunity, date_entered_won
  FROM contacts_clean
  WHERE created_at >= $start_date
    AND created_at < $end_date_excl
),
stage_counts AS (
  SELECT 1 AS stage_order, 'lead' AS stage, COUNT(*) AS contacts,
         CAST(NULL AS DECIMAL(18, 4)) AS avg_days_from_prev
  FROM cohort
  UNION ALL
  SELECT 2, 'mql',
         SUM(CASE WHEN date_entered_mql IS NOT NULL THEN 1 ELSE 0 END),
         AVG(DATEDIFF('hour', date_entered_lead, date_entered_mql) / 24.0)
  FROM cohort
  UNION ALL
  SELECT 3, 'sql',
         SUM(CASE WHEN date_entered_sql IS NOT NULL THEN 1 ELSE 0 END),
         AVG(CASE WHEN date_entered_sql >= date_entered_mql
                  THEN DATEDIFF('hour', date_entered_mql, date_entered_sql) / 24.0 END)
  FROM cohort
  UNION ALL
  SELECT 4, 'opportunity',
         SUM(CASE WHEN date_entered_opportunity IS NOT NULL THEN 1 ELSE 0 END),
         AVG(CASE WHEN date_entered_opportunity >= date_entered_sql
                  THEN DATEDIFF('hour', date_entered_sql, date_entered_opportunity) / 24.0 END)
  FROM cohort
  UNION ALL
  SELECT 5, 'won',
         SUM(CASE WHEN date_entered_won IS NOT NULL THEN 1 ELSE 0 END),
         AVG(DATEDIFF('hour', date_entered_opportunity, date_entered_won) / 24.0)
  FROM cohort
)
SELECT
  s.stage_order,
  s.stage,
  s.contacts,
  p.contacts AS previous_stage_contacts,
  ROUND(100.0 * s.contacts / NULLIF(p.contacts, 0), 1) AS conversion_from_previous_pct,
  ROUND(100.0 * s.contacts / NULLIF(base.lead_contacts, 0), 1) AS conversion_from_lead_pct,
  ROUND(s.avg_days_from_prev, 1) AS avg_days_from_previous
FROM stage_counts AS s
LEFT JOIN stage_counts AS p
  ON p.stage_order = s.stage_order - 1
CROSS JOIN (SELECT contacts AS lead_contacts FROM stage_counts WHERE stage_order = 1) AS base
ORDER BY s.stage_order;
