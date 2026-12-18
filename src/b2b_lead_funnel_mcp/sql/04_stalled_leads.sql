-- Open MQLs, SQLs and opportunities with no logged activity for at least $stale_days,
-- oldest silence first, with the owning rep, company and any open deal value.
-- Email addresses are left out on purpose: this list is meant to be shared.
-- Parameters: $as_of (TIMESTAMP), $stage ('all', 'mql', 'sql', 'opportunity'),
--             $stale_days (INTEGER), $limit (INTEGER)
WITH open_leads AS (
  SELECT
    contact_id,
    job_title,
    company_id,
    hubspot_owner_id,
    lifecycle_stage,
    channel,
    CASE lifecycle_stage
      WHEN 'mql' THEN date_entered_mql
      WHEN 'sql' THEN date_entered_sql
      WHEN 'opportunity' THEN date_entered_opportunity
    END AS stage_entered_at,
    COALESCE(last_activity_at, first_contacted_at, created_at) AS last_touch_at
  FROM contacts_clean
  WHERE lifecycle_stage IN ('mql', 'sql', 'opportunity')
    AND ($stage = 'all' OR lifecycle_stage = $stage)
),
open_deals AS (
  SELECT primary_contact_id, SUM(amount) AS open_deal_amount
  FROM deals
  WHERE dealstage NOT IN ('closedwon', 'closedlost')
  GROUP BY primary_contact_id
)
SELECT
  l.contact_id,
  l.job_title,
  co.name AS company_name,
  CONCAT(o.first_name, ' ', o.last_name) AS rep_name,
  l.lifecycle_stage,
  l.channel,
  CAST(l.stage_entered_at AS DATE) AS stage_entered_on,
  DATEDIFF('day', l.stage_entered_at, $as_of) AS days_in_stage,
  DATEDIFF('day', l.last_touch_at, $as_of) AS days_since_last_touch,
  d.open_deal_amount
FROM open_leads AS l
LEFT JOIN companies AS co
  ON co.company_id = l.company_id
LEFT JOIN owners AS o
  ON o.owner_id = l.hubspot_owner_id
LEFT JOIN open_deals AS d
  ON d.primary_contact_id = l.contact_id
WHERE DATEDIFF('day', l.last_touch_at, $as_of) >= $stale_days
ORDER BY days_since_last_touch DESC, l.contact_id
OFFSET 0 ROWS FETCH NEXT $limit ROWS ONLY;
