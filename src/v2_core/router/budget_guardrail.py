"""Deterministic FinOps budget, hop, and token circuit breakers for v2_core."""

from __future__ import annotations

import threading
from datetime import date, datetime, timezone
from typing import Callable, Mapping

from ..interfaces import BudgetGuardrail
from ..security_context import SecurityContext


class CircuitBreakerTrippedError(RuntimeError):
    """Raised when a FinOps hop, token, or daily tenant spend ceiling is breached."""

    def __init__(self, reason: str, current_value: float | int, limit: float | int) -> None:
        self.reason = reason
        self.current_value = current_value
        self.limit = limit
        super().__init__(
            f"FinOps circuit breaker tripped ({reason}): current={current_value}, limit={limit}"
        )


class DeterministicBudgetGuardrail(BudgetGuardrail):
    """Triple-meter guardrail enforcing hops, per-request tokens, and daily tenant spend."""

    def __init__(
        self,
        max_hops: int = 4,
        max_tokens_per_request: int = 8000,
        daily_tenant_budget_usd: float = 25.0,
        tenant_budgets: Mapping[str, float] | None = None,
        clock: Callable[[], date] | None = None,
    ) -> None:
        if max_hops <= 0:
            raise ValueError("max_hops must be >= 1.")
        if max_tokens_per_request <= 0:
            raise ValueError("max_tokens_per_request must be >= 1.")
        if daily_tenant_budget_usd < 0:
            raise ValueError("daily_tenant_budget_usd must be >= 0.")

        self.max_hops = max_hops
        self.max_tokens_per_request = max_tokens_per_request
        self.daily_tenant_budget_usd = float(daily_tenant_budget_usd)
        self._tenant_budgets = {k: float(v) for k, v in (tenant_budgets or {}).items()}
        self._clock = clock or (lambda: datetime.now(timezone.utc).date())
        self._lock = threading.Lock()
        self._daily_spend: dict[tuple[str, date], float] = {}

    def get_tenant_daily_limit(self, tenant_id: str) -> float:
        """Return the configured daily USD budget ceiling for a tenant."""
        return self._tenant_budgets.get(tenant_id, self.daily_tenant_budget_usd)

    def get_tenant_daily_spend(self, tenant_id: str) -> float:
        """Return cumulative USD spend recorded today for the given tenant."""
        today = self._clock()
        with self._lock:
            return round(self._daily_spend.get((tenant_id, today), 0.0), 8)

    def check_hops(self, hops_used: int) -> None:
        """Trip the circuit breaker if tool/model hops exceed max_hops."""
        if hops_used < 0:
            raise ValueError("hops_used must be >= 0.")
        if hops_used > self.max_hops:
            raise CircuitBreakerTrippedError(
                reason="max_hops_exceeded",
                current_value=hops_used,
                limit=self.max_hops,
            )

    def check_tokens(self, tokens_used: int) -> None:
        """Trip the circuit breaker if total request tokens exceed max_tokens_per_request."""
        if tokens_used < 0:
            raise ValueError("tokens_used must be >= 0.")
        if tokens_used > self.max_tokens_per_request:
            raise CircuitBreakerTrippedError(
                reason="max_tokens_per_request_exceeded",
                current_value=tokens_used,
                limit=self.max_tokens_per_request,
            )

    def check_budget(self, ctx: SecurityContext, estimated_cost_usd: float) -> bool:
        """Return True if adding estimated_cost_usd stays within the tenant's daily ceiling."""
        if estimated_cost_usd < 0:
            raise ValueError("estimated_cost_usd must be >= 0.")
        limit = self.get_tenant_daily_limit(ctx.tenant_id)
        today = self._clock()
        with self._lock:
            current = self._daily_spend.get((ctx.tenant_id, today), 0.0)
        return (current + estimated_cost_usd) <= (limit + 1e-12)

    def enforce_budget(self, ctx: SecurityContext, estimated_cost_usd: float) -> None:
        """Trip CircuitBreakerTrippedError if projected spend breaches daily tenant budget."""
        if estimated_cost_usd < 0:
            raise ValueError("estimated_cost_usd must be >= 0.")
        limit = self.get_tenant_daily_limit(ctx.tenant_id)
        today = self._clock()
        with self._lock:
            current = self._daily_spend.get((ctx.tenant_id, today), 0.0)
        projected = round(current + estimated_cost_usd, 8)
        if projected > (limit + 1e-12):
            raise CircuitBreakerTrippedError(
                reason="daily_tenant_budget_exceeded",
                current_value=projected,
                limit=limit,
            )

    def enforce_all(
        self,
        ctx: SecurityContext,
        *,
        hops_used: int,
        tokens_used: int,
        estimated_cost_usd: float,
    ) -> None:
        """Enforce all three FinOps meters in one call."""
        self.check_hops(hops_used)
        self.check_tokens(tokens_used)
        self.enforce_budget(ctx, estimated_cost_usd)

    def record_spend(
        self, ctx: SecurityContext, actual_cost_usd: float, model_id: str
    ) -> None:
        """Record realized USD spend against the tenant's daily ledger."""
        if actual_cost_usd < 0:
            raise ValueError("actual_cost_usd must be >= 0.")
        if not model_id or not model_id.strip():
            raise ValueError("model_id must be a non-empty string.")
        today = self._clock()
        with self._lock:
            key = (ctx.tenant_id, today)
            self._daily_spend[key] = self._daily_spend.get(key, 0.0) + float(actual_cost_usd)
