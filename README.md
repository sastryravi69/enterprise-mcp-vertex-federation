# GCP Zero-Trust AI Control Plane (`v2-core`)

**Enterprise Semantic Federation, FinOps Guardrails & Tamper-Evident Governance for Salesforce Data Cloud + Azure Databricks + Google Cloud Vertex AI**

---

## Executive Summary

Enterprise Agentic AI across **Salesforce Agentforce**, **Azure Databricks**, and **Google Cloud Vertex AI** routinely fails in production for two architectural reasons—even when individual cloud perimeters are encrypted:

1. **Semantic Drift & Multi-Table Fan-Out Inflation:** Allowing LLMs to generate ad-hoc SQL across normalized ERP/CRM tables (`accounts -> contracts -> contract_line_items -> invoices -> support_tickets`) triggers Cartesian join multiplication. In our verified baseline dataset, a naive 5-table join on a single account (`ACC-A-01`) expands into **26 rows** and inflates `$200,000.00` active ARR by **14x to `$2,800,000.00`** (and inflates billed invoices from `$250,000.00` to `$1,400,000.00`).
2. **The Triple-Meter Cost Trap:** Unbounded agent loops and cache misses trigger simultaneous metering across **three cloud bills**—Salesforce Data Cloud credits, Azure Databricks SQL DBUs, and Vertex AI LLM tokens—with zero cross-tenant budget breakers or confidence-aware tiering.

Branch **`v2-core`** (upgraded from the frozen `v1-poc` tag) implements a **vendor-neutral, contract-first GCP Zero-Trust AI Control Plane** that blocks raw Text-to-SQL, locks aggregation grain via certified semantic views, enforces database-native tenant/region isolation, caps all three FinOps meters deterministically, and logs every decision to a Splunk-ready SHA-256 hash chain.

---

## 4-Zone Enterprise Federation Architecture

![GCP Zero-Trust Enterprise Federation Architecture](docs/gcp_enterprise_federation_arch.svg)

*(Editable Draw.io source: [docs/gcp_enterprise_federation_arch.drawio](docs/gcp_enterprise_federation_arch.drawio) · Generator: [scripts/generate_v2_architecture.py](scripts/generate_v2_architecture.py) · Frozen `v1-poc` blueprint preserved in [architecture/](architecture/).)*

```mermaid
flowchart LR
    subgraph Z1["ZONE 1: Salesforce Hyperforce & Data Cloud"]
        SF_UI["Sales / Service / Deal Desk UI (OIDC + JWT)"]
        SF_DC["Salesforce Data Cloud (Zero-Copy Consumer)"]
        SF_TRUST["Einstein Trust Layer (Grounding + ZDR)"]
        SF_PC["Salesforce Private Connect (OAuth JWT + mTLS)"]
        SF_UI --> SF_DC
        SF_DC --> SF_TRUST
        SF_TRUST --> SF_PC
    end

    subgraph Z2["ZONE 2: Azure Private VNet — Databricks Unity Catalog"]
        ADLS["ADLS Gen2 Delta Lake (CMEK Medallion Gold)"]
        UC_VIEWS["Certified Grain-Locked Views (CTE Pre-Agg)"]
        UC_RLS["Unity Catalog RLS & Dynamic Column Masks"]
        UC_SHARE["Delta Sharing / Iceberg Uniform (Zero-Copy)"]
        ADLS --> UC_VIEWS
        UC_VIEWS --> UC_RLS
        UC_RLS --> UC_SHARE
    end

    subgraph Z3["ZONE 3: GCP VPC-SC — Zero-Trust AI Control Plane (v2-core)"]
        APIGEE["Apigee + VPC-SC (OIDC -> SecurityContext)"]
        MCP["Cloud Run MCP Gateway (SemanticBackend + metrics.yaml)"]
        CACHE["Memorystore Redis (TtlResponseCache: SHA-256 Scoped)"]
        FLASH["Vertex AI gemini-2.5-flash (Tier 1 Lookup)"]
        PRO["Vertex AI gemini-2.5-pro (Tier 2 Synthesis / Escalate)"]
        BREAKER["DeterministicBudgetGuardrail (4 Hops | 8K Tok | Tenant USD)"]
        SDP["Cloud SDP DLP + Cloud KMS CMEK + Secret Manager"]
        APIGEE --> MCP
        MCP <--> CACHE
        MCP --> FLASH
        MCP --> PRO
        FLASH -. "Conf < 0.75 or Schema Fail" .-> PRO
        FLASH --- BREAKER
        PRO --- BREAKER
        MCP --- SDP
    end

    subgraph Z4["ZONE 4: Telemetry, Immutable Audit & CI Eval Gate"]
        OTEL["OpenTelemetry & Cloud Logging (trace_id)"]
        SPLUNK["Splunk HEC / SIEM (HashChainedJsonAuditSink)"]
        EVAL["CI Golden Eval Gate (golden_dataset.yaml: 10 Cases)"]
    end

    UC_SHARE -. "Zero-Copy Federation" .-> SF_DC
    SF_PC <-->|"Private Connect mTLS"| APIGEE
    MCP <-->|"Parameterized Metric Queries (3000ms Cap)"| UC_VIEWS
    APIGEE --> OTEL
    BREAKER --> SPLUNK
    MCP -. "Regression Gate" .-> EVAL
```

