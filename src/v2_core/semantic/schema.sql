-- Enterprise v2-core Milestone 1 Schema, Least-Privilege Roles, RLS, and Seed Data
-- Target engine: PostgreSQL 16

-- 1. Lock down public schema DDL and provision non-superuser governance roles.
REVOKE ALL ON SCHEMA public FROM PUBLIC;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'semantic_owner') THEN
        CREATE ROLE semantic_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mcp_readonly') THEN
        CREATE ROLE mcp_readonly LOGIN PASSWORD 'mcp_readonly_dev' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO semantic_owner, mcp_readonly;

-- 2. Multi-tenant, multi-region relational schema with composite tenant/region FKs.
CREATE TABLE IF NOT EXISTS accounts (
    account_id   TEXT PRIMARY KEY,
    tenant_id    TEXT NOT NULL,
    region       TEXT NOT NULL CHECK (region IN ('EMEA', 'APAC', 'NA', 'IN')),
    account_name TEXT NOT NULL,
    segment      TEXT NOT NULL CHECK (segment IN ('Strategic', 'Enterprise', 'Growth')),
    industry     TEXT NOT NULL,
    risk_tier    TEXT NOT NULL CHECK (risk_tier IN ('LOW', 'MEDIUM', 'HIGH')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_accounts_scope UNIQUE (account_id, tenant_id, region)
);

CREATE TABLE IF NOT EXISTS contracts (
    contract_id               TEXT PRIMARY KEY,
    account_id                TEXT NOT NULL,
    tenant_id                 TEXT NOT NULL,
    region                    TEXT NOT NULL,
    contract_name             TEXT NOT NULL,
    status                    TEXT NOT NULL CHECK (status IN ('active', 'expired', 'draft', 'cancelled')),
    annual_contract_value_usd NUMERIC(14, 2) NOT NULL CHECK (annual_contract_value_usd >= 0),
    start_date                DATE NOT NULL,
    end_date                  DATE NOT NULL,
    CONSTRAINT uq_contracts_scope UNIQUE (contract_id, account_id, tenant_id, region),
    CONSTRAINT fk_contracts_account FOREIGN KEY (account_id, tenant_id, region)
        REFERENCES accounts (account_id, tenant_id, region) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS contract_line_items (
    line_item_id      TEXT PRIMARY KEY,
    contract_id       TEXT NOT NULL,
    account_id        TEXT NOT NULL,
    tenant_id         TEXT NOT NULL,
    region            TEXT NOT NULL,
    sku_code          TEXT NOT NULL,
    quantity          INTEGER NOT NULL CHECK (quantity > 0),
    annual_amount_usd NUMERIC(14, 2) NOT NULL CHECK (annual_amount_usd >= 0),
    CONSTRAINT fk_line_items_contract FOREIGN KEY (contract_id, account_id, tenant_id, region)
        REFERENCES contracts (contract_id, account_id, tenant_id, region) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id     TEXT PRIMARY KEY,
    contract_id    TEXT NOT NULL,
    account_id     TEXT NOT NULL,
    tenant_id      TEXT NOT NULL,
    region         TEXT NOT NULL,
    billing_period TEXT NOT NULL,
    amount_usd     NUMERIC(14, 2) NOT NULL CHECK (amount_usd >= 0),
    status         TEXT NOT NULL CHECK (status IN ('paid', 'open', 'overdue', 'void')),
    issued_at      DATE NOT NULL,
    due_date       DATE NOT NULL,
    CONSTRAINT fk_invoices_contract FOREIGN KEY (contract_id, account_id, tenant_id, region)
        REFERENCES contracts (contract_id, account_id, tenant_id, region) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS support_tickets (
    ticket_id    TEXT PRIMARY KEY,
    contract_id  TEXT NOT NULL,
    account_id   TEXT NOT NULL,
    tenant_id    TEXT NOT NULL,
    region       TEXT NOT NULL,
    severity     TEXT NOT NULL CHECK (severity IN ('P1', 'P2', 'P3')),
    status       TEXT NOT NULL CHECK (status IN ('open', 'escalated', 'resolved', 'closed')),
    category     TEXT NOT NULL,
    sla_breached BOOLEAN NOT NULL DEFAULT FALSE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_tickets_contract FOREIGN KEY (contract_id, account_id, tenant_id, region)
        REFERENCES contracts (contract_id, account_id, tenant_id, region) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_accounts_tenant_region ON accounts (tenant_id, region);
CREATE INDEX IF NOT EXISTS idx_contracts_scope ON contracts (tenant_id, region, account_id, status);
CREATE INDEX IF NOT EXISTS idx_line_items_scope ON contract_line_items (tenant_id, region, account_id, contract_id);
CREATE INDEX IF NOT EXISTS idx_invoices_scope ON invoices (tenant_id, region, account_id, status);
CREATE INDEX IF NOT EXISTS idx_tickets_scope ON support_tickets (tenant_id, region, account_id, status, severity);

-- 3. Deterministic multi-tenant, multi-region seed data with 1:N child fan-out.
INSERT INTO accounts (account_id, tenant_id, region, account_name, segment, industry, risk_tier)
VALUES
    ('ACC-A-01', 'TENANT_A', 'EMEA', 'EuroGrid Energy GmbH', 'Enterprise', 'Energy', 'HIGH'),
    ('ACC-A-02', 'TENANT_A', 'EMEA', 'Thames Clearing House', 'Strategic', 'BFSI', 'MEDIUM'),
    ('ACC-A-03', 'TENANT_A', 'APAC', 'Pacific Aero Manufacturing', 'Enterprise', 'Manufacturing', 'LOW'),
    ('ACC-A-04', 'TENANT_A', 'APAC', 'Apex Semiconductor Foundry', 'Strategic', 'High Tech', 'LOW'),
    ('ACC-B-01', 'TENANT_B', 'EMEA', 'Nordic Rail Systems AB', 'Enterprise', 'Logistics', 'HIGH'),
    ('ACC-B-02', 'TENANT_B', 'APAC', 'Marina Bay FinTech Pte', 'Strategic', 'BFSI', 'LOW')
ON CONFLICT (account_id) DO NOTHING;

INSERT INTO contracts (contract_id, account_id, tenant_id, region, contract_name, status, annual_contract_value_usd, start_date, end_date)
VALUES
    ('CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', 'EuroGrid Core Telemetry Grid', 'active', 120000.00, '2026-01-01', '2026-12-31'),
    ('CON-A-102', 'ACC-A-01', 'TENANT_A', 'EMEA', 'EuroGrid OT Anomaly Add-On', 'active', 80000.00, '2026-03-01', '2027-02-28'),
    ('CON-A-103', 'ACC-A-01', 'TENANT_A', 'EMEA', 'EuroGrid Legacy Pilot', 'expired', 50000.00, '2025-01-01', '2025-12-31'),
    ('CON-A-201', 'ACC-A-02', 'TENANT_A', 'EMEA', 'Thames Real-Time AML Mesh', 'active', 300000.00, '2026-02-01', '2027-01-31'),
    ('CON-A-301', 'ACC-A-03', 'TENANT_A', 'APAC', 'Pacific Aero Predictive Ops', 'active', 150000.00, '2026-04-01', '2027-03-31'),
    ('CON-A-401', 'ACC-A-04', 'TENANT_A', 'APAC', 'Apex Yield Analytics Platform', 'active', 250000.00, '2026-01-15', '2027-01-14'),
    ('CON-B-101', 'ACC-B-01', 'TENANT_B', 'EMEA', 'Nordic Rail Freight Control', 'active', 180000.00, '2026-01-01', '2026-12-31'),
    ('CON-B-201', 'ACC-B-02', 'TENANT_B', 'APAC', 'Marina Bay Treasury Compliance', 'active', 420000.00, '2026-05-01', '2027-04-30')
ON CONFLICT (contract_id) DO NOTHING;

INSERT INTO contract_line_items (line_item_id, contract_id, account_id, tenant_id, region, sku_code, quantity, annual_amount_usd)
VALUES
    -- CON-A-101 (3 line items = 120,000)
    ('LI-A-101-1', 'CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', 'SKU-CORE-SEATS', 100, 60000.00),
    ('LI-A-101-2', 'CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', 'SKU-EDGE-BRIDGE', 2, 40000.00),
    ('LI-A-101-3', 'CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', 'SKU-GOV-AUDIT', 1, 20000.00),
    -- CON-A-102 (2 line items = 80,000)
    ('LI-A-102-1', 'CON-A-102', 'ACC-A-01', 'TENANT_A', 'EMEA', 'SKU-OT-SENSOR', 50, 50000.00),
    ('LI-A-102-2', 'CON-A-102', 'ACC-A-01', 'TENANT_A', 'EMEA', 'SKU-SLA-24X7', 1, 30000.00),
    -- CON-A-103 expired (2 line items = 50,000)
    ('LI-A-103-1', 'CON-A-103', 'ACC-A-01', 'TENANT_A', 'EMEA', 'SKU-PILOT-BASE', 1, 30000.00),
    ('LI-A-103-2', 'CON-A-103', 'ACC-A-01', 'TENANT_A', 'EMEA', 'SKU-PILOT-EXT', 1, 20000.00),
    -- CON-A-201 (2 line items = 300,000)
    ('LI-A-201-1', 'CON-A-201', 'ACC-A-02', 'TENANT_A', 'EMEA', 'SKU-AML-ENGINE', 1, 200000.00),
    ('LI-A-201-2', 'CON-A-201', 'ACC-A-02', 'TENANT_A', 'EMEA', 'SKU-ZDR-MESH', 1, 100000.00),
    -- CON-A-301 (2 line items = 150,000)
    ('LI-A-301-1', 'CON-A-301', 'ACC-A-03', 'TENANT_A', 'APAC', 'SKU-PRED-MAINT', 1, 90000.00),
    ('LI-A-301-2', 'CON-A-301', 'ACC-A-03', 'TENANT_A', 'APAC', 'SKU-EDGE-GATEWAY', 3, 60000.00),
    -- CON-A-401 (2 line items = 250,000)
    ('LI-A-401-1', 'CON-A-401', 'ACC-A-04', 'TENANT_A', 'APAC', 'SKU-YIELD-AI', 1, 150000.00),
    ('LI-A-401-2', 'CON-A-401', 'ACC-A-04', 'TENANT_A', 'APAC', 'SKU-DELTA-SHARE', 1, 100000.00),
    -- CON-B-101 (2 line items = 180,000)
    ('LI-B-101-1', 'CON-B-101', 'ACC-B-01', 'TENANT_B', 'EMEA', 'SKU-RAIL-CORE', 1, 100000.00),
    ('LI-B-101-2', 'CON-B-101', 'ACC-B-01', 'TENANT_B', 'EMEA', 'SKU-CUSTOMS-API', 1, 80000.00),
    -- CON-B-201 (2 line items = 420,000)
    ('LI-B-201-1', 'CON-B-201', 'ACC-B-02', 'TENANT_B', 'APAC', 'SKU-TREASURY-AI', 1, 300000.00),
    ('LI-B-201-2', 'CON-B-201', 'ACC-B-02', 'TENANT_B', 'APAC', 'SKU-MAS-AUDIT', 1, 120000.00)
ON CONFLICT (line_item_id) DO NOTHING;

INSERT INTO invoices (invoice_id, contract_id, account_id, tenant_id, region, billing_period, amount_usd, status, issued_at, due_date)
VALUES
    -- ACC-A-01: billed=250,000 | paid=150,000 | open+overdue=100,000
    ('INV-A-1001', 'CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', '2026-H1', 60000.00, 'paid', '2026-01-05', '2026-02-04'),
    ('INV-A-1002', 'CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', '2026-H2', 60000.00, 'open', '2026-07-05', '2026-08-04'),
    ('INV-A-1003', 'CON-A-102', 'ACC-A-01', 'TENANT_A', 'EMEA', '2026-Q1', 40000.00, 'paid', '2026-03-05', '2026-04-04'),
    ('INV-A-1004', 'CON-A-102', 'ACC-A-01', 'TENANT_A', 'EMEA', '2026-Q3', 40000.00, 'overdue', '2026-09-05', '2026-10-05'),
    ('INV-A-1005', 'CON-A-103', 'ACC-A-01', 'TENANT_A', 'EMEA', '2025-FY', 50000.00, 'paid', '2025-01-10', '2025-02-09'),
    -- ACC-A-02: billed=300,000 | paid=200,000 | open=100,000
    ('INV-A-2001', 'CON-A-201', 'ACC-A-02', 'TENANT_A', 'EMEA', '2026-Q1', 100000.00, 'paid', '2026-02-01', '2026-03-03'),
    ('INV-A-2002', 'CON-A-201', 'ACC-A-02', 'TENANT_A', 'EMEA', '2026-Q2', 100000.00, 'paid', '2026-05-01', '2026-05-31'),
    ('INV-A-2003', 'CON-A-201', 'ACC-A-02', 'TENANT_A', 'EMEA', '2026-Q3', 100000.00, 'open', '2026-08-01', '2026-08-31'),
    -- ACC-A-03: billed=150,000 | paid=75,000 | open=75,000
    ('INV-A-3001', 'CON-A-301', 'ACC-A-03', 'TENANT_A', 'APAC', '2026-H1', 75000.00, 'paid', '2026-04-01', '2026-05-01'),
    ('INV-A-3002', 'CON-A-301', 'ACC-A-03', 'TENANT_A', 'APAC', '2026-H2', 75000.00, 'open', '2026-10-01', '2026-10-31'),
    -- ACC-A-04: billed=250,000 (void excluded) | paid=250,000 | open=0
    ('INV-A-4001', 'CON-A-401', 'ACC-A-04', 'TENANT_A', 'APAC', '2026-FY', 250000.00, 'paid', '2026-01-20', '2026-02-19'),
    ('INV-A-4002', 'CON-A-401', 'ACC-A-04', 'TENANT_A', 'APAC', '2026-DUP', 25000.00, 'void', '2026-01-21', '2026-02-20'),
    -- ACC-B-01: billed=180,000 | paid=90,000 | open=90,000
    ('INV-B-1001', 'CON-B-101', 'ACC-B-01', 'TENANT_B', 'EMEA', '2026-H1', 90000.00, 'paid', '2026-01-10', '2026-02-09'),
    ('INV-B-1002', 'CON-B-101', 'ACC-B-01', 'TENANT_B', 'EMEA', '2026-H2', 90000.00, 'overdue', '2026-07-10', '2026-08-09'),
    -- ACC-B-02: billed=420,000 | paid=210,000 | open=210,000
    ('INV-B-2001', 'CON-B-201', 'ACC-B-02', 'TENANT_B', 'APAC', '2026-H1', 210000.00, 'paid', '2026-05-05', '2026-06-04'),
    ('INV-B-2002', 'CON-B-201', 'ACC-B-02', 'TENANT_B', 'APAC', '2026-H2', 210000.00, 'open', '2026-11-05', '2026-12-05')
ON CONFLICT (invoice_id) DO NOTHING;

INSERT INTO support_tickets (ticket_id, contract_id, account_id, tenant_id, region, severity, status, category, sla_breached)
VALUES
    -- ACC-A-01: 6 total | 3 open/escalated (2 P1, 2 sla_breached)
    ('TKT-A-01', 'CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', 'P1', 'escalated', 'Connector Lag', TRUE),
    ('TKT-A-02', 'CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', 'P2', 'open', 'Auth Token', FALSE),
    ('TKT-A-03', 'CON-A-101', 'ACC-A-01', 'TENANT_A', 'EMEA', 'P3', 'resolved', 'Schema Mapping', FALSE),
    ('TKT-A-04', 'CON-A-102', 'ACC-A-01', 'TENANT_A', 'EMEA', 'P1', 'open', 'Telemetry Drop', TRUE),
    ('TKT-A-05', 'CON-A-102', 'ACC-A-01', 'TENANT_A', 'EMEA', 'P2', 'closed', 'Onboarding', FALSE),
    ('TKT-A-06', 'CON-A-103', 'ACC-A-01', 'TENANT_A', 'EMEA', 'P3', 'closed', 'Decommission', FALSE),
    -- ACC-A-02: 2 total | 1 open (1 P1, 1 sla_breached)
    ('TKT-A-07', 'CON-A-201', 'ACC-A-02', 'TENANT_A', 'EMEA', 'P1', 'open', 'Compliance Audit', TRUE),
    ('TKT-A-08', 'CON-A-201', 'ACC-A-02', 'TENANT_A', 'EMEA', 'P2', 'resolved', 'Latency', FALSE),
    -- ACC-A-03: 2 total | 1 open (0 P1, 0 sla_breached)
    ('TKT-A-09', 'CON-A-301', 'ACC-A-03', 'TENANT_A', 'APAC', 'P2', 'open', 'Query Quota', FALSE),
    ('TKT-A-10', 'CON-A-301', 'ACC-A-03', 'TENANT_A', 'APAC', 'P3', 'resolved', 'Dashboard Sync', FALSE),
    -- ACC-A-04: 1 total | 0 open
    ('TKT-A-11', 'CON-A-401', 'ACC-A-04', 'TENANT_A', 'APAC', 'P3', 'closed', 'RBAC Setup', FALSE),
    -- ACC-B-01: 2 total | 2 open/escalated (1 P1, 1 sla_breached)
    ('TKT-B-01', 'CON-B-101', 'ACC-B-01', 'TENANT_B', 'EMEA', 'P1', 'escalated', 'Webhook Timeout', TRUE),
    ('TKT-B-02', 'CON-B-101', 'ACC-B-01', 'TENANT_B', 'EMEA', 'P2', 'open', 'EDI Drift', FALSE),
    -- ACC-B-02: 1 total | 1 open (0 P1, 0 sla_breached)
    ('TKT-B-03', 'CON-B-201', 'ACC-B-02', 'TENANT_B', 'APAC', 'P2', 'open', 'Report Export', FALSE)
ON CONFLICT (ticket_id) DO NOTHING;

-- 4. Transfer table ownership to non-superuser semantic_owner, block raw table SELECT
--    from mcp_readonly, and enforce PostgreSQL Row-Level Security on all 5 tables.
ALTER TABLE accounts OWNER TO semantic_owner;
ALTER TABLE contracts OWNER TO semantic_owner;
ALTER TABLE contract_line_items OWNER TO semantic_owner;
ALTER TABLE invoices OWNER TO semantic_owner;
ALTER TABLE support_tickets OWNER TO semantic_owner;

REVOKE ALL ON accounts, contracts, contract_line_items, invoices, support_tickets FROM PUBLIC, mcp_readonly;

ALTER TABLE accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE accounts FORCE ROW LEVEL SECURITY;

ALTER TABLE contracts ENABLE ROW LEVEL SECURITY;
ALTER TABLE contracts FORCE ROW LEVEL SECURITY;

ALTER TABLE contract_line_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract_line_items FORCE ROW LEVEL SECURITY;

ALTER TABLE invoices ENABLE ROW LEVEL SECURITY;
ALTER TABLE invoices FORCE ROW LEVEL SECURITY;

ALTER TABLE support_tickets ENABLE ROW LEVEL SECURITY;
ALTER TABLE support_tickets FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_region_isolation ON accounts;
CREATE POLICY tenant_region_isolation ON accounts
    FOR SELECT
    TO PUBLIC
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        AND region = ANY(
            string_to_array(COALESCE(current_setting('app.allowed_regions', true), ''), ',')
        )
    );

DROP POLICY IF EXISTS tenant_region_isolation ON contracts;
CREATE POLICY tenant_region_isolation ON contracts
    FOR SELECT
    TO PUBLIC
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        AND region = ANY(
            string_to_array(COALESCE(current_setting('app.allowed_regions', true), ''), ',')
        )
    );

DROP POLICY IF EXISTS tenant_region_isolation ON contract_line_items;
CREATE POLICY tenant_region_isolation ON contract_line_items
    FOR SELECT
    TO PUBLIC
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        AND region = ANY(
            string_to_array(COALESCE(current_setting('app.allowed_regions', true), ''), ',')
        )
    );

DROP POLICY IF EXISTS tenant_region_isolation ON invoices;
CREATE POLICY tenant_region_isolation ON invoices
    FOR SELECT
    TO PUBLIC
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        AND region = ANY(
            string_to_array(COALESCE(current_setting('app.allowed_regions', true), ''), ',')
        )
    );

DROP POLICY IF EXISTS tenant_region_isolation ON support_tickets;
CREATE POLICY tenant_region_isolation ON support_tickets
    FOR SELECT
    TO PUBLIC
    USING (
        tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        AND region = ANY(
            string_to_array(COALESCE(current_setting('app.allowed_regions', true), ''), ',')
        )
    );
