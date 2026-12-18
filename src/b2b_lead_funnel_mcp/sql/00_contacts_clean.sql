-- The cleaned contact view used by every analysis query. Runs unchanged on DuckDB
-- and (as CREATE OR ALTER VIEW) on the Fabric SQL analytics endpoint.
-- One row per real person: duplicates (same email after trimming and lower-casing) are
-- collapsed to the earliest record. Adds a reporting channel and a campaign label.
CREATE VIEW contacts_clean AS
WITH ranked AS (
  SELECT
    c.*,
    ROW_NUMBER() OVER (
      PARTITION BY LOWER(TRIM(c.email))
      ORDER BY c.created_at, c.contact_id
    ) AS email_rank
  FROM contacts AS c
)
SELECT
  contact_id, first_name, last_name, email, job_title, company_id,
  lead_source, source_detail, utm_source, utm_medium, utm_campaign,
  lifecycle_stage, hubspot_owner_id, created_at, owner_assigned_at,
  first_contacted_at, last_activity_at, date_entered_lead, date_entered_mql,
  date_entered_sql, date_entered_opportunity, date_entered_won, date_entered_lost,
  CASE
    WHEN lead_source = 'PAID_SEARCH' THEN 'paid_search'
    WHEN lead_source = 'PAID_SOCIAL' THEN 'paid_social'
    WHEN lead_source = 'ORGANIC_SEARCH' THEN 'organic_search'
    WHEN lead_source = 'EMAIL_MARKETING' THEN 'email'
    WHEN lead_source = 'REFERRALS' THEN 'referral'
    WHEN lead_source = 'DIRECT_TRAFFIC' THEN 'direct'
    WHEN lead_source = 'OFFLINE' AND source_detail LIKE 'trade_show%' THEN 'trade_show'
    WHEN lead_source = 'OFFLINE' THEN 'outbound'
    ELSE 'other'
  END AS channel,
  CASE
    WHEN utm_campaign IS NOT NULL THEN utm_campaign
    WHEN lead_source IN ('PAID_SEARCH', 'PAID_SOCIAL', 'EMAIL_MARKETING') THEN '(missing utm)'
    WHEN lead_source = 'OFFLINE' THEN source_detail
    ELSE '(none)'
  END AS campaign
FROM ranked
WHERE email_rank = 1;
