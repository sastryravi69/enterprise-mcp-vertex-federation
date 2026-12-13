"""Confidence-aware Flash-to-Pro CascadeModelRouter with FinOps guardrails and caching."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from ..interfaces import (
    AuditSink,
    ModelRouter,
    RouteDecision,
    SemanticBackend,
)
from ..security_context import SecurityContext, SemanticResult
from .budget_guardrail import DeterministicBudgetGuardrail
from .response_cache import TtlResponseCache, build_scoped_cache_key

_SIMPLE_LEAD_RE = re.compile(
    r"^\s*(?:get|fetch|list|show|find|lookup|check|count|what\s+is|what\s+are|how\s+many|retrieve|display)\b",
    re.IGNORECASE,
)

_COMPLEX_SIGNALS = (
    "why ",
    "root cause",
    "trade-off",
    "tradeoff",
    "strategy",
    "strategic",
    "propose",
    "recommend",
    "forecast",
    "correlate",
    "correlation",
    "optimize",
    "margin",
    "synthesize",
    "compare ",
    "prioritize",
    "remediate",
    "remediation",
    "negotiation",
    "churn risk",
    "cross-region",
    "multi-hop",
    "executive brief",
)


@dataclass(frozen=True, slots=True)
class ModelTierPricing:
    """Published pricing and latency profile for a Gemini tier."""

    tier: str
    model_id: str
    input_cost_per_1m_usd: float
    output_cost_per_1m_usd: float
    simulated_latency_ms: float


DEFAULT_V2_MODEL_CATALOG: dict[str, ModelTierPricing] = {
    "flash": ModelTierPricing(
        tier="flash",
        model_id=os.getenv("V2_FLASH_MODEL", "gemini-2.5-flash"),
        input_cost_per_1m_usd=0.15,
        output_cost_per_1m_usd=0.60,
        simulated_latency_ms=380.0,
    ),
    "pro": ModelTierPricing(
        tier="pro",
        model_id=os.getenv("V2_PRO_MODEL", "gemini-2.5-pro"),
        input_cost_per_1m_usd=1.25,
        output_cost_per_1m_usd=10.00,
        simulated_latency_ms=1600.0,
    ),
}


@dataclass(frozen=True, slots=True)
class InferenceOutput:
    """Structured inference payload produced by live or deterministic simulated LLM calls."""

    raw_text: str
    confidence: float
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class CascadeResponse:
    """End-to-end governed execution result including FinOps telemetry."""

    answer: str
    structured_payload: dict[str, Any]
    metric_id: str
    sql_view_used: str
    rows: tuple[dict[str, Any], ...]
    row_count: int
    initial_tier: str
    final_tier: str
    model_id: str
    confidence: float
    escalated: bool
    escalation_reason: str | None
    cache_hit: bool
    hops_used: int
    backend_calls: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    execution_ms: float
    trace_id: str


InferenceCallable = Callable[
    [str, str, str, SemanticResult, SecurityContext],
    InferenceOutput,
]


def _estimate_tokens(text: str, extra_objects: Any = None) -> int:
    payload_str = text
    if extra_objects is not None:
        payload_str = f"{text}\n{json.dumps(extra_objects, default=str)}"
    words = max(1, len(payload_str.split()))
    return max(32, int(round(words * 1.35)) + 64)


def _calculate_cost_usd(
    spec: ModelTierPricing, input_tokens: int, output_tokens: int
) -> float:
    return round(
        (input_tokens / 1_000_000.0) * spec.input_cost_per_1m_usd
        + (output_tokens / 1_000_000.0) * spec.output_cost_per_1m_usd,
        8,
    )


def _validate_structured_response(raw_text: str) -> tuple[bool, dict[str, Any], str]:
    """Validate that model output conforms to the governed JSON answer schema."""
    try:
        parsed = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError) as exc:
        return False, {}, f"invalid_json ({exc})"

    if not isinstance(parsed, dict):
        return False, {}, "payload_not_object"

    summary = parsed.get("summary")
    metric_id = parsed.get("metric_id")
    row_count = parsed.get("row_count")
    if not isinstance(summary, str) or not summary.strip():
        return False, {}, "missing_or_empty_summary"
    if not isinstance(metric_id, str) or not metric_id.strip():
        return False, {}, "missing_metric_id"
    if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count < 0:
        return False, {}, "invalid_row_count"

    return True, parsed, ""


def _deterministic_simulate_inference(
    tier: str,
    model_id: str,
    prompt: str,
    semantic_result: SemanticResult,
    ctx: SecurityContext,
) -> InferenceOutput:
    """Deterministic simulation preserving token/cost accounting when Vertex credentials are absent."""
    input_tokens = _estimate_tokens(prompt, semantic_result.rows)
    row_summary = (
        f"Governed view {semantic_result.sql_view_used} returned {semantic_result.row_count} "
        f"row(s) for tenant {ctx.tenant_id} across regions {list(ctx.allowed_regions)}."
    )
    payload = {
        "summary": row_summary,
        "metric_id": semantic_result.metric_id,
        "row_count": semantic_result.row_count,
        "tier": tier,
        "model_id": model_id,
        "highlights": [dict(r) for r in semantic_result.rows[:3]],
    }
    raw_text = json.dumps(payload, default=str)
    output_tokens = max(28, int(round(len(raw_text.split()) * 1.35)) + 16)
    confidence = 0.91 if tier == "flash" else 0.96
    return InferenceOutput(
        raw_text=raw_text,
        confidence=confidence,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


class CascadeModelRouter(ModelRouter):
    """Pre-inference complexity router with post-response Flash->Pro cascade and FinOps controls."""

    def __init__(
        self,
        backend: SemanticBackend | None = None,
        guardrail: DeterministicBudgetGuardrail | None = None,
        cache: TtlResponseCache | None = None,
        audit_sink: AuditSink | None = None,
        confidence_threshold: float = 0.75,
        catalog: Mapping[str, ModelTierPricing] | None = None,
        inference_fn: InferenceCallable | None = None,
    ) -> None:
        if not 0.0 < confidence_threshold <= 1.0:
            raise ValueError("confidence_threshold must be in (0.0, 1.0].")
        self.backend = backend
        self.guardrail = guardrail or DeterministicBudgetGuardrail()
        self.cache = cache or TtlResponseCache()
        self.audit_sink = audit_sink
        self.confidence_threshold = confidence_threshold
        self.catalog = dict(catalog or DEFAULT_V2_MODEL_CATALOG)
        self._inference_fn = inference_fn or _deterministic_simulate_inference

    def route(
        self,
        prompt: str,
        ctx: SecurityContext,
        metadata: Mapping[str, Any] | None = None,
    ) -> RouteDecision:
        text = prompt.strip()
        lower = text.lower()
        words = re.findall(r"\b\w+\b", lower)

        matched_complex = [term.strip() for term in _COMPLEX_SIGNALS if term in lower]
        extra_metrics = (metadata or {}).get("extra_metrics") or ()
        is_multi_hop = bool(extra_metrics) or bool((metadata or {}).get("force_pro"))

        score = 0.25
        reasons: list[str] = []
        if matched_complex:
            score += min(0.60, 0.35 + 0.10 * (len(matched_complex) - 1))
            reasons.append(f"reasoning_markers={','.join(matched_complex[:3])}")
        if is_multi_hop:
            score += 0.35
            reasons.append("multi_hop_synthesis")
        if len(words) >= 26:
            score += 0.15
            reasons.append(f"extended_prompt_words={len(words)}")
        if _SIMPLE_LEAD_RE.search(text) and not matched_complex and not is_multi_hop:
            score -= 0.15
            reasons.append("single_metric_lookup")

        tier = "pro" if score >= 0.50 else "flash"
        spec = self.catalog[tier]
        est_tokens = _estimate_tokens(text)
        return RouteDecision(
            tier=tier,
            model_id=spec.model_id,
            reason="; ".join(reasons) if reasons else "default_flash_lookup",
            estimated_input_tokens=est_tokens,
            metadata={
                "tenant_id": ctx.tenant_id,
                "regions": list(ctx.allowed_regions),
                "complexity_score": round(max(0.0, min(1.0, score)), 3),
            },
        )

    def execute(
        self,
        prompt: str,
        ctx: SecurityContext,
        metric_id: str,
        filters: Mapping[str, Any] | None = None,
        limit: int | None = None,
        *,
        extra_metrics: Sequence[tuple[str, Mapping[str, Any] | None]] = (),
        ttl_seconds: int = 300,
    ) -> CascadeResponse:
        """Execute a governed semantic query through cache, guardrails, cascade inference, and audit."""
        if self.backend is None:
            raise RuntimeError("CascadeModelRouter requires a SemanticBackend to call execute().")

        started = time.perf_counter()
        route_decision = self.route(
            prompt, ctx, metadata={"extra_metrics": extra_metrics}
        )
        cache_extra = (
            {"extra_metrics": [[m, dict(f or {})] for m, f in extra_metrics]}
            if extra_metrics
            else None
        )
        cache_key = build_scoped_cache_key(
            ctx, metric_id, filters=filters, limit=limit, extra=cache_extra
        )

        # 1. Tenant- & region-safe cache lookup
        cached = self.cache.get(cache_key, ctx)
        if cached is not None:
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
            response = CascadeResponse(
                answer=cached["answer"],
                structured_payload=dict(cached["structured_payload"]),
                metric_id=cached["metric_id"],
                sql_view_used=cached["sql_view_used"],
                rows=tuple(dict(r) for r in cached["rows"]),
                row_count=cached["row_count"],
                initial_tier=route_decision.tier,
                final_tier=cached["final_tier"],
                model_id=cached["model_id"],
                confidence=cached["confidence"],
                escalated=cached["escalated"],
                escalation_reason=cached["escalation_reason"],
                cache_hit=True,
                hops_used=0,
                backend_calls=0,
                input_tokens=0,
                output_tokens=0,
                estimated_cost_usd=0.0,
                execution_ms=elapsed_ms,
                trace_id=ctx.trace_id,
            )
            self._emit_audit(ctx, response)
            return response

        # 2. Pre-flight guardrail checks (hop 1)
        initial_tier = route_decision.tier
        initial_spec = self.catalog[initial_tier]
        estimated_preflight_cost = _calculate_cost_usd(
            initial_spec, route_decision.estimated_input_tokens, 128
        )
        hops_used = 1
        self.guardrail.enforce_all(
            ctx,
            hops_used=hops_used,
            tokens_used=route_decision.estimated_input_tokens,
            estimated_cost_usd=estimated_preflight_cost,
        )

        # 3. Governed SemanticBackend execution (plus optional multi-hop extra metrics)
        semantic_result = self.backend.execute_metric(
            ctx, metric_id, filters=filters, limit=limit
        )
        backend_calls = 1
        for extra_metric_id, extra_filters in extra_metrics:
            hops_used += 1
            self.guardrail.check_hops(hops_used)
            self.backend.execute_metric(ctx, extra_metric_id, filters=extra_filters)
            backend_calls += 1

        # 4. Run initial tier inference & post-response validation
        total_input_tokens = 0
        total_output_tokens = 0
        total_cost_usd = 0.0
        escalated = False
        escalation_reason: str | None = None

        first_out = self._inference_fn(
            initial_tier, initial_spec.model_id, prompt, semantic_result, ctx
        )
        total_input_tokens += first_out.input_tokens
        total_output_tokens += first_out.output_tokens
        first_cost = _calculate_cost_usd(
            initial_spec, first_out.input_tokens, first_out.output_tokens
        )
        self.guardrail.enforce_all(
            ctx,
            hops_used=hops_used,
            tokens_used=total_input_tokens + total_output_tokens,
            estimated_cost_usd=first_cost,
        )
        self.guardrail.record_spend(ctx, first_cost, initial_spec.model_id)
        total_cost_usd += first_cost

        valid_schema, parsed_payload, schema_error = _validate_structured_response(
            first_out.raw_text
        )
        final_tier = initial_tier
        final_spec = initial_spec
        final_confidence = first_out.confidence

        needs_cascade = initial_tier == "flash" and (
            first_out.confidence < self.confidence_threshold or not valid_schema
        )

        if needs_cascade:
            escalated = True
            if not valid_schema and first_out.confidence < self.confidence_threshold:
                escalation_reason = (
                    f"flash_low_confidence ({first_out.confidence:.2f} < {self.confidence_threshold:.2f}) "
                    f"and schema_error: {schema_error}"
                )
            elif not valid_schema:
                escalation_reason = f"flash_schema_validation_failed: {schema_error}"
            else:
                escalation_reason = (
                    f"flash_confidence_below_threshold ({first_out.confidence:.2f} < {self.confidence_threshold:.2f})"
                )

            hops_used += 1
            pro_spec = self.catalog["pro"]
            self.guardrail.check_hops(hops_used)
            pro_out = self._inference_fn(
                "pro", pro_spec.model_id, prompt, semantic_result, ctx
            )
            total_input_tokens += pro_out.input_tokens
            total_output_tokens += pro_out.output_tokens
            pro_cost = _calculate_cost_usd(
                pro_spec, pro_out.input_tokens, pro_out.output_tokens
            )
            self.guardrail.enforce_all(
                ctx,
                hops_used=hops_used,
                tokens_used=total_input_tokens + total_output_tokens,
                estimated_cost_usd=pro_cost,
            )
            self.guardrail.record_spend(ctx, pro_cost, pro_spec.model_id)
            total_cost_usd += pro_cost

            pro_valid, pro_payload, pro_err = _validate_structured_response(
                pro_out.raw_text
            )
            if not pro_valid:
                raise ValueError(
                    f"Pro escalation response failed schema validation: {pro_err}"
                )
            parsed_payload = pro_payload
            final_tier = "pro"
            final_spec = pro_spec
            final_confidence = pro_out.confidence
        elif not valid_schema:
            raise ValueError(
                f"Pro response failed schema validation: {schema_error}"
            )

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        answer = str(parsed_payload["summary"])
        total_cost_rounded = round(total_cost_usd, 8)

        # Store only validated, tenant- & region-scoped results in cache.
        self.cache.set(
            cache_key,
            {
                "answer": answer,
                "structured_payload": parsed_payload,
                "metric_id": semantic_result.metric_id,
                "sql_view_used": semantic_result.sql_view_used,
                "rows": [dict(r) for r in semantic_result.rows],
                "row_count": semantic_result.row_count,
                "final_tier": final_tier,
                "model_id": final_spec.model_id,
                "confidence": final_confidence,
                "escalated": escalated,
                "escalation_reason": escalation_reason,
            },
            ctx,
            ttl_seconds=ttl_seconds,
        )

        response = CascadeResponse(
            answer=answer,
            structured_payload=parsed_payload,
            metric_id=semantic_result.metric_id,
            sql_view_used=semantic_result.sql_view_used,
            rows=semantic_result.rows,
            row_count=semantic_result.row_count,
            initial_tier=initial_tier,
            final_tier=final_tier,
            model_id=final_spec.model_id,
            confidence=final_confidence,
            escalated=escalated,
            escalation_reason=escalation_reason,
            cache_hit=False,
            hops_used=hops_used,
            backend_calls=backend_calls,
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            estimated_cost_usd=total_cost_rounded,
            execution_ms=elapsed_ms,
            trace_id=ctx.trace_id,
        )
        self._emit_audit(ctx, response)
        return response

    def _emit_audit(self, ctx: SecurityContext, response: CascadeResponse) -> None:
        if self.audit_sink is None:
            return
        self.audit_sink.emit(
            {
                "metric_id": response.metric_id,
                "sql_view_used": response.sql_view_used,
                "model_tier": response.final_tier,
                "escalated": response.escalated,
                "escalation_reason": response.escalation_reason,
                "cache_hit": response.cache_hit,
                "hops_used": response.hops_used,
                "execution_ms": response.execution_ms,
                "estimated_cost_usd": response.estimated_cost_usd,
            },
            ctx,
        )
