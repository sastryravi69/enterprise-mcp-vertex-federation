# GCP Zero-Trust AI Control Plane

**Enterprise Semantic Federation, FinOps Guardrails & Tamper-Evident Governance for Salesforce Data Cloud + Azure Databricks + Google Cloud Vertex AI**

---

## Executive Summary

Enterprise Agentic AI across **Salesforce Agentforce**, **Azure Databricks**, and **Google Cloud Vertex AI** routinely fails in production for two architectural reasons—even when individual cloud perimeters are encrypted:

1. **Semantic Drift & Multi-Table Fan-Out Inflation:** Allowing LLMs to generate ad-hoc SQL across normalized ERP/CRM tables (`accounts -> contracts -> contract_line_items -> invoices -> support_tickets`) triggers Cartesian join multiplication. In our verified baseline dataset, a naive 5-table join on a single account (`ACC-A-01`) expands into **26 rows** and inflates `$200,000.00` active ARR by **14x to `$2,800,000.00`** (and inflates billed invoices from `$250,000.00` to `$1,400,000.00`).
2. **The Triple-Meter Cost Trap:** Unbounded agent loops and cache misses trigger simultaneous metering across **three cloud bills**—Salesforce Data Cloud credits, Azure Databricks SQL DBUs, and Vertex AI LLM tokens—with zero cross-tenant budget breakers or confidence-aware tiering.

This repository implements a **vendor-neutral, contract-first GCP Zero-Trust AI Control Plane** that blocks raw Text-to-SQL, locks aggregation grain via certified semantic views, enforces database-native tenant/region isolation, caps all three FinOps meters deterministically, and logs every decision to a Splunk-ready SHA-256 hash chain.

---

## 4-Zone Enterprise Federation Architecture

![GCP Zero-Trust Enterprise Federation Architecture](architecture/gcp_enterprise_federation_arch.svg)

*(Editable Draw.io source: [architecture/gcp_enterprise_federation_arch.drawio](architecture/gcp_enterprise_federation_arch.drawio) · High-Res PNG: [architecture/gcp_enterprise_federation_arch_highres.png](architecture/gcp_enterprise_federation_arch_highres.png) · Generator: [scripts/generate_v2_architecture.py](scripts/generate_v2_architecture.py).)*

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

    subgraph Z3["ZONE 3: GCP VPC-SC — Zero-Trust AI Control Plane"]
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

## Core Control Plane vs. Cloud Integrations

Because [interfaces.py](src/v2_core/interfaces.py) and [security_context.py](src/v2_core/security_context.py) use pure Python stdlib types with zero vendor SDK lock-in, the governance, routing, caching, and audit control plane runs standalone locally and plugs directly into managed cloud services:

| Layer | Core Control Plane (Built & Verified) | Production Cloud Integrations |
|---|---|---|
| **Identity & Context** | Frozen `SecurityContext` (`subject`, `tenant_id`, `roles`, `allowed_regions`, `clearance_level`, `auth_method`, `trace_id`) + `AuthProvider` / `AuthzEngine` ABCs | Apigee + Entra ID / Salesforce OIDC JWT validator issuing `SecurityContext` via Workload Identity Federation |
| **Semantic Governance** | `SemanticBackend` ABC, `metrics.yaml` allow-list, `3000ms` statement timeout, `PostgresSemanticBackend` (PG 16 `FORCE ROW LEVEL SECURITY` + grain-locked CTE views), and `StubSemanticBackend` | `DatabricksSqlSemanticBackend` running identical `metrics.yaml` contracts against Azure Databricks Unity Catalog SQL Warehouse over Private Link / Delta Sharing |
| **FinOps Cascade & Guardrails** | `CascadeModelRouter` (`gemini-2.5-flash` -> `gemini-2.5-pro` escalation on confidence `< 0.75` or invalid JSON schema) + `DeterministicBudgetGuardrail` (`max_hops=4`, `max_tokens_per_request=8000`, daily tenant USD cap -> `CircuitBreakerTrippedError`) | Live Vertex AI Gemini 2.5 endpoints inside VPC Service Controls (Zero Data Retention) wired into the `inference_fn` adapter |
| **Tenant-Safe Cache** | `TtlResponseCache` with SHA-256 keys scoped strictly to `(tenant_id, sorted(allowed_regions), metric_id, sorted_filters)` + Redis / thread-safe in-memory fallback (`$0.00` cache hits, 0 DB calls) | Managed **GCP Memorystore for Redis** connection string via `V2_REDIS_URL` |
| **DLP, Secrets & Audit** | `HashChainedJsonAuditSink` emitting Splunk/Loki JSONL records (`prev_hash` + `sha256_digest` + `verify_chain()`) + `DlpProvider` / `SecretProvider` / `TelemetryExporter` ABCs | **Cloud Sensitive Data Protection (SDP)**, **Cloud KMS (CMEK)**, **Secret Manager**, **Cloud Logging / OpenTelemetry**, and **Splunk HEC** sink |
| **Quality & Evals** | 10-case `golden_dataset.yaml` semantic fidelity & zero-leak regression suite (`test_semantic_fidelity.py`) + Layer 2/3 suite (`test_m2_finops_and_audit.py`) | GitHub Actions / Cloud Build CI gate blocking Cloud Run deployment on any drift, leak, or cost regression |

---

## Quickstart & Testing

Run the Layer 2/3 FinOps, Cache, Audit & Golden Eval suite (pure Python, zero cloud credentials required):

```powershell
.\.venv\Scripts\pytest.exe tests/test_m2_finops_and_audit.py tests/evals/test_semantic_fidelity.py -v
```
Verifies Flash-to-Pro cascade routing, tenant- and region-scoped cache isolation, hop/token/daily-budget circuit breakers, cryptographic audit hash-chain validation, and all 10 multi-table golden evaluation cases.

Run the 1-command local demo runner:

```powershell
.\.venv\Scripts\python.exe scripts/run_v2_demo.py --backend stub
```
Executes an offline dry-run demonstrating fan-out accuracy (`14x` inflation prevented), tenant/region RLS isolation, `$0.00` cache hits, Flash-to-Pro confidence escalation, runaway loop circuit breaking, and `HashChainedJsonAuditSink.verify_chain()` verification.

> **Optional Local PostgreSQL 16 Verification:** Local PostgreSQL RLS tests ([tests/test_m1_semantic_rls.py](tests/test_m1_semantic_rls.py)) are optional on developer workstations because production deployments swap `SemanticBackend` directly to **GCP Cloud Run + Azure Databricks Unity Catalog**. For local PostgreSQL 16 verification, bootstrap via [scripts/init_local_postgres.ps1](scripts/init_local_postgres.ps1) (or `docker compose up -d`) and run `.\.venv\Scripts\pytest.exe tests/test_m1_semantic_rls.py -v`.
