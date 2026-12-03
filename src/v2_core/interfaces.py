"""Pluggable core interfaces and domain contracts for v2_core.

All abstractions here use Python standard library types only so vendor-specific
adapters (PostgreSQL, Redis, Vertex AI, OIDC/OPA, Cloud DLP, Secret Manager,
OpenTelemetry, etc.) can be swapped on independent branches without lock-in.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Mapping

from .security_context import SecurityContext, SemanticResult


class SemanticBackendError(RuntimeError):
    """Base error raised by semantic layer implementations."""


class MetricNotFoundError(LookupError, SemanticBackendError):
    """Raised when a requested metric_id is not registered in the allow-list."""


class InvalidMetricFilterError(ValueError, SemanticBackendError):
    """Raised when a filter key, filter value, or limit violates the metric contract."""


class MetricAuthorizationError(PermissionError, SemanticBackendError):
    """Raised when the caller's SecurityContext lacks the metric's required role."""


class MetricExecutionTimeoutError(TimeoutError, SemanticBackendError):
    """Raised when query execution exceeds the metric contract statement_timeout."""


@dataclass(frozen=True, slots=True)
class MetricSpec:
    """Declarative semantic metric contract loaded from governance metadata."""

    metric_id: str
    version: str
    view_name: str
    allowed_filters: tuple[str, ...]
    max_rows: int
    timeout_ms: int
    required_role: str
    description: str = ""
    grain: str = ""
    source_tables: tuple[str, ...] = ()
    select_columns: tuple[str, ...] = ()
    default_order_by: str = ""


@dataclass(frozen=True, slots=True)
class RouteDecision:
    """Vendor-neutral model routing decision."""

    tier: str
    model_id: str
    reason: str
    estimated_input_tokens: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)


class SemanticBackend(ABC):
    """Governed semantic layer interface blocking ad-hoc Text-to-SQL."""

    @abstractmethod
    def list_metrics(self, ctx: SecurityContext) -> list[MetricSpec]:
        """Return metrics the caller is authorized to discover and execute."""

    @abstractmethod
    def execute_metric(
        self,
        ctx: SecurityContext,
        metric_id: str,
        filters: Mapping[str, Any] | None = None,
        limit: int | None = None,
    ) -> SemanticResult:
        """Execute an allow-listed metric with RLS context and strict parameter validation."""

    @abstractmethod
    def explain_lineage(
        self, ctx: SecurityContext, metric_id: str
    ) -> dict[str, Any]:
        """Return view, grain, source tables, and governance metadata for a metric."""


class ModelRouter(ABC):
    """Pre-inference complexity and policy router."""

    @abstractmethod
    def route(
        self,
        prompt: str,
        ctx: SecurityContext,
        metadata: Mapping[str, Any] | None = None,
    ) -> RouteDecision:
        """Select a model tier and target model identifier for a request."""


class BudgetGuardrail(ABC):
    """Tenant and workload FinOps spend enforcement contract."""

    @abstractmethod
    def check_budget(
        self, ctx: SecurityContext, estimated_cost_usd: float
    ) -> bool:
        """Return True if the request is within tenant/role budget limits."""

    @abstractmethod
    def record_spend(
        self, ctx: SecurityContext, actual_cost_usd: float, model_id: str
    ) -> None:
        """Record realized inference cost against the tenant budget ledger."""


class ResponseCache(ABC):
    """Tenant-scoped semantic or LLM response cache contract."""

    @abstractmethod
    def get(
        self, cache_key: str, ctx: SecurityContext
    ) -> dict[str, Any] | None:
        """Retrieve a cached payload strictly scoped to the caller's tenant/context."""

    @abstractmethod
    def set(
        self,
        cache_key: str,
        value: Mapping[str, Any],
        ctx: SecurityContext,
        ttl_seconds: int = 300,
    ) -> None:
        """Store a cached payload under a tenant-isolated key with TTL."""

    @abstractmethod
    def invalidate(self, cache_key: str, ctx: SecurityContext) -> None:
        """Evict a cached entry within the caller's tenant scope."""


class AuthProvider(ABC):
    """Authentication adapter translating credentials into a SecurityContext."""

    @abstractmethod
    def authenticate(
        self, credentials: str, metadata: Mapping[str, Any] | None = None
    ) -> SecurityContext:
        """Verify caller credentials (OIDC, mTLS, API token) and emit SecurityContext."""


class AuthzEngine(ABC):
    """Fine-grained RBAC/ABAC authorization policy engine."""

    @abstractmethod
    def authorize(
        self,
        ctx: SecurityContext,
        resource: str,
        action: str,
        attributes: Mapping[str, Any] | None = None,
    ) -> bool:
        """Evaluate whether ctx is permitted to perform action on resource."""


class DlpProvider(ABC):
    """In-transit PII and secret detection/redaction contract."""

    @abstractmethod
    def redact_payload(
        self, payload: Mapping[str, Any], ctx: SecurityContext
    ) -> tuple[dict[str, Any], tuple[str, ...]]:
        """Scrub sensitive fields from a structured payload and return redacted column names."""

    @abstractmethod
    def redact_text(self, text: str, ctx: SecurityContext) -> tuple[str, int]:
        """Scrub unstructured text and return (sanitized_text, redaction_count)."""


class SecretProvider(ABC):
    """Pluggable secret resolution contract (Vault, KMS, Secret Manager)."""

    @abstractmethod
    def get_secret(self, secret_name: str) -> str:
        """Retrieve a secret value by logical name."""


class AuditSink(ABC):
    """Tamper-evident audit log sink contract."""

    @abstractmethod
    def emit(self, event: Mapping[str, Any], ctx: SecurityContext) -> None:
        """Persist an immutable governance audit event."""


class TelemetryExporter(ABC):
    """Vendor-neutral metrics and tracing exporter contract."""

    @abstractmethod
    def record_metric(
        self,
        name: str,
        value: float,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        """Emit a numeric telemetry measurement."""

    @abstractmethod
    def record_span(
        self,
        name: str,
        duration_ms: float,
        ctx: SecurityContext,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        """Emit a traced execution span."""
