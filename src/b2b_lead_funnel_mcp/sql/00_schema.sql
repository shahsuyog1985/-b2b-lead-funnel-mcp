-- Typed CRM tables for the local DuckDB mode.
-- In Fabric these tables are written as Delta tables by fabric.py (same names, columns
-- and types), so this file is never run there. Only 00_contacts_clean.sql is.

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
