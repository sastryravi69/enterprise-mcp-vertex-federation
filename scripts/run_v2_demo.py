"""1-Command Office Demo Runner for v2-core (Layers 1, 2, and 3).

Usage:
    python scripts/run_v2_demo.py --backend auto
    python scripts/run_v2_demo.py --backend stub
    python scripts/run_v2_demo.py --backend postgres
"""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

# Ensure clean UTF-8 output on Windows PowerShell consoles
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from v2_core.interfaces import SemanticBackend, SemanticBackendError
from v2_core.router import (
    CascadeModelRouter,
    CircuitBreakerTrippedError,
    DeterministicBudgetGuardrail,
    InferenceOutput,
    TtlResponseCache,
)
from v2_core.security_context import SecurityContext, SemanticResult
from v2_core.semantic import PostgresSemanticBackend, StubSemanticBackend
from v2_core.telemetry import HashChainedJsonAuditSink

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEMO_AUDIT_PATH = PROJECT_ROOT / "data" / "v2_demo_audit.jsonl"
OFFLINE_STUB_BANNER = "[OFFLINE STUB MODE — LIVE POSTGRES RLS PENDING]"


def _select_backend(requested_mode: str) -> tuple[SemanticBackend, str]:
    if requested_mode == "stub":
        return StubSemanticBackend(), "stub"

    probe_ctx = SecurityContext(
        subject="demo-probe@tenant-a.example",
        tenant_id="TENANT_A",
        roles=("semantic_reader",),
        allowed_regions=("EMEA",),
    )
    pg_backend = PostgresSemanticBackend()
    try:
        pg_backend.execute_metric(
            probe_ctx, "account_arr_summary", filters={"account_id": "ACC-A-01"}
        )
        return pg_backend, "postgres"
    except SemanticBackendError as exc:
        if requested_mode == "postgres":
            raise RuntimeError(
                f"PostgreSQL backend explicitly requested (--backend postgres), but connection failed: {exc}"
            ) from exc
        print(f"\n{'=' * 78}")
        print(f"  {OFFLINE_STUB_BANNER}")
        print(f"  Reason: {exc}")
        print(f"{'=' * 78}\n")
        return StubSemanticBackend(), "stub"


def _compute_naive_baseline(
    ctx: SecurityContext, account_id: str
) -> dict[str, Any]:
    # Compute naive Cartesian multi-table join math directly from seed grain for Scenario 1 contrast
    return StubSemanticBackend.naive_unaggregated_join_summary(ctx, account_id)


