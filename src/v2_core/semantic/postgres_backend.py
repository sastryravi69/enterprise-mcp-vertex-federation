"""PostgreSQL-backed governed SemanticBackend with RLS and parameter validation."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

import psycopg
import yaml
from psycopg import sql
from psycopg.rows import dict_row

from ..interfaces import (
    InvalidMetricFilterError,
    MetricAuthorizationError,
    MetricExecutionTimeoutError,
    MetricNotFoundError,
    MetricSpec,
    SemanticBackend,
    SemanticBackendError,
)
from ..security_context import SecurityContext, SemanticResult

DEFAULT_METRICS_PATH = Path(__file__).with_name("metrics.yaml")
_IDENTIFIER_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_MAX_ALLOWED_TIMEOUT_MS = 3000
_MAX_ALLOWED_ROWS = 1000
_SCALAR_TYPES = (str, int, float, bool)


def default_postgres_dsn() -> str:
    """Build the default least-privilege mcp_readonly PostgreSQL DSN."""
    explicit_dsn = os.getenv("V2_PG_DSN", "").strip()
    if explicit_dsn:
        return explicit_dsn
    host = os.getenv("V2_PG_HOST", "127.0.0.1")
    port = os.getenv("V2_PG_PORT", "5432")
    dbname = os.getenv("V2_PG_DATABASE", "enterprise_mcp")
    user = os.getenv("V2_PG_USER", "mcp_readonly")
    password = os.getenv("V2_PG_PASSWORD", "mcp_readonly_dev")
    return f"postgresql://{user}:{password}@{host}:{port}/{dbname}"


def _validate_identifier(name: str, context: str) -> str:
    if not isinstance(name, str) or not _IDENTIFIER_RE.fullmatch(name):
        raise ValueError(f"Unsafe SQL identifier in {context}: {name!r}")
    return name


def _parse_order_by(
    order_clause: str, allowed_columns: frozenset[str]
) -> list[tuple[str, str]]:
    if not order_clause.strip():
        return []
    parsed: list[tuple[str, str]] = []
    for raw_part in order_clause.split(","):
        tokens = raw_part.strip().split()
        if not tokens or len(tokens) > 2:
            raise ValueError(f"Invalid default_order_by segment: {raw_part!r}")
        col = _validate_identifier(tokens[0], "default_order_by")
        if allowed_columns and col not in allowed_columns:
            raise ValueError(
                f"default_order_by column {col!r} must be listed in select_columns."
            )
        direction = tokens[1].upper() if len(tokens) == 2 else "ASC"
        if direction not in {"ASC", "DESC"}:
            raise ValueError(f"Invalid sort direction in default_order_by: {direction!r}")
        parsed.append((col, direction))
    return parsed


def load_metric_registry(metrics_path: Path = DEFAULT_METRICS_PATH) -> dict[str, MetricSpec]:
    """Load and validate allow-listed metric contracts from YAML."""
    raw = yaml.safe_load(metrics_path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping) or not isinstance(raw.get("metrics"), list):
        raise ValueError(f"Invalid metrics registry format in {metrics_path}")

    registry: dict[str, MetricSpec] = {}
    for entry in raw["metrics"]:
        if not isinstance(entry, Mapping):
            raise ValueError("Each metric contract entry must be a mapping.")

        metric_id = str(entry["metric_id"]).strip()
        if not metric_id or metric_id in registry:
            raise ValueError(f"Duplicate or empty metric_id: {metric_id!r}")

        view_name = _validate_identifier(str(entry["view_name"]), f"{metric_id}.view_name")
        select_cols = tuple(
            _validate_identifier(str(c), f"{metric_id}.select_columns")
            for c in entry.get("select_columns", [])
        )
        if not select_cols:
            raise ValueError(f"Metric {metric_id!r} must declare non-empty select_columns.")

        allowed_filters = tuple(
            _validate_identifier(str(f), f"{metric_id}.allowed_filters")
            for f in entry.get("allowed_filters", [])
        )
        max_rows = int(entry["max_rows"])
        if max_rows <= 0 or max_rows > _MAX_ALLOWED_ROWS:
            raise ValueError(
                f"Metric {metric_id!r} max_rows={max_rows} must be in 1..{_MAX_ALLOWED_ROWS}."
            )

        timeout_ms = int(entry["timeout_ms"])
        if timeout_ms <= 0 or timeout_ms > _MAX_ALLOWED_TIMEOUT_MS:
            raise ValueError(
                f"Metric {metric_id!r} timeout_ms={timeout_ms} must be in 1..{_MAX_ALLOWED_TIMEOUT_MS}."
            )

        required_role = str(entry["required_role"]).strip()
        if not required_role:
            raise ValueError(f"Metric {metric_id!r} must declare required_role.")

        default_order_by = str(entry.get("default_order_by", "")).strip()
        _parse_order_by(default_order_by, frozenset(select_cols))

        registry[metric_id] = MetricSpec(
            metric_id=metric_id,
            version=str(entry["version"]).strip(),
            view_name=view_name,
            allowed_filters=allowed_filters,
            max_rows=max_rows,
            timeout_ms=timeout_ms,
            required_role=required_role,
            description=str(entry.get("description", "")).strip(),
            grain=str(entry.get("grain", "")).strip(),
            source_tables=tuple(str(t).strip() for t in entry.get("source_tables", [])),
            select_columns=select_cols,
            default_order_by=default_order_by,
        )

    return registry


class PostgresSemanticBackend(SemanticBackend):
    """PostgreSQL implementation of SemanticBackend using governed views and RLS."""

    def __init__(
        self,
        dsn: str | None = None,
        metrics_path: Path = DEFAULT_METRICS_PATH,
        connect_timeout_s: int = 5,
    ) -> None:
        self._dsn = dsn or default_postgres_dsn()
        self._metrics_path = metrics_path
        self._connect_timeout_s = connect_timeout_s
        self._registry = load_metric_registry(metrics_path)

    def _resolve_authorized_metric(
        self, ctx: SecurityContext, metric_id: str
    ) -> MetricSpec:
        spec = self._registry.get(metric_id)
        if spec is None:
            raise MetricNotFoundError(
                f"Unknown metric_id {metric_id!r}; ad-hoc SQL or unregistered metrics are forbidden."
            )
        if not ctx.has_role(spec.required_role):
            raise MetricAuthorizationError(
                f"Subject {ctx.subject!r} lacks required role {spec.required_role!r} "
                f"for metric {metric_id!r}."
            )
        return spec

    def _validate_filters(
        self, spec: MetricSpec, filters: Mapping[str, Any] | None
    ) -> list[tuple[str, Any, bool]]:
        if not filters:
            return []

        allowed = frozenset(spec.allowed_filters)
        validated: list[tuple[str, Any, bool]] = []
        for raw_key, value in filters.items():
            key = str(raw_key)
            if key not in allowed:
                raise InvalidMetricFilterError(
                    f"Filter {key!r} is not allowed for metric {spec.metric_id!r}. "
                    f"Allowed filters: {list(spec.allowed_filters)}"
                )
            if value is None:
                raise InvalidMetricFilterError(
                    f"Filter {key!r} cannot be None."
                )
            if isinstance(value, (list, tuple)):
                if not value:
                    raise InvalidMetricFilterError(
                        f"Filter sequence for {key!r} cannot be empty."
                    )
                for item in value:
                    if not isinstance(item, _SCALAR_TYPES):
                        raise InvalidMetricFilterError(
                            f"Filter sequence elements for {key!r} must be scalar strings or numbers."
                        )
                validated.append((key, list(value), True))
            elif isinstance(value, _SCALAR_TYPES):
                validated.append((key, value, False))
            else:
                raise InvalidMetricFilterError(
                    f"Unsupported filter value type for {key!r}: {type(value).__name__}."
                )
        return validated

    def _resolve_limit(self, spec: MetricSpec, limit: int | None) -> int:
        if limit is None:
            return spec.max_rows
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise InvalidMetricFilterError("limit must be an integer.")
        if limit <= 0 or limit > spec.max_rows:
            raise InvalidMetricFilterError(
                f"Requested limit={limit} violates metric cap 1..{spec.max_rows} for {spec.metric_id!r}."
            )
        return limit

    @staticmethod
    def _build_query(
        spec: MetricSpec,
        validated_filters: Sequence[tuple[str, Any, bool]],
    ) -> tuple[sql.Composed, list[Any]]:
        columns_sql = sql.SQL(", ").join(
            sql.Identifier(col) for col in spec.select_columns
        )
        parts: list[sql.Composable] = [
            sql.SQL("SELECT "),
            columns_sql,
            sql.SQL(" FROM "),
            sql.Identifier(spec.view_name),
        ]
        params: list[Any] = []

        if validated_filters:
            predicates: list[sql.Composable] = []
            for col, value, is_seq in validated_filters:
                if is_seq:
                    predicates.append(
                        sql.SQL("{} = ANY(%s)").format(sql.Identifier(col))
                    )
                else:
                    predicates.append(
                        sql.SQL("{} = %s").format(sql.Identifier(col))
                    )
                params.append(value)
            parts.extend([sql.SQL(" WHERE "), sql.SQL(" AND ").join(predicates)])

        order_items = _parse_order_by(
            spec.default_order_by, frozenset(spec.select_columns)
        )
        if order_items:
            order_sql = sql.SQL(", ").join(
                sql.SQL("{} {}").format(sql.Identifier(col), sql.SQL(direction))
                for col, direction in order_items
            )
            parts.extend([sql.SQL(" ORDER BY "), order_sql])

        parts.append(sql.SQL(" LIMIT %s"))
        return sql.Composed(parts), params

    def list_metrics(self, ctx: SecurityContext) -> list[MetricSpec]:
        return [
            spec
            for spec in self._registry.values()
            if ctx.has_role(spec.required_role)
        ]

    def execute_metric(
        self,
        ctx: SecurityContext,
        metric_id: str,
        filters: Mapping[str, Any] | None = None,
        limit: int | None = None,
    ) -> SemanticResult:
        spec = self._resolve_authorized_metric(ctx, metric_id)
        validated_filters = self._validate_filters(spec, filters)
        effective_limit = self._resolve_limit(spec, limit)
        query, filter_params = self._build_query(spec, validated_filters)
        query_params = [*filter_params, effective_limit]

        regions_csv = ",".join(ctx.allowed_regions)
        timeout_literal = f"{spec.timeout_ms}ms"

        started = time.perf_counter()
        try:
            with psycopg.connect(
                self._dsn,
                connect_timeout=self._connect_timeout_s,
                row_factory=dict_row,
            ) as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        # Transaction-local parameterized equivalent of SET LOCAL.
                        cur.execute(
                            "SELECT "
                            "set_config('app.tenant_id', %s, true), "
                            "set_config('app.allowed_regions', %s, true), "
                            "set_config('statement_timeout', %s, true)",
                            (ctx.tenant_id, regions_csv, timeout_literal),
                        )
                        cur.execute(query, query_params)
                        rows = cur.fetchall()
        except psycopg.errors.QueryCanceled as exc:
            raise MetricExecutionTimeoutError(
                f"Metric {metric_id!r} exceeded statement_timeout={timeout_literal}."
            ) from exc
        except psycopg.Error as exc:
            raise SemanticBackendError(
                f"PostgreSQL execution failed for metric {metric_id!r}: {exc}"
            ) from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return SemanticResult(
            metric_id=spec.metric_id,
            metric_version=spec.version,
            sql_view_used=spec.view_name,
            rows=rows,
            row_count=len(rows),
            execution_ms=elapsed_ms,
            redacted_columns=(),
        )

    def explain_lineage(
        self, ctx: SecurityContext, metric_id: str
    ) -> dict[str, Any]:
        spec = self._resolve_authorized_metric(ctx, metric_id)
        return {
            "metric_id": spec.metric_id,
            "version": spec.version,
            "view_name": spec.view_name,
            "grain": spec.grain,
            "source_tables": list(spec.source_tables),
            "select_columns": list(spec.select_columns),
            "allowed_filters": list(spec.allowed_filters),
            "max_rows": spec.max_rows,
            "timeout_ms": spec.timeout_ms,
            "required_role": spec.required_role,
            "rls_enforced": True,
            "session_variables": ["app.tenant_id", "app.allowed_regions"],
        }
