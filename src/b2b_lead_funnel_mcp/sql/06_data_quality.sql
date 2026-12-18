-- Data quality checks on the raw CRM tables (not the de-duplicated view).
-- One row per check: how many rows fail, out of how many were checked.
-- Parameters: none
WITH contact_totals AS (
  SELECT
    COUNT(*) AS all_contacts,
    SUM(CASE WHEN lead_source IN ('PAID_SEARCH', 'PAID_SOCIAL', 'EMAIL_MARKETING')
             THEN 1 ELSE 0 END) AS tracked_contacts
  FROM contacts
),
duplicate_emails AS (
  SELECT LOWER(TRIM(email)) AS email_key, COUNT(*) AS copies
  FROM contacts
  GROUP BY LOWER(TRIM(email))
  HAVING COUNT(*) > 1
),
checks AS (
  SELECT 1 AS check_order, 'missing_utm_source_on_tracked_channel' AS check_name, 'contacts' AS table_name,
         SUM(CASE WHEN lead_source IN ('PAID_SEARCH', 'PAID_SOCIAL', 'EMAIL_MARKETING')
                   AND utm_source IS NULL THEN 1 ELSE 0 END) AS failing_rows,
         MAX(t.tracked_contacts) AS checked_rows
  FROM contacts CROSS JOIN contact_totals AS t
  UNION ALL
  SELECT 2, 'missing_utm_campaign_on_tracked_channel', 'contacts',
         SUM(CASE WHEN lead_source IN ('PAID_SEARCH', 'PAID_SOCIAL', 'EMAIL_MARKETING')
                   AND utm_campaign IS NULL THEN 1 ELSE 0 END),
         MAX(t.tracked_contacts)
  FROM contacts CROSS JOIN contact_totals AS t
  UNION ALL
  SELECT 3, 'duplicate_contact_email', 'contacts',
         COALESCE(SUM(d.copies - 1), 0),
         MAX(t.all_contacts)
  FROM contact_totals AS t LEFT JOIN duplicate_emails AS d ON 1 = 1
  UNION ALL
  SELECT 4, 'contact_without_owner', 'contacts',
         SUM(CASE WHEN hubspot_owner_id IS NULL THEN 1 ELSE 0 END), COUNT(*)
  FROM contacts
  UNION ALL
  SELECT 5, 'contact_without_company', 'contacts',
         SUM(CASE WHEN co.company_id IS NULL THEN 1 ELSE 0 END), COUNT(*)
  FROM contacts AS c LEFT JOIN companies AS co ON co.company_id = c.company_id
  UNION ALL
  SELECT 6, 'first_contact_before_created', 'contacts',
         SUM(CASE WHEN first_contacted_at < created_at THEN 1 ELSE 0 END),
         SUM(CASE WHEN first_contacted_at IS NOT NULL THEN 1 ELSE 0 END)
  FROM contacts
  UNION ALL
  SELECT 7, 'lifecycle_dates_out_of_order', 'contacts',
         SUM(CASE WHEN date_entered_mql < date_entered_lead
                    OR date_entered_sql < date_entered_mql
                    OR date_entered_opportunity < date_entered_sql
                    OR date_entered_won < date_entered_opportunity THEN 1 ELSE 0 END),
         SUM(CASE WHEN date_entered_mql IS NOT NULL THEN 1 ELSE 0 END)
  FROM contacts
  UNION ALL
  SELECT 8, 'deal_without_primary_contact', 'deals',
         SUM(CASE WHEN primary_contact_id IS NULL THEN 1 ELSE 0 END), COUNT(*)
  FROM deals
  UNION ALL
  SELECT 9, 'open_deal_without_amount', 'deals',
         SUM(CASE WHEN amount IS NULL THEN 1 ELSE 0 END), COUNT(*)
  FROM deals
  WHERE dealstage NOT IN ('closedwon', 'closedlost')
)
SELECT
  check_name,
  table_name,
  COALESCE(failing_rows, 0) AS failing_rows,
  COALESCE(checked_rows, 0) AS checked_rows,
  ROUND(100.0 * COALESCE(failing_rows, 0) / NULLIF(checked_rows, 0), 2) AS failing_pct,
  CASE WHEN COALESCE(failing_rows, 0) = 0 THEN 'pass' ELSE 'fail' END AS status
FROM checks
ORDER BY check_order;