---

## 80/20 Platform Split: Built Today vs. Cloud Sandbox Wiring

Because [interfaces.py](src/v2_core/interfaces.py) and [security_context.py](src/v2_core/security_context.py) use pure Python stdlib types with zero vendor SDK lock-in, **~80% of the governance, routing, caching, and audit control plane is already built and verified on `v2-core`**:

| Layer | Already Engineered & Verified in `v2-core` (Today) | Plugged In Upon GCP / Cloud Sandbox Approval (20% Wiring) |
|---|---|---|
| **Identity & Context** | Frozen `SecurityContext` (`subject`, `tenant_id`, `roles`, `allowed_regions`, `clearance_level`, `auth_method`, `trace_id`) + `AuthProvider` / `AuthzEngine` ABCs | Apigee + Entra ID / Salesforce OIDC JWT validator issuing `SecurityContext` via Workload Identity Federation |
| **Semantic Governance** | `SemanticBackend` ABC, `metrics.yaml` allow-list, `3000ms` statement timeout, `PostgresSemanticBackend` (PG 16 `FORCE ROW LEVEL SECURITY` + grain-locked CTE views), and `StubSemanticBackend` | `DatabricksSqlSemanticBackend` running identical `metrics.yaml` contracts against Azure Databricks Unity Catalog SQL Warehouse over Private Link / Delta Sharing |
| **FinOps Cascade & Guardrails** | `CascadeModelRouter` (`gemini-2.5-flash` -> `gemini-2.5-pro` escalation on confidence `< 0.75` or invalid JSON schema) + `DeterministicBudgetGuardrail` (`max_hops=4`, `max_tokens_per_request=8000`, daily tenant USD cap -> `CircuitBreakerTrippedError`) | Live Vertex AI Gemini 2.5 endpoints inside VPC Service Controls (Zero Data Retention) wired into the `inference_fn` adapter |
| **Tenant-Safe Cache** | `TtlResponseCache` with SHA-256 keys scoped strictly to `(tenant_id, sorted(allowed_regions), metric_id, sorted_filters)` + Redis / thread-safe in-memory fallback (`$0.00` cache hits, 0 DB calls) | Managed **GCP Memorystore for Redis** connection string via `V2_REDIS_URL` |
| **DLP, Secrets & Audit** | `HashChainedJsonAuditSink` emitting Splunk/Loki JSONL records (`prev_hash` + `sha256_digest` + `verify_chain()`) + `DlpProvider` / `SecretProvider` / `TelemetryExporter` ABCs | **Cloud Sensitive Data Protection (SDP)**, **Cloud KMS (CMEK)**, **Secret Manager**, **Cloud Logging / OpenTelemetry**, and **Splunk HEC** sink |
| **Quality & Evals** | 10-case `golden_dataset.yaml` semantic fidelity & zero-leak regression suite (`test_semantic_fidelity.py`) + Layer 2/3 suite (`test_m2_finops_and_audit.py`) | GitHub Actions / Cloud Build CI gate blocking Cloud Run deployment on any drift, leak, or cost regression |

---

## Reproducible Control-Plane Verification

Run the Layer 2/3 FinOps, Cache, Audit & Golden Eval suite (pure Python, zero cloud credentials required):

```powershell
.\.venv\Scripts\pytest.exe tests/test_m2_finops_and_audit.py tests/evals/test_semantic_fidelity.py -v
```

Observed result:
```text
tests/test_m2_finops_and_audit.py::test_flash_lookup_and_repeat_cache_hit_zero_cost_zero_backend_calls PASSED
tests/test_m2_finops_and_audit.py::test_cross_tenant_and_cross_region_cache_isolation PASSED
tests/test_m2_finops_and_audit.py::test_low_confidence_and_malformed_flash_escalate_to_pro PASSED
tests/test_m2_finops_and_audit.py::test_circuit_breakers_trip_on_hop_limit_token_limit_and_daily_budget PASSED
tests/test_m2_finops_and_audit.py::test_hash_chained_audit_sink_detects_tampering_and_deletion PASSED
tests/evals/test_semantic_fidelity.py::test_golden_semantic_fidelity_and_isolation[eval-01..eval-10] PASSED (10/10)
============================== 15 passed in 1.08s ==============================
```

Run the 1-command Office Demo Runner:

```powershell
.\.venv\Scripts\python.exe scripts/run_v2_demo.py --backend stub
```

