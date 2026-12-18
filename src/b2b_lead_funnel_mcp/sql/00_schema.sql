-- Tables and the cleaned contact view used by every analysis query.
-- Types and syntax are kept to the subset shared by DuckDB and the Microsoft Fabric
-- SQL analytics endpoint (VARCHAR, INTEGER, BIGINT, DECIMAL, DATE, TIMESTAMP).
-- In Fabric, create the tables as Delta tables in the lakehouse and run only the view.

CREATE TABLE owners (
  owner_id      BIGINT NOT NULL,
  first_name    VARCHAR(50),
  last_name     VARCHAR(50),
  email         VARCHAR(200),
  team          VARCHAR(50)
);

CREATE TABLE companies (
  company_id        BIGINT NOT NULL,
  name              VARCHAR(200),
  domain            VARCHAR(200),
  industry          VARCHAR(100),
  employee_band     VARCHAR(20),
  annual_revenue    BIGINT,
  city              VARCHAR(100),
  state             VARCHAR(2),
  hubspot_owner_id  BIGINT,
  created_at        TIMESTAMP
);

CREATE TABLE contacts (
  contact_id                BIGINT NOT NULL,
  first_name                VARCHAR(100),
  last_name                 VARCHAR(100),
  email                     VARCHAR(200),
  job_title                 VARCHAR(200),
  company_id                BIGINT,
  lead_source               VARCHAR(50),
  source_detail             VARCHAR(200),
  utm_source                VARCHAR(200),
  utm_medium                VARCHAR(200),
  utm_campaign              VARCHAR(200),
  lifecycle_stage           VARCHAR(20),
  hubspot_owner_id          BIGINT,
  created_at                TIMESTAMP,
  owner_assigned_at         TIMESTAMP,
  first_contacted_at        TIMESTAMP,
  last_activity_at          TIMESTAMP,
  date_entered_lead         TIMESTAMP,
  date_entered_mql          TIMESTAMP,
  date_entered_sql          TIMESTAMP,
  date_entered_opportunity  TIMESTAMP,
  date_entered_won          TIMESTAMP,
  date_entered_lost         TIMESTAMP
);

CREATE TABLE deals (
  deal_id             BIGINT NOT NULL,
  deal_name           VARCHAR(300),
  company_id          BIGINT,
  primary_contact_id  BIGINT,
  hubspot_owner_id    BIGINT,
  pipeline            VARCHAR(50),
  dealstage           VARCHAR(50),
  amount              DECIMAL(12, 2),
  created_at          TIMESTAMP,
  close_date          DATE,
  closed_lost_reason  VARCHAR(200)
);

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
