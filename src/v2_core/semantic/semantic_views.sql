-- Governed Semantic Views for v2-core Milestone 1 (PostgreSQL 16)
--
-- Design guarantees:
-- 1. Anti-Fan-Out Grain Locking: each 1:N child table (contracts, contract_line_items,
--    invoices, support_tickets) is pre-aggregated independently to (account_id, tenant_id, region)
--    grain before joining back to accounts, preventing Cartesian revenue/ticket inflation.
-- 2. RLS + Least Privilege: both views use security_barrier=true and are owned by
--    non-superuser role `semantic_owner` (`NOBYPASSRLS`) while base tables have
--    `FORCE ROW LEVEL SECURITY`. Role `mcp_readonly` is granted SELECT only on these views.

CREATE OR REPLACE VIEW v_account_arr_summary
WITH (security_barrier = true) AS
WITH contract_agg AS (
    SELECT
        account_id,
        tenant_id,
        region,
        COUNT(*) FILTER (WHERE status = 'active')::INTEGER AS active_contract_count,
        COALESCE(
            SUM(annual_contract_value_usd) FILTER (WHERE status = 'active'),
            0
        )::NUMERIC(14, 2) AS active_arr_usd
    FROM contracts
    GROUP BY account_id, tenant_id, region
),
line_item_agg AS (
    SELECT
        li.account_id,
        li.tenant_id,
        li.region,
        COUNT(*) FILTER (WHERE c.status = 'active')::INTEGER AS active_line_item_count,
        COALESCE(
            SUM(li.annual_amount_usd) FILTER (WHERE c.status = 'active'),
            0
        )::NUMERIC(14, 2) AS active_line_item_total_usd
    FROM contract_line_items li
    JOIN contracts c
      ON c.contract_id = li.contract_id
     AND c.account_id = li.account_id
     AND c.tenant_id = li.tenant_id
     AND c.region = li.region
    GROUP BY li.account_id, li.tenant_id, li.region
),
invoice_agg AS (
    SELECT
        account_id,
        tenant_id,
        region,
        COALESCE(
            SUM(amount_usd) FILTER (WHERE status <> 'void'),
            0
        )::NUMERIC(14, 2) AS billed_invoice_total_usd,
        COALESCE(
            SUM(amount_usd) FILTER (WHERE status = 'paid'),
            0
        )::NUMERIC(14, 2) AS paid_invoice_total_usd,
        COALESCE(
            SUM(amount_usd) FILTER (WHERE status IN ('open', 'overdue')),
            0
        )::NUMERIC(14, 2) AS open_invoice_total_usd
    FROM invoices
    GROUP BY account_id, tenant_id, region
),
ticket_agg AS (
    SELECT
        account_id,
        tenant_id,
        region,
        COUNT(*)::INTEGER AS total_ticket_count,
        COUNT(*) FILTER (WHERE status IN ('open', 'escalated'))::INTEGER AS open_ticket_count,
        COUNT(*) FILTER (WHERE severity = 'P1' AND status IN ('open', 'escalated'))::INTEGER AS p1_open_ticket_count,
        COUNT(*) FILTER (WHERE sla_breached IS TRUE)::INTEGER AS sla_breached_ticket_count
    FROM support_tickets
    GROUP BY account_id, tenant_id, region
)
SELECT
    a.tenant_id,
    a.account_id,
    a.account_name,
    a.region,
    a.segment,
    a.industry,
    a.risk_tier,
    COALESCE(ca.active_contract_count, 0)::INTEGER AS active_contract_count,
    COALESCE(ca.active_arr_usd, 0)::NUMERIC(14, 2) AS active_arr_usd,
    COALESCE(la.active_line_item_count, 0)::INTEGER AS active_line_item_count,
    COALESCE(la.active_line_item_total_usd, 0)::NUMERIC(14, 2) AS active_line_item_total_usd,
    COALESCE(ia.billed_invoice_total_usd, 0)::NUMERIC(14, 2) AS billed_invoice_total_usd,
    COALESCE(ia.paid_invoice_total_usd, 0)::NUMERIC(14, 2) AS paid_invoice_total_usd,
    COALESCE(ia.open_invoice_total_usd, 0)::NUMERIC(14, 2) AS open_invoice_total_usd,
    COALESCE(ta.total_ticket_count, 0)::INTEGER AS total_ticket_count,
    COALESCE(ta.open_ticket_count, 0)::INTEGER AS open_ticket_count,
    COALESCE(ta.p1_open_ticket_count, 0)::INTEGER AS p1_open_ticket_count,
    COALESCE(ta.sla_breached_ticket_count, 0)::INTEGER AS sla_breached_ticket_count
FROM accounts a
LEFT JOIN contract_agg ca
  ON ca.account_id = a.account_id
 AND ca.tenant_id = a.tenant_id
 AND ca.region = a.region
LEFT JOIN line_item_agg la
  ON la.account_id = a.account_id
 AND la.tenant_id = a.tenant_id
 AND la.region = a.region
LEFT JOIN invoice_agg ia
  ON ia.account_id = a.account_id
 AND ia.tenant_id = a.tenant_id
 AND ia.region = a.region
LEFT JOIN ticket_agg ta
  ON ta.account_id = a.account_id
 AND ta.tenant_id = a.tenant_id
 AND ta.region = a.region;

CREATE OR REPLACE VIEW v_regional_revenue_kpis
WITH (security_barrier = true) AS
SELECT
    tenant_id,
    region,
    segment,
    COUNT(*)::INTEGER AS account_count,
    COALESCE(SUM(active_contract_count), 0)::INTEGER AS active_contract_count,
    COALESCE(SUM(active_arr_usd), 0)::NUMERIC(14, 2) AS total_active_arr_usd,
    COALESCE(SUM(billed_invoice_total_usd), 0)::NUMERIC(14, 2) AS total_billed_invoice_usd,
    COALESCE(SUM(paid_invoice_total_usd), 0)::NUMERIC(14, 2) AS total_paid_invoice_usd,
    COALESCE(SUM(open_invoice_total_usd), 0)::NUMERIC(14, 2) AS total_open_invoice_usd,
    COALESCE(SUM(open_ticket_count), 0)::INTEGER AS total_open_tickets,
    COALESCE(SUM(p1_open_ticket_count), 0)::INTEGER AS total_p1_open_tickets,
    COALESCE(SUM(sla_breached_ticket_count), 0)::INTEGER AS total_sla_breaches
FROM v_account_arr_summary
GROUP BY tenant_id, region, segment;

ALTER VIEW v_account_arr_summary OWNER TO semantic_owner;
ALTER VIEW v_regional_revenue_kpis OWNER TO semantic_owner;

REVOKE ALL ON v_account_arr_summary, v_regional_revenue_kpis FROM PUBLIC;
GRANT SELECT ON v_account_arr_summary, v_regional_revenue_kpis TO mcp_readonly;
