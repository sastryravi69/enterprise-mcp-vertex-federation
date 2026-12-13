"""PostgreSQL-backed governed SemanticBackend with RLS and parameter validation."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from ..interfaces import (
    MetricExecutionTimeoutError,
    MetricSpec,
    SemanticBackend,
    SemanticBackendError,
)
from ..security_context import SecurityContext, SemanticResult
from .contracts import (
    DEFAULT_METRICS_PATH,
    build_lineage_dict,
    load_metric_registry,
    parse_order_by,
    resolve_authorized_metric,
    resolve_limit,
    validate_filters,
)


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
        return resolve_authorized_metric(self._registry, ctx, metric_id)

    def _validate_filters(
        self, spec: MetricSpec, filters: Mapping[str, Any] | None
    ) -> list[tuple[str, Any, bool]]:
        return validate_filters(spec, filters)

    def _resolve_limit(self, spec: MetricSpec, limit: int | None) -> int:
        return resolve_limit(spec, limit)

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

        order_items = parse_order_by(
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
        return build_lineage_dict(spec, rls_enforced=True)