Observed sample output:
```text
==============================================================================
  [OFFLINE STUB MODE — LIVE POSTGRES RLS PENDING]
==============================================================================

v2-core Enterprise Governance & FinOps Demo (backend=stub, cache=memory)
------------------------------------------------------------------------------

[Scenario 1] Multi-Table Fan-Out Accuracy (ACC-A-01 | EuroGrid Energy GmbH)
  Naive 5-table join (NO grain lock): joined_rows=26, inflated_ARR=$2,800,000.00, inflated_invoices=$1,400,000.00
  Governed view (v_account_arr_summary): active_contracts=2, exact_ARR=$200,000.00, billed_invoices=$250,000.00, open_invoices=$100,000.00, open_tickets=3

[Scenario 2] Tenant & Region Isolation (EMEA vs. APAC SecurityContext)
  TENANT_A | allowed_regions=('EMEA',) -> 2 rows: ['ACC-A-02', 'ACC-A-01']
  TENANT_A | allowed_regions=('APAC',) -> 2 rows: ['ACC-A-04', 'ACC-A-03']

[Scenario 3] Triple-Meter FinOps Guardrails
  1) Repeat query cache hit: cache_hit=True, backend_calls=0, estimated_cost_usd=$0.00
  2) Flash->Pro cascade escalation: initial=flash, final=pro (gemini-2.5-pro), escalated=True, reason=flash_confidence_below_threshold (0.61 < 0.75), hops_used=2, cost=$0.001092
  3) Runaway loop halted cleanly: CircuitBreakerTrippedError (reason=max_hops_exceeded, current=5, limit=4)

[Scenario 4] Splunk-Ready Audit Trail & Hash Chain Verification
  Audit records written: 5 -> ...\data\v2_demo_audit.jsonl
  verify_chain() == True
```

> **Note on Local PostgreSQL 16 Verification:** Local PostgreSQL RLS tests ([tests/test_m1_semantic_rls.py](tests/test_m1_semantic_rls.py)) are optional on developer workstations because the target enterprise PoC swaps `SemanticBackend` directly to **GCP Cloud Run + Azure Databricks Unity Catalog**. For local PostgreSQL 16 verification, bootstrap via [scripts/init_local_postgres.ps1](scripts/init_local_postgres.ps1) (or `docker compose up -d`) and run `.\.venv\Scripts\pytest.exe tests/test_m1_semantic_rls.py -v`.

---

## 2-Week GCP Tracer Bullet Proposal

To move from verified control-plane simulation to a live non-production enterprise tracer bullet:

### Cloud Prerequisites Requested
1. **Non-Prod GCP Sandbox Project:** VPC Service Controls perimeter, Cloud Run (MCP Gateway), Vertex AI (`gemini-2.5-flash` & `gemini-2.5-pro` with Zero Data Retention), Memorystore for Redis, Cloud SDP, Cloud KMS (CMEK), and Secret Manager.
2. **Federated Identity:** Workload Identity Federation mapping Entra ID / Salesforce OIDC claims into `SecurityContext` (`tenant_id`, `allowed_regions`, `roles`) with zero static API keys.
3. **Databricks Unity Catalog Read-Only Access:** Service principal with `SELECT` restricted exclusively to **2 certified governed views** (`v_account_arr_summary` and `v_regional_revenue_kpis`) backed by Unity Catalog RLS and dynamic column masks.
4. **Salesforce Non-Prod Sandbox:** Data Cloud Zero-Copy external model + Named Credential over Private Connect to Apigee.

### Measurable Exit Gates (Week 2 Sign-Off)
| Exit Gate | Target Threshold | Verification Mechanism |
|---|---|---|
| **Latency (p95)** | `<= 1,200 ms` Flash path (`< 50 ms` Redis cache hit); `< 3,000 ms` SQL warehouse timeout enforced | OpenTelemetry `trace_id` end-to-end spans |
| **Golden Eval Accuracy** | `100%` pass (`10/10`) on `tests/evals/golden_dataset.yaml`; **0%** fan-out drift | Automated CI/CD eval run against live Unity Catalog views |
| **Zero-Leak Isolation** | `0` cross-tenant or cross-region rows returned across negative probes | Live Unity Catalog RLS + tenant/region cache-key probes |
| **FinOps CPI Cost Ledger** | Full per-query attribution (Data Cloud + DBUs + Vertex AI tokens); `$0.00` LLM/DB cost on cache hits; verified `CircuitBreakerTrippedError` halt | `DeterministicBudgetGuardrail` + Splunk telemetry export |
| **Audit Chain Integrity** | `HashChainedJsonAuditSink.verify_chain() == True` with `100%` events streamed to Splunk HEC | Live Splunk index query + SHA-256 chain validation |

---

## Frozen `v1-poc` Baseline Reference
The original SQLite + stdio MCP PoC baseline is preserved at Git tag `v1-poc` (`git checkout v1-poc`) with legacy CLI commands (`gcc-poc demo`, `gcc-poc ask`, `gcc-poc finops-sim`) and the v1 blueprint in [architecture/hybrid_edge_to_cloud_blueprint.drawio](architecture/hybrid_edge_to_cloud_blueprint.drawio).
