-- Full funnel by reporting channel for contacts created in the window: volume at each
-- stage, step conversion rates, win rate on closed opportunities and won revenue.
-- Parameters: $start_date (DATE), $end_date_excl (DATE, exclusive)
WITH cohort AS (
  SELECT
    contact_id, channel,
    date_entered_mql, date_entered_sql, date_entered_opportunity,
    date_entered_won, date_entered_lost
  FROM contacts_clean
  WHERE created_at >= $start_date
    AND created_at < $end_date_excl
),
won_revenue AS (
  SELECT primary_contact_id, SUM(amount) AS won_amount
  FROM deals
  WHERE dealstage = 'closedwon'
  GROUP BY primary_contact_id
),
by_channel AS (
  SELECT
    c.channel,
    COUNT(*) AS leads,
    SUM(CASE WHEN c.date_entered_mql IS NOT NULL THEN 1 ELSE 0 END) AS mqls,
    SUM(CASE WHEN c.date_entered_sql IS NOT NULL THEN 1 ELSE 0 END) AS sqls,
    SUM(CASE WHEN c.date_entered_opportunity IS NOT NULL THEN 1 ELSE 0 END) AS opportunities,
    SUM(CASE WHEN c.date_entered_won IS NOT NULL THEN 1 ELSE 0 END) AS customers,
    SUM(CASE WHEN c.date_entered_opportunity IS NOT NULL AND c.date_entered_lost IS NOT NULL
             THEN 1 ELSE 0 END) AS lost_opportunities,
    COALESCE(SUM(w.won_amount), 0) AS won_revenue
  FROM cohort AS c
  LEFT JOIN won_revenue AS w
    ON w.primary_contact_id = c.contact_id
  GROUP BY c.channel
)
SELECT
  channel,
  leads,
  mqls,
  sqls,
  opportunities,
  customers,
  ROUND(100.0 * mqls / NULLIF(leads, 0), 1) AS lead_to_mql_pct,
  ROUND(100.0 * sqls / NULLIF(mqls, 0), 1) AS mql_to_sql_pct,
  ROUND(100.0 * opportunities / NULLIF(sqls, 0), 1) AS sql_to_opportunity_pct,
  ROUND(100.0 * customers / NULLIF(customers + lost_opportunities, 0), 1) AS win_rate_pct,
  ROUND(100.0 * customers / NULLIF(leads, 0), 2) AS lead_to_customer_pct,
  won_revenue,
  ROUND(won_revenue / NULLIF(leads, 0), 0) AS won_revenue_per_lead
FROM by_channel
ORDER BY leads DESC, channel;