def run_demo(backend_mode: str = "auto", audit_path: Path = DEFAULT_DEMO_AUDIT_PATH) -> int:
    if backend_mode == "stub":
        print(f"\n{'=' * 78}")
        print(f"  {OFFLINE_STUB_BANNER}")
        print(f"{'=' * 78}\n")

    backend, active_mode = _select_backend(backend_mode)
    if audit_path.exists():
        audit_path.unlink()

    audit_sink = HashChainedJsonAuditSink(audit_path)
    cache = TtlResponseCache()
    guardrail = DeterministicBudgetGuardrail(
        max_hops=4, max_tokens_per_request=8000, daily_tenant_budget_usd=25.0
    )
    router = CascadeModelRouter(
        backend=backend,
        guardrail=guardrail,
        cache=cache,
        audit_sink=audit_sink,
    )

    print(f"v2-core Enterprise Governance & FinOps Demo (backend={active_mode}, cache={cache.backend_mode})")
    print("-" * 78)

    # ------------------------------------------------------------------
    # Scenario 1: Fan-Out Accuracy (Naive Join vs. Governed View)
    # ------------------------------------------------------------------
    print("\n[Scenario 1] Multi-Table Fan-Out Accuracy (ACC-A-01 | EuroGrid Energy GmbH)")
    emea_ctx = SecurityContext(
        subject="cfo-analyst@tenant-a.example",
        tenant_id="TENANT_A",
        roles=("semantic_reader",),
        allowed_regions=("EMEA",),
    )
    naive = _compute_naive_baseline(emea_ctx, "ACC-A-01")
    governed = router.execute(
        "Get account ARR summary for ACC-A-01.",
        emea_ctx,
        metric_id="account_arr_summary",
        filters={"account_id": "ACC-A-01"},
    )
    row = governed.rows[0]
    print(
        f"  Naive 5-table join (NO grain lock): "
        f"joined_rows={naive['joined_row_count']}, "
        f"inflated_ARR=${naive['inflated_active_arr_usd']:,.2f}, "
        f"inflated_invoices=${naive['inflated_invoice_total_usd']:,.2f}"
    )
    print(
        f"  Governed view ({governed.sql_view_used}): "
        f"active_contracts={row['active_contract_count']}, "
        f"exact_ARR=${row['active_arr_usd']:,.2f}, "
        f"billed_invoices=${row['billed_invoice_total_usd']:,.2f}, "
        f"open_invoices=${row['open_invoice_total_usd']:,.2f}, "
        f"open_tickets={row['open_ticket_count']}"
    )

    # ------------------------------------------------------------------
    # Scenario 2: Tenant & Region Isolation (EMEA vs. APAC)
    # ------------------------------------------------------------------
    print("\n[Scenario 2] Tenant & Region Isolation (EMEA vs. APAC SecurityContext)")
    apac_ctx = SecurityContext(
        subject="apac-lead@tenant-a.example",
        tenant_id="TENANT_A",
        roles=("semantic_reader",),
        allowed_regions=("APAC",),
    )
    emea_all = router.execute(
        "List account ARR summary.", emea_ctx, metric_id="account_arr_summary"
    )
    apac_all = router.execute(
        "List account ARR summary.", apac_ctx, metric_id="account_arr_summary"
    )
    print(
        f"  TENANT_A | allowed_regions=('EMEA',) -> {emea_all.row_count} rows: "
        f"{[r['account_id'] for r in emea_all.rows]}"
    )
    print(
        f"  TENANT_A | allowed_regions=('APAC',) -> {apac_all.row_count} rows: "
        f"{[r['account_id'] for r in apac_all.rows]}"
    )

    # ------------------------------------------------------------------
    # Scenario 3: Triple-Meter FinOps Guardrails (Cache Hit, Escalation, Hop Breaker)
    # ------------------------------------------------------------------
    print("\n[Scenario 3] Triple-Meter FinOps Guardrails")
    repeat_hit = router.execute(
        "Get account ARR summary for ACC-A-01.",
        emea_ctx,
        metric_id="account_arr_summary",
        filters={"account_id": "ACC-A-01"},
    )
    print(
        f"  1) Repeat query cache hit: cache_hit={repeat_hit.cache_hit}, "
        f"backend_calls={repeat_hit.backend_calls}, estimated_cost_usd=${repeat_hit.estimated_cost_usd:.2f}"
    )

    def _low_conf_flash_fn(
        tier: str,
        model_id: str,
        prompt: str,
        semantic_result: SemanticResult,
        ctx: SecurityContext,
    ) -> InferenceOutput:
        if tier == "flash":
            return InferenceOutput(
                raw_text=json.dumps(
                    {
                        "summary": "Low-confidence Flash draft",
                        "metric_id": semantic_result.metric_id,
                        "row_count": semantic_result.row_count,
                    }
                ),
                confidence=0.61,
                input_tokens=160,
                output_tokens=42,
            )
        return InferenceOutput(
            raw_text=json.dumps(
                {
                    "summary": "Pro escalation validated EMEA regional KPI synthesis.",
                    "metric_id": semantic_result.metric_id,
                    "row_count": semantic_result.row_count,
                }
            ),
            confidence=0.97,
            input_tokens=210,
            output_tokens=78,
        )

    escalation_router = CascadeModelRouter(
        backend=backend,
        guardrail=guardrail,
        cache=TtlResponseCache(),
        audit_sink=audit_sink,
        inference_fn=_low_conf_flash_fn,
    )
    escalated_res = escalation_router.execute(
        "Show regional revenue KPIs for EMEA.",
        emea_ctx,
        metric_id="regional_revenue_kpis",
        filters={"region": "EMEA"},
    )
    print(
        f"  2) Flash->Pro cascade escalation: initial={escalated_res.initial_tier}, "
        f"final={escalated_res.final_tier} ({escalated_res.model_id}), "
        f"escalated={escalated_res.escalated}, reason={escalated_res.escalation_reason}, "
        f"hops_used={escalated_res.hops_used}, cost=${escalated_res.estimated_cost_usd:.6f}"
    )

    try:
        router.execute(
            "Analyze EMEA accounts across 5 sequential tool hops.",
            emea_ctx,
            metric_id="account_arr_summary",
            extra_metrics=[
                ("regional_revenue_kpis", {"region": "EMEA"}),
                ("account_arr_summary", {"account_id": "ACC-A-01"}),
                ("account_arr_summary", {"account_id": "ACC-A-02"}),
                ("regional_revenue_kpis", {"segment": "Enterprise"}),
            ],
        )
    except CircuitBreakerTrippedError as breaker:
        print(
            f"  3) Runaway loop halted cleanly: {type(breaker).__name__} "
            f"(reason={breaker.reason}, current={breaker.current_value}, limit={breaker.limit})"
        )

    # ------------------------------------------------------------------
    # Scenario 4: Splunk-Ready Audit & Cryptographic Hash Chain Verification
    # ------------------------------------------------------------------
    print("\n[Scenario 4] Splunk-Ready Audit Trail & Hash Chain Verification")
    records = audit_sink.read_records()
    chain_valid = audit_sink.verify_chain()
    print(f"  Audit records written: {len(records)} -> {audit_path}")
    print(f"  verify_chain() == {chain_valid}")
    print("  Sample JSON audit record:")
    print(json.dumps(records[-1], indent=2, default=str))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the v2-core enterprise semantic, FinOps, and audit demo."
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "postgres", "stub"),
        default="auto",
        help="Semantic backend mode (default: auto).",
    )
    args = parser.parse_args()
    raise SystemExit(run_demo(backend_mode=args.backend))


if __name__ == "__main__":
    main()
