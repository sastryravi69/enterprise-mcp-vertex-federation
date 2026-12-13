"""Tests for Layer 2 FinOps cascade routing, guardrails, tenant-safe caching, and Layer 3 hash-chained audit."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from v2_core.router import (
    CascadeModelRouter,
    CircuitBreakerTrippedError,
    DeterministicBudgetGuardrail,
    InferenceOutput,
    TtlResponseCache,
)
from v2_core.security_context import SecurityContext, SemanticResult
from v2_core.semantic import StubSemanticBackend
from v2_core.telemetry import HashChainedJsonAuditSink


def _ctx(
    *,
    subject: str = "analyst@tenant-a.example",
    tenant_id: str = "TENANT_A",
    roles: tuple[str, ...] = ("semantic_reader",),
    allowed_regions: tuple[str, ...] = ("EMEA",),
) -> SecurityContext:
    return SecurityContext(
        subject=subject,
        tenant_id=tenant_id,
        roles=roles,
        allowed_regions=allowed_regions,
    )


def test_flash_lookup_and_repeat_cache_hit_zero_cost_zero_backend_calls(
    tmp_path: Path,
) -> None:
    backend = StubSemanticBackend()
    cache = TtlResponseCache()
    audit = HashChainedJsonAuditSink(tmp_path / "audit.jsonl")
    guardrail = DeterministicBudgetGuardrail(max_hops=4, daily_tenant_budget_usd=10.0)
    router = CascadeModelRouter(
        backend=backend,
        guardrail=guardrail,
        cache=cache,
        audit_sink=audit,
    )

    ctx = _ctx(tenant_id="TENANT_A", allowed_regions=("EMEA",))
    prompt = "Get account ARR summary for ACC-A-01."

    first = router.execute(
        prompt, ctx, metric_id="account_arr_summary", filters={"account_id": "ACC-A-01"}
    )
    assert first.initial_tier == "flash"
    assert first.final_tier == "flash"
    assert first.model_id == "gemini-2.5-flash"
    assert first.cache_hit is False
    assert first.escalated is False
    assert first.hops_used == 1
    assert first.backend_calls == 1
    assert first.estimated_cost_usd > 0.0
    assert first.rows[0]["active_arr_usd"] == Decimal("200000.00")
    assert backend.call_count == 1

    second = router.execute(
        prompt, ctx, metric_id="account_arr_summary", filters={"account_id": "ACC-A-01"}
    )
    assert second.cache_hit is True
    assert second.estimated_cost_usd == 0.0
    assert second.input_tokens == 0
    assert second.output_tokens == 0
    assert second.hops_used == 0
    assert second.backend_calls == 0
    assert backend.call_count == 1
    assert second.rows[0]["active_arr_usd"] == Decimal("200000.00")


def test_cross_tenant_and_cross_region_cache_isolation(tmp_path: Path) -> None:
    backend = StubSemanticBackend()
    cache = TtlResponseCache()
    audit = HashChainedJsonAuditSink(tmp_path / "audit.jsonl")
    router = CascadeModelRouter(backend=backend, cache=cache, audit_sink=audit)

    emea_ctx = _ctx(tenant_id="TENANT_A", allowed_regions=("EMEA",))
    apac_ctx = _ctx(tenant_id="TENANT_A", allowed_regions=("APAC",))
    tenant_b_ctx = _ctx(
        subject="analyst@tenant-b.example",
        tenant_id="TENANT_B",
        allowed_regions=("EMEA",),
    )

    res_emea = router.execute(
        "Show account ARR summary.", emea_ctx, metric_id="account_arr_summary"
    )
    assert res_emea.cache_hit is False
    assert {r["account_id"] for r in res_emea.rows} == {"ACC-A-01", "ACC-A-02"}

    # Same metric & empty filters under APAC must NOT hit EMEA cache entry
    res_apac = router.execute(
        "Show account ARR summary.", apac_ctx, metric_id="account_arr_summary"
    )
    assert res_apac.cache_hit is False
    assert {r["account_id"] for r in res_apac.rows} == {"ACC-A-03", "ACC-A-04"}
    assert backend.call_count == 2

    # Same metric & EMEA region under TENANT_B must NOT hit TENANT_A cache entry
    res_b = router.execute(
        "Show account ARR summary.", tenant_b_ctx, metric_id="account_arr_summary"
    )
    assert res_b.cache_hit is False
    assert {r["account_id"] for r in res_b.rows} == {"ACC-B-01"}
    assert backend.call_count == 3

    # Also verify raw ResponseCache.get() directly isolates identical string keys
    cache.set("shared_raw_key", {"secret": "emea_only"}, emea_ctx)
    assert cache.get("shared_raw_key", apac_ctx) is None
    assert cache.get("shared_raw_key", tenant_b_ctx) is None
    assert cache.get("shared_raw_key", emea_ctx) == {"secret": "emea_only"}


def test_low_confidence_and_malformed_flash_escalate_to_pro(tmp_path: Path) -> None:
    backend = StubSemanticBackend()

    def _low_confidence_flash(
        tier: str,
        model_id: str,
        prompt: str,
        semantic_result: SemanticResult,
        ctx: SecurityContext,
    ) -> InferenceOutput:
        if tier == "flash":
            payload = json.dumps(
                {
                    "summary": "Uncertain initial summary",
                    "metric_id": semantic_result.metric_id,
                    "row_count": semantic_result.row_count,
                }
            )
            return InferenceOutput(
                raw_text=payload, confidence=0.52, input_tokens=180, output_tokens=40
            )
        payload = json.dumps(
            {
                "summary": "Verified Pro escalation summary",
                "metric_id": semantic_result.metric_id,
                "row_count": semantic_result.row_count,
            }
        )
        return InferenceOutput(
            raw_text=payload, confidence=0.97, input_tokens=220, output_tokens=80
        )

    audit_low = HashChainedJsonAuditSink(tmp_path / "audit_low_conf.jsonl")
    router_low = CascadeModelRouter(
        backend=backend,
        cache=TtlResponseCache(),
        audit_sink=audit_low,
        inference_fn=_low_confidence_flash,
    )
    ctx = _ctx()
    res_low = router_low.execute(
        "Get account ARR summary for ACC-A-01.",
        ctx,
        metric_id="account_arr_summary",
        filters={"account_id": "ACC-A-01"},
    )
    assert res_low.initial_tier == "flash"
    assert res_low.final_tier == "pro"
    assert res_low.model_id == "gemini-2.5-pro"
    assert res_low.escalated is True
    assert res_low.escalation_reason is not None
    assert "0.52 < 0.75" in res_low.escalation_reason
    assert res_low.hops_used == 2
    assert audit_low.read_records()[-1]["escalated"] is True

    def _malformed_flash(
        tier: str,
        model_id: str,
        prompt: str,
        semantic_result: SemanticResult,
        ctx: SecurityContext,
    ) -> InferenceOutput:
        if tier == "flash":
            return InferenceOutput(
                raw_text="{malformed-json-not-schema",
                confidence=0.95,
                input_tokens=140,
                output_tokens=20,
            )
        payload = json.dumps(
            {
                "summary": "Recovered structured Pro synthesis",
                "metric_id": semantic_result.metric_id,
                "row_count": semantic_result.row_count,
            }
        )
        return InferenceOutput(
            raw_text=payload, confidence=0.96, input_tokens=200, output_tokens=70
        )

    audit_bad = HashChainedJsonAuditSink(tmp_path / "audit_bad_schema.jsonl")
    router_bad = CascadeModelRouter(
        backend=backend,
        cache=TtlResponseCache(),
        audit_sink=audit_bad,
        inference_fn=_malformed_flash,
    )
    res_bad = router_bad.execute(
        "Show regional revenue KPIs.", ctx, metric_id="regional_revenue_kpis"
    )
    assert res_bad.initial_tier == "flash"
    assert res_bad.final_tier == "pro"
    assert res_bad.escalated is True
    assert "flash_schema_validation_failed" in (res_bad.escalation_reason or "")
    assert audit_bad.read_records()[-1]["escalated"] is True


def test_circuit_breakers_trip_on_hop_limit_token_limit_and_daily_budget(
    tmp_path: Path,
) -> None:
    backend = StubSemanticBackend()
    ctx = _ctx()

    # 1. Runaway agent loop (>4 hops)
    hop_guardrail = DeterministicBudgetGuardrail(max_hops=4, daily_tenant_budget_usd=50.0)
    hop_router = CascadeModelRouter(
        backend=backend,
        guardrail=hop_guardrail,
        cache=TtlResponseCache(),
        audit_sink=HashChainedJsonAuditSink(tmp_path / "audit_hops.jsonl"),
    )
    with pytest.raises(CircuitBreakerTrippedError) as hop_exc:
        hop_router.execute(
            "Analyze EMEA ARR and correlate across 5 sub-queries.",
            ctx,
            metric_id="account_arr_summary",
            extra_metrics=[
                ("regional_revenue_kpis", {"region": "EMEA"}),
                ("account_arr_summary", {"account_id": "ACC-A-01"}),
                ("account_arr_summary", {"account_id": "ACC-A-02"}),
                ("regional_revenue_kpis", {"segment": "Enterprise"}),
            ],
        )
    assert hop_exc.value.reason == "max_hops_exceeded"
    assert hop_exc.value.current_value == 5
    assert hop_exc.value.limit == 4

    # 2. Per-request token ceiling (>8000 tokens)
    token_guardrail = DeterministicBudgetGuardrail(
        max_hops=4, max_tokens_per_request=8000, daily_tenant_budget_usd=50.0
    )
    with pytest.raises(CircuitBreakerTrippedError) as tok_exc:
        token_guardrail.check_tokens(8500)
    assert tok_exc.value.reason == "max_tokens_per_request_exceeded"
    assert tok_exc.value.limit == 8000

    # 3. Daily tenant budget ceiling breach
    tiny_budget_guardrail = DeterministicBudgetGuardrail(
        max_hops=4, daily_tenant_budget_usd=0.0005
    )
    budget_router = CascadeModelRouter(
        backend=backend,
        guardrail=tiny_budget_guardrail,
        cache=TtlResponseCache(),
        audit_sink=HashChainedJsonAuditSink(tmp_path / "audit_budget.jsonl"),
    )
    with pytest.raises(CircuitBreakerTrippedError) as bud_exc:
        budget_router.execute(
            "Analyze why EMEA high-risk accounts are demanding discounts and propose a strategy.",
            ctx,
            metric_id="account_arr_summary",
        )
    assert bud_exc.value.reason == "daily_tenant_budget_exceeded"


def test_hash_chained_audit_sink_detects_tampering_and_deletion(
    tmp_path: Path,
) -> None:
    log_path = tmp_path / "splunk_audit.jsonl"
    sink = HashChainedJsonAuditSink(log_path)
    ctx_a = _ctx(tenant_id="TENANT_A", allowed_regions=("EMEA",))
    ctx_b = _ctx(
        subject="ops@tenant-b.example",
        tenant_id="TENANT_B",
        allowed_regions=("APAC",),
    )

    sink.emit(
        {
            "metric_id": "account_arr_summary",
            "sql_view_used": "v_account_arr_summary",
            "model_tier": "flash",
            "escalated": False,
            "escalation_reason": None,
            "cache_hit": False,
            "hops_used": 1,
            "execution_ms": 4.2,
            "estimated_cost_usd": 0.00012,
        },
        ctx_a,
    )
    sink.emit(
        {
            "metric_id": "regional_revenue_kpis",
            "sql_view_used": "v_regional_revenue_kpis",
            "model_tier": "pro",
            "escalated": True,
            "escalation_reason": "flash_confidence_below_threshold (0.61 < 0.75)",
            "cache_hit": False,
            "hops_used": 2,
            "execution_ms": 11.8,
            "estimated_cost_usd": 0.0019,
        },
        ctx_b,
    )

    assert sink.verify_chain() is True
    records = sink.read_records()
    assert len(records) == 2
    assert {
        "timestamp",
        "trace_id",
        "tenant_id",
        "subject",
        "allowed_regions",
        "metric_id",
        "sql_view_used",
        "model_tier",
        "escalated",
        "escalation_reason",
        "cache_hit",
        "hops_used",
        "execution_ms",
        "estimated_cost_usd",
        "prev_hash",
        "sha256_digest",
    }.issubset(records[0].keys())
    assert records[1]["prev_hash"] == records[0]["sha256_digest"]

    # Mutate a single field in record 0 -> verify_chain() must immediately fail
    tampered = list(records)
    tampered[0] = {**tampered[0], "estimated_cost_usd": 0.0}
    log_path.write_text(
        "\n".join(json.dumps(r) for r in tampered) + "\n", encoding="utf-8"
    )
    assert sink.verify_chain() is False

    # Delete record 0 leaving only record 1 -> prev_hash != GENESIS_HASH -> fails
    log_path.write_text(json.dumps(records[1]) + "\n", encoding="utf-8")
    assert sink.verify_chain() is False
