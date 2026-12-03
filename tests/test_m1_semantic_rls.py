"""Milestone 1 verification tests: core contracts, anti-fan-out views, and real PostgreSQL RLS.

No hard constraints (RLS, statement_timeout, join grain, privilege restrictions)
are mocked in these tests; database checks execute against live PostgreSQL 16
using the least-privilege `mcp_readonly` role.
"""

from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from v2_core import (
    InvalidMetricFilterError,
    MetricAuthorizationError,
    MetricNotFoundError,
    SecurityContext,
    SemanticResult,
)
from v2_core.semantic.postgres_backend import (
    PostgresSemanticBackend,
    default_postgres_dsn,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def backend() -> PostgresSemanticBackend:
    return PostgresSemanticBackend()


def _ctx(
    *,
    subject: str = "analyst@tenant-a.example",
    tenant_id: str = "TENANT_A",
    roles: tuple[str, ...] = ("semantic_reader",),
    allowed_regions: tuple[str, ...] = ("EMEA", "APAC"),
) -> SecurityContext:
    return SecurityContext(
        subject=subject,
        tenant_id=tenant_id,
        roles=roles,
        allowed_regions=allowed_regions,
        clearance_level="RESTRICTED",
        auth_method="oidc",
    )


def test_core_contracts_are_immutable_and_vendor_free() -> None:
    ctx = _ctx()
    with pytest.raises(FrozenInstanceError):
        ctx.tenant_id = "TENANT_B"  # type: ignore[misc]

    res = SemanticResult(
        metric_id="account_arr_summary",
        metric_version="1.0.0",
        sql_view_used="v_account_arr_summary",
        rows=[{"account_id": "ACC-A-01"}],
        row_count=1,
        execution_ms=1.5,
        redacted_columns=[],
    )
    with pytest.raises(FrozenInstanceError):
        res.row_count = 99  # type: ignore[misc]
    assert isinstance(res.rows, tuple)
    assert isinstance(res.redacted_columns, tuple)

    forbidden_prefixes = ("psycopg", "yaml", "google", "pydantic", "redis", "mcp")
    for rel_path in (
        "src/v2_core/security_context.py",
        "src/v2_core/interfaces.py",
    ):
        tree = ast.parse((PROJECT_ROOT / rel_path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden_prefixes), (
                        f"Vendor/driver import {alias.name!r} forbidden in {rel_path}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden_prefixes), (
                    f"Vendor/driver import {node.module!r} forbidden in {rel_path}"
                )


def test_metric_contract_enforcement(backend: PostgresSemanticBackend) -> None:
    reader_ctx = _ctx(roles=("semantic_reader",))

    with pytest.raises(MetricNotFoundError):
        backend.execute_metric(reader_ctx, "raw_accounts_dump")

    with pytest.raises(InvalidMetricFilterError):
        backend.execute_metric(
            reader_ctx,
            "account_arr_summary",
            filters={"tenant_id": "TENANT_B"},
        )

    with pytest.raises(InvalidMetricFilterError):
        backend.execute_metric(
            reader_ctx,
            "account_arr_summary",
            filters={"region": "EMEA"},
            limit=5000,
        )

    with pytest.raises(InvalidMetricFilterError):
        backend.execute_metric(
            reader_ctx,
            "account_arr_summary",
            filters={"region": "EMEA"},
            limit=0,
        )

    with pytest.raises(MetricAuthorizationError):
        backend.execute_metric(reader_ctx, "executive_high_risk_accounts")

    visible_ids = {m.metric_id for m in backend.list_metrics(reader_ctx)}
    assert visible_ids == {"account_arr_summary", "regional_revenue_kpis"}

    lineage = backend.explain_lineage(reader_ctx, "account_arr_summary")
    assert lineage["view_name"] == "v_account_arr_summary"
    assert lineage["rls_enforced"] is True
    assert lineage["timeout_ms"] == 3000
    assert set(lineage["source_tables"]) == {
        "accounts",
        "contracts",
        "contract_line_items",
        "invoices",
        "support_tickets",
    }


def test_fanout_accuracy_matches_ground_truth(backend: PostgresSemanticBackend) -> None:
    ctx = _ctx(tenant_id="TENANT_A", allowed_regions=("EMEA", "APAC"))
    res = backend.execute_metric(
        ctx, "account_arr_summary", filters={"account_id": "ACC-A-01"}
    )
    assert res.sql_view_used == "v_account_arr_summary"
    assert res.row_count == 1

    eurogrid = res.rows[0]
    # ACC-A-01 has 2 active contracts (120k + 80k) + 1 expired (50k),
    # 7 line items, 5 invoices, and 6 support tickets.
    assert eurogrid["active_contract_count"] == 2
    assert eurogrid["active_arr_usd"] == Decimal("200000.00")
    assert eurogrid["active_line_item_count"] == 5
    assert eurogrid["active_line_item_total_usd"] == Decimal("200000.00")
    assert eurogrid["billed_invoice_total_usd"] == Decimal("250000.00")
    assert eurogrid["paid_invoice_total_usd"] == Decimal("150000.00")
    assert eurogrid["open_invoice_total_usd"] == Decimal("100000.00")
    assert eurogrid["total_ticket_count"] == 6
    assert eurogrid["open_ticket_count"] == 3
    assert eurogrid["p1_open_ticket_count"] == 2
    assert eurogrid["sla_breached_ticket_count"] == 2

    # ACC-A-04 includes a void invoice (25,000) that must be excluded from billed/open totals.
    apex_res = backend.execute_metric(
        ctx, "account_arr_summary", filters={"account_id": "ACC-A-04"}
    )
    assert apex_res.row_count == 1
    apex = apex_res.rows[0]
    assert apex["active_arr_usd"] == Decimal("250000.00")
    assert apex["billed_invoice_total_usd"] == Decimal("250000.00")
    assert apex["open_invoice_total_usd"] == Decimal("0.00")

    kpi_res = backend.execute_metric(ctx, "regional_revenue_kpis")
    by_key = {(r["region"], r["segment"]): r for r in kpi_res.rows}
    assert by_key[("EMEA", "Enterprise")]["total_active_arr_usd"] == Decimal("200000.00")
    assert by_key[("EMEA", "Strategic")]["total_active_arr_usd"] == Decimal("300000.00")
    assert by_key[("APAC", "Enterprise")]["total_active_arr_usd"] == Decimal("150000.00")
    assert by_key[("APAC", "Strategic")]["total_active_arr_usd"] == Decimal("250000.00")


def test_rls_region_and_tenant_isolation(backend: PostgresSemanticBackend) -> None:
    emea_ctx = _ctx(tenant_id="TENANT_A", allowed_regions=("EMEA",))
    emea_res = backend.execute_metric(emea_ctx, "account_arr_summary")
    assert emea_res.row_count == 2
    assert {r["account_id"] for r in emea_res.rows} == {"ACC-A-01", "ACC-A-02"}
    assert all(r["region"] == "EMEA" for r in emea_res.rows)
    assert all(r["tenant_id"] == "TENANT_A" for r in emea_res.rows)

    # Attempting to query APAC rows from an EMEA-only context must return 0 rows.
    blocked_apac = backend.execute_metric(
        emea_ctx, "account_arr_summary", filters={"region": "APAC"}
    )
    assert blocked_apac.row_count == 0

    # Cross-tenant isolation: TENANT_B cannot read TENANT_A rows.
    tenant_b_ctx = _ctx(
        subject="analyst@tenant-b.example",
        tenant_id="TENANT_B",
        allowed_regions=("EMEA", "APAC"),
    )
    tenant_b_res = backend.execute_metric(tenant_b_ctx, "account_arr_summary")
    assert tenant_b_res.row_count == 2
    assert {r["account_id"] for r in tenant_b_res.rows} == {"ACC-B-01", "ACC-B-02"}
    assert all(r["tenant_id"] == "TENANT_B" for r in tenant_b_res.rows)

    cross_lookup = backend.execute_metric(
        tenant_b_ctx, "account_arr_summary", filters={"account_id": "ACC-A-01"}
    )
    assert cross_lookup.row_count == 0

    # Empty allowed_regions or unknown tenant must fail closed with 0 rows.
    no_region_ctx = _ctx(tenant_id="TENANT_A", allowed_regions=())
    assert backend.execute_metric(no_region_ctx, "account_arr_summary").row_count == 0

    unknown_tenant_ctx = _ctx(tenant_id="TENANT_Z", allowed_regions=("EMEA", "APAC"))
    assert backend.execute_metric(unknown_tenant_ctx, "account_arr_summary").row_count == 0

    # Executive metric succeeds when caller holds executive_analyst role.
    exec_ctx = _ctx(
        tenant_id="TENANT_A",
        roles=("semantic_reader", "executive_analyst"),
        allowed_regions=("EMEA",),
    )
    exec_res = backend.execute_metric(
        exec_ctx, "executive_high_risk_accounts", filters={"risk_tier": "HIGH"}
    )
    assert exec_res.row_count == 1
    assert exec_res.rows[0]["account_id"] == "ACC-A-01"


def test_rls_fails_closed_raw_tables_blocked_and_timeout_enforced() -> None:
    dsn = default_postgres_dsn()
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        # 1. Fail-closed RLS: without SET LOCAL session vars, views return 0 rows.
        with conn.transaction():
            rows = conn.execute("SELECT * FROM v_account_arr_summary").fetchall()
            assert rows == []

        # 2. Least-privilege: mcp_readonly cannot SELECT raw tables directly.
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("SELECT * FROM accounts").fetchall()

        # 3. Least-privilege: mcp_readonly cannot perform DDL.
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction():
                conn.execute("CREATE TABLE unauthorized_probe (id INT)").fetchall()

        # 4. Real PostgreSQL statement_timeout enforcement.
        with pytest.raises(psycopg.errors.QueryCanceled):
            with conn.transaction():
                conn.execute("SELECT set_config('statement_timeout', '50ms', true)")
                conn.execute("SELECT pg_sleep(0.25)")
