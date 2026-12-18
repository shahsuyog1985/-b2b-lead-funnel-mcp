-- Leads created in the window by channel, original source and campaign, with how far
-- they progressed and the closed-won revenue attached to them.
-- Parameters: $start_date (DATE), $end_date_excl (DATE, exclusive), $channel ('all' or a channel), $limit
WITH cohort AS (
  SELECT
    contact_id, channel, lead_source, campaign,
    date_entered_mql, date_entered_sql, date_entered_won
  FROM contacts_clean
  WHERE created_at >= $start_date
    AND created_at < $end_date_excl
    AND ($channel = 'all' OR channel = $channel)
),
won_revenue AS (
  SELECT primary_contact_id, SUM(amount) AS won_amount
  FROM deals
  WHERE dealstage = 'closedwon'
  GROUP BY primary_contact_id
)
SELECT
  c.channel,
  c.lead_source,
  c.campaign,
  COUNT(*) AS leads,
  SUM(CASE WHEN c.date_entered_mql IS NOT NULL THEN 1 ELSE 0 END) AS mqls,
  SUM(CASE WHEN c.date_entered_sql IS NOT NULL THEN 1 ELSE 0 END) AS sqls,
  SUM(CASE WHEN c.date_entered_won IS NOT NULL THEN 1 ELSE 0 END) AS customers,
  ROUND(100.0 * SUM(CASE WHEN c.date_entered_mql IS NOT NULL THEN 1 ELSE 0 END) / COUNT(*), 1) AS lead_to_mql_pct,
  ROUND(100.0 * SUM(CASE WHEN c.date_entered_won IS NOT NULL THEN 1 ELSE 0 END) / COUNT(*), 1) AS lead_to_customer_pct,
  COALESCE(SUM(w.won_amount), 0) AS won_revenue
FROM cohort AS c
LEFT JOIN won_revenue AS w
  ON w.primary_contact_id = c.contact_id
GROUP BY c.channel, c.lead_source, c.campaign
ORDER BY leads DESC, c.channel, c.campaign
OFFSET 0 ROWS FETCH NEXT $limit ROWS ONLY;
