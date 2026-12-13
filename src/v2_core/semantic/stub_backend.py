"""Pure-Python SemanticBackend mirroring schema.sql seed data, RLS, and grain-locked views.

Strictly intended for pure-Python unit tests and explicit offline dry-runs.
"""

from __future__ import annotations

import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from ..interfaces import MetricSpec, SemanticBackend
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

# Exact mirror of src/v2_core/semantic/schema.sql seed records.
_ACCOUNTS: tuple[dict[str, Any], ...] = (
    {"account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "account_name": "EuroGrid Energy GmbH", "segment": "Enterprise", "industry": "Energy", "risk_tier": "HIGH"},
    {"account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "account_name": "Thames Clearing House", "segment": "Strategic", "industry": "BFSI", "risk_tier": "MEDIUM"},
    {"account_id": "ACC-A-03", "tenant_id": "TENANT_A", "region": "APAC", "account_name": "Pacific Aero Manufacturing", "segment": "Enterprise", "industry": "Manufacturing", "risk_tier": "LOW"},
    {"account_id": "ACC-A-04", "tenant_id": "TENANT_A", "region": "APAC", "account_name": "Apex Semiconductor Foundry", "segment": "Strategic", "industry": "High Tech", "risk_tier": "LOW"},
    {"account_id": "ACC-B-01", "tenant_id": "TENANT_B", "region": "EMEA", "account_name": "Nordic Rail Systems AB", "segment": "Enterprise", "industry": "Logistics", "risk_tier": "HIGH"},
    {"account_id": "ACC-B-02", "tenant_id": "TENANT_B", "region": "APAC", "account_name": "Marina Bay FinTech Pte", "segment": "Strategic", "industry": "BFSI", "risk_tier": "LOW"},
)

_CONTRACTS: tuple[dict[str, Any], ...] = (
    {"contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "status": "active", "annual_contract_value_usd": Decimal("120000.00")},
    {"contract_id": "CON-A-102", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "status": "active", "annual_contract_value_usd": Decimal("80000.00")},
    {"contract_id": "CON-A-103", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "status": "expired", "annual_contract_value_usd": Decimal("50000.00")},
    {"contract_id": "CON-A-201", "account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "status": "active", "annual_contract_value_usd": Decimal("300000.00")},
    {"contract_id": "CON-A-301", "account_id": "ACC-A-03", "tenant_id": "TENANT_A", "region": "APAC", "status": "active", "annual_contract_value_usd": Decimal("150000.00")},
    {"contract_id": "CON-A-401", "account_id": "ACC-A-04", "tenant_id": "TENANT_A", "region": "APAC", "status": "active", "annual_contract_value_usd": Decimal("250000.00")},
    {"contract_id": "CON-B-101", "account_id": "ACC-B-01", "tenant_id": "TENANT_B", "region": "EMEA", "status": "active", "annual_contract_value_usd": Decimal("180000.00")},
    {"contract_id": "CON-B-201", "account_id": "ACC-B-02", "tenant_id": "TENANT_B", "region": "APAC", "status": "active", "annual_contract_value_usd": Decimal("420000.00")},
)

_CONTRACT_LINE_ITEMS: tuple[dict[str, Any], ...] = (
    {"line_item_id": "LI-A-101-1", "contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("60000.00")},
    {"line_item_id": "LI-A-101-2", "contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("40000.00")},
    {"line_item_id": "LI-A-101-3", "contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("20000.00")},
    {"line_item_id": "LI-A-102-1", "contract_id": "CON-A-102", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("50000.00")},
    {"line_item_id": "LI-A-102-2", "contract_id": "CON-A-102", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("30000.00")},
    {"line_item_id": "LI-A-103-1", "contract_id": "CON-A-103", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("30000.00")},
    {"line_item_id": "LI-A-103-2", "contract_id": "CON-A-103", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("20000.00")},
    {"line_item_id": "LI-A-201-1", "contract_id": "CON-A-201", "account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("200000.00")},
    {"line_item_id": "LI-A-201-2", "contract_id": "CON-A-201", "account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "annual_amount_usd": Decimal("100000.00")},
    {"line_item_id": "LI-A-301-1", "contract_id": "CON-A-301", "account_id": "ACC-A-03", "tenant_id": "TENANT_A", "region": "APAC", "annual_amount_usd": Decimal("90000.00")},
    {"line_item_id": "LI-A-301-2", "contract_id": "CON-A-301", "account_id": "ACC-A-03", "tenant_id": "TENANT_A", "region": "APAC", "annual_amount_usd": Decimal("60000.00")},
    {"line_item_id": "LI-A-401-1", "contract_id": "CON-A-401", "account_id": "ACC-A-04", "tenant_id": "TENANT_A", "region": "APAC", "annual_amount_usd": Decimal("150000.00")},
    {"line_item_id": "LI-A-401-2", "contract_id": "CON-A-401", "account_id": "ACC-A-04", "tenant_id": "TENANT_A", "region": "APAC", "annual_amount_usd": Decimal("100000.00")},
    {"line_item_id": "LI-B-101-1", "contract_id": "CON-B-101", "account_id": "ACC-B-01", "tenant_id": "TENANT_B", "region": "EMEA", "annual_amount_usd": Decimal("100000.00")},
    {"line_item_id": "LI-B-101-2", "contract_id": "CON-B-101", "account_id": "ACC-B-01", "tenant_id": "TENANT_B", "region": "EMEA", "annual_amount_usd": Decimal("80000.00")},
    {"line_item_id": "LI-B-201-1", "contract_id": "CON-B-201", "account_id": "ACC-B-02", "tenant_id": "TENANT_B", "region": "APAC", "annual_amount_usd": Decimal("300000.00")},
    {"line_item_id": "LI-B-201-2", "contract_id": "CON-B-201", "account_id": "ACC-B-02", "tenant_id": "TENANT_B", "region": "APAC", "annual_amount_usd": Decimal("120000.00")},
)

_INVOICES: tuple[dict[str, Any], ...] = (
    {"invoice_id": "INV-A-1001", "contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "amount_usd": Decimal("60000.00"), "status": "paid"},
    {"invoice_id": "INV-A-1002", "contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "amount_usd": Decimal("60000.00"), "status": "open"},
    {"invoice_id": "INV-A-1003", "contract_id": "CON-A-102", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "amount_usd": Decimal("40000.00"), "status": "paid"},
    {"invoice_id": "INV-A-1004", "contract_id": "CON-A-102", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "amount_usd": Decimal("40000.00"), "status": "overdue"},
    {"invoice_id": "INV-A-1005", "contract_id": "CON-A-103", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "amount_usd": Decimal("50000.00"), "status": "paid"},
    {"invoice_id": "INV-A-2001", "contract_id": "CON-A-201", "account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "amount_usd": Decimal("100000.00"), "status": "paid"},
    {"invoice_id": "INV-A-2002", "contract_id": "CON-A-201", "account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "amount_usd": Decimal("100000.00"), "status": "paid"},
    {"invoice_id": "INV-A-2003", "contract_id": "CON-A-201", "account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "amount_usd": Decimal("100000.00"), "status": "open"},
    {"invoice_id": "INV-A-3001", "contract_id": "CON-A-301", "account_id": "ACC-A-03", "tenant_id": "TENANT_A", "region": "APAC", "amount_usd": Decimal("75000.00"), "status": "paid"},
    {"invoice_id": "INV-A-3002", "contract_id": "CON-A-301", "account_id": "ACC-A-03", "tenant_id": "TENANT_A", "region": "APAC", "amount_usd": Decimal("75000.00"), "status": "open"},
    {"invoice_id": "INV-A-4001", "contract_id": "CON-A-401", "account_id": "ACC-A-04", "tenant_id": "TENANT_A", "region": "APAC", "amount_usd": Decimal("250000.00"), "status": "paid"},
    {"invoice_id": "INV-A-4002", "contract_id": "CON-A-401", "account_id": "ACC-A-04", "tenant_id": "TENANT_A", "region": "APAC", "amount_usd": Decimal("25000.00"), "status": "void"},
    {"invoice_id": "INV-B-1001", "contract_id": "CON-B-101", "account_id": "ACC-B-01", "tenant_id": "TENANT_B", "region": "EMEA", "amount_usd": Decimal("90000.00"), "status": "paid"},
    {"invoice_id": "INV-B-1002", "contract_id": "CON-B-101", "account_id": "ACC-B-01", "tenant_id": "TENANT_B", "region": "EMEA", "amount_usd": Decimal("90000.00"), "status": "overdue"},
    {"invoice_id": "INV-B-2001", "contract_id": "CON-B-201", "account_id": "ACC-B-02", "tenant_id": "TENANT_B", "region": "APAC", "amount_usd": Decimal("210000.00"), "status": "paid"},
    {"invoice_id": "INV-B-2002", "contract_id": "CON-B-201", "account_id": "ACC-B-02", "tenant_id": "TENANT_B", "region": "APAC", "amount_usd": Decimal("210000.00"), "status": "open"},
)

_SUPPORT_TICKETS: tuple[dict[str, Any], ...] = (
    {"ticket_id": "TKT-A-01", "contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "severity": "P1", "status": "escalated", "sla_breached": True},
    {"ticket_id": "TKT-A-02", "contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "severity": "P2", "status": "open", "sla_breached": False},
    {"ticket_id": "TKT-A-03", "contract_id": "CON-A-101", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "severity": "P3", "status": "resolved", "sla_breached": False},
    {"ticket_id": "TKT-A-04", "contract_id": "CON-A-102", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "severity": "P1", "status": "open", "sla_breached": True},
    {"ticket_id": "TKT-A-05", "contract_id": "CON-A-102", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "severity": "P2", "status": "closed", "sla_breached": False},
    {"ticket_id": "TKT-A-06", "contract_id": "CON-A-103", "account_id": "ACC-A-01", "tenant_id": "TENANT_A", "region": "EMEA", "severity": "P3", "status": "closed", "sla_breached": False},
    {"ticket_id": "TKT-A-07", "contract_id": "CON-A-201", "account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "severity": "P1", "status": "open", "sla_breached": True},
    {"ticket_id": "TKT-A-08", "contract_id": "CON-A-201", "account_id": "ACC-A-02", "tenant_id": "TENANT_A", "region": "EMEA", "severity": "P2", "status": "resolved", "sla_breached": False},
    {"ticket_id": "TKT-A-09", "contract_id": "CON-A-301", "account_id": "ACC-A-03", "tenant_id": "TENANT_A", "region": "APAC", "severity": "P2", "status": "open", "sla_breached": False},
    {"ticket_id": "TKT-A-10", "contract_id": "CON-A-301", "account_id": "ACC-A-03", "tenant_id": "TENANT_A", "region": "APAC", "severity": "P3", "status": "resolved", "sla_breached": False},
    {"ticket_id": "TKT-A-11", "contract_id": "CON-A-401", "account_id": "ACC-A-04", "tenant_id": "TENANT_A", "region": "APAC", "severity": "P3", "status": "closed", "sla_breached": False},
    {"ticket_id": "TKT-B-01", "contract_id": "CON-B-101", "account_id": "ACC-B-01", "tenant_id": "TENANT_B", "region": "EMEA", "severity": "P1", "status": "escalated", "sla_breached": True},
    {"ticket_id": "TKT-B-02", "contract_id": "CON-B-101", "account_id": "ACC-B-01", "tenant_id": "TENANT_B", "region": "EMEA", "severity": "P2", "status": "open", "sla_breached": False},
    {"ticket_id": "TKT-B-03", "contract_id": "CON-B-201", "account_id": "ACC-B-02", "tenant_id": "TENANT_B", "region": "APAC", "severity": "P2", "status": "open", "sla_breached": False},
)


def _rls_visible(rows: tuple[dict[str, Any], ...], ctx: SecurityContext) -> list[dict[str, Any]]:
    allowed = set(ctx.allowed_regions)
    return [
        r for r in rows if r["tenant_id"] == ctx.tenant_id and r["region"] in allowed
    ]


class StubSemanticBackend(SemanticBackend):
    """Deterministic in-memory SemanticBackend mirroring PostgreSQL RLS and anti-fan-out views."""

    def __init__(self, metrics_path: Path = DEFAULT_METRICS_PATH) -> None:
        self._metrics_path = metrics_path
        self._registry = load_metric_registry(metrics_path)
        self.call_count = 0

    def list_metrics(self, ctx: SecurityContext) -> list[MetricSpec]:
        return [
            spec
            for spec in self._registry.values()
            if ctx.has_role(spec.required_role)
        ]

    def _compute_account_arr_summary(self, ctx: SecurityContext) -> list[dict[str, Any]]:
        accounts = _rls_visible(_ACCOUNTS, ctx)
        contracts = _rls_visible(_CONTRACTS, ctx)
        line_items = _rls_visible(_CONTRACT_LINE_ITEMS, ctx)
        invoices = _rls_visible(_INVOICES, ctx)
        tickets = _rls_visible(_SUPPORT_TICKETS, ctx)

        contract_status_by_key = {
            (c["contract_id"], c["account_id"], c["tenant_id"], c["region"]): c["status"]
            for c in contracts
        }

        results: list[dict[str, Any]] = []
        for acct in accounts:
            key = (acct["account_id"], acct["tenant_id"], acct["region"])
            acct_contracts = [
                c for c in contracts if (c["account_id"], c["tenant_id"], c["region"]) == key
            ]
            active_contracts = [c for c in acct_contracts if c["status"] == "active"]
            acct_lis = [
                li for li in line_items if (li["account_id"], li["tenant_id"], li["region"]) == key
            ]
            active_lis = [
                li
                for li in acct_lis
                if contract_status_by_key.get(
                    (li["contract_id"], li["account_id"], li["tenant_id"], li["region"])
                )
                == "active"
            ]
            acct_invs = [
                inv for inv in invoices if (inv["account_id"], inv["tenant_id"], inv["region"]) == key
            ]
            acct_tickets = [
                t for t in tickets if (t["account_id"], t["tenant_id"], t["region"]) == key
            ]

            results.append(
                {
                    "tenant_id": acct["tenant_id"],
                    "account_id": acct["account_id"],
                    "account_name": acct["account_name"],
                    "region": acct["region"],
                    "segment": acct["segment"],
                    "industry": acct["industry"],
                    "risk_tier": acct["risk_tier"],
                    "active_contract_count": len(active_contracts),
                    "active_arr_usd": sum(
                        (c["annual_contract_value_usd"] for c in active_contracts),
                        Decimal("0.00"),
                    ),
                    "active_line_item_count": len(active_lis),
                    "active_line_item_total_usd": sum(
                        (li["annual_amount_usd"] for li in active_lis),
                        Decimal("0.00"),
                    ),
                    "billed_invoice_total_usd": sum(
                        (i["amount_usd"] for i in acct_invs if i["status"] != "void"),
                        Decimal("0.00"),
                    ),
                    "paid_invoice_total_usd": sum(
                        (i["amount_usd"] for i in acct_invs if i["status"] == "paid"),
                        Decimal("0.00"),
                    ),
                    "open_invoice_total_usd": sum(
                        (
                            i["amount_usd"]
                            for i in acct_invs
                            if i["status"] in ("open", "overdue")
                        ),
                        Decimal("0.00"),
                    ),
                    "total_ticket_count": len(acct_tickets),
                    "open_ticket_count": sum(
                        1 for t in acct_tickets if t["status"] in ("open", "escalated")
                    ),
                    "p1_open_ticket_count": sum(
                        1
                        for t in acct_tickets
                        if t["severity"] == "P1" and t["status"] in ("open", "escalated")
                    ),
                    "sla_breached_ticket_count": sum(
                        1 for t in acct_tickets if t["sla_breached"] is True
                    ),
                }
            )
        return results

    def _compute_regional_revenue_kpis(self, ctx: SecurityContext) -> list[dict[str, Any]]:
        account_rows = self._compute_account_arr_summary(ctx)
        groups: dict[tuple[str, str, str], dict[str, Any]] = {}
        for row in account_rows:
            gkey = (row["tenant_id"], row["region"], row["segment"])
            bucket = groups.get(gkey)
            if bucket is None:
                bucket = {
                    "tenant_id": row["tenant_id"],
                    "region": row["region"],
                    "segment": row["segment"],
                    "account_count": 0,
                    "active_contract_count": 0,
                    "total_active_arr_usd": Decimal("0.00"),
                    "total_billed_invoice_usd": Decimal("0.00"),
                    "total_paid_invoice_usd": Decimal("0.00"),
                    "total_open_invoice_usd": Decimal("0.00"),
                    "total_open_tickets": 0,
                    "total_p1_open_tickets": 0,
                    "total_sla_breaches": 0,
                }
                groups[gkey] = bucket

            bucket["account_count"] += 1
            bucket["active_contract_count"] += row["active_contract_count"]
            bucket["total_active_arr_usd"] += row["active_arr_usd"]
            bucket["total_billed_invoice_usd"] += row["billed_invoice_total_usd"]
            bucket["total_paid_invoice_usd"] += row["paid_invoice_total_usd"]
            bucket["total_open_invoice_usd"] += row["open_invoice_total_usd"]
            bucket["total_open_tickets"] += row["open_ticket_count"]
            bucket["total_p1_open_tickets"] += row["p1_open_ticket_count"]
            bucket["total_sla_breaches"] += row["sla_breached_ticket_count"]

        return list(groups.values())

    def execute_metric(
        self,
        ctx: SecurityContext,
        metric_id: str,
        filters: Mapping[str, Any] | None = None,
        limit: int | None = None,
    ) -> SemanticResult:
        started = time.perf_counter()
        self.call_count += 1

        spec = resolve_authorized_metric(self._registry, ctx, metric_id)
        validated_filters = validate_filters(spec, filters)
        effective_limit = resolve_limit(spec, limit)

        if spec.view_name == "v_account_arr_summary":
            view_rows = self._compute_account_arr_summary(ctx)
        elif spec.view_name == "v_regional_revenue_kpis":
            view_rows = self._compute_regional_revenue_kpis(ctx)
        else:
            raise ValueError(f"Unsupported view_name {spec.view_name!r}")

        filtered: list[dict[str, Any]] = []
        for row in view_rows:
            match = True
            for col, expected, is_seq in validated_filters:
                if is_seq:
                    if row.get(col) not in expected:
                        match = False
                        break
                else:
                    if row.get(col) != expected:
                        match = False
                        break
            if match:
                filtered.append({col: row[col] for col in spec.select_columns})

        order_items = parse_order_by(
            spec.default_order_by, frozenset(spec.select_columns)
        )
        for col, direction in reversed(order_items):
            filtered.sort(key=lambda r: r[col], reverse=(direction == "DESC"))

        capped = filtered[:effective_limit]
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return SemanticResult(
            metric_id=spec.metric_id,
            metric_version=spec.version,
            sql_view_used=spec.view_name,
            rows=capped,
            row_count=len(capped),
            execution_ms=elapsed_ms,
            redacted_columns=(),
        )

    def explain_lineage(
        self, ctx: SecurityContext, metric_id: str
    ) -> dict[str, Any]:
        spec = resolve_authorized_metric(self._registry, ctx, metric_id)
        return build_lineage_dict(spec, rls_enforced=True)

    @staticmethod
    def naive_unaggregated_join_summary(
        ctx: SecurityContext, account_id: str
    ) -> dict[str, Any]:
        """Compute an intentionally flawed 5-table naive join to demonstrate fan-out inflation."""
        allowed = set(ctx.allowed_regions)
        contracts = [
            c
            for c in _CONTRACTS
            if c["tenant_id"] == ctx.tenant_id
            and c["region"] in allowed
            and c["account_id"] == account_id
            and c["status"] == "active"
        ]
        naive_rows = 0
        inflated_arr = Decimal("0.00")
        inflated_invoice_total = Decimal("0.00")

        for c in contracts:
            lis = [li for li in _CONTRACT_LINE_ITEMS if li["contract_id"] == c["contract_id"]]
            invs = [i for i in _INVOICES if i["contract_id"] == c["contract_id"] and i["status"] != "void"]
            tkts = [t for t in _SUPPORT_TICKETS if t["contract_id"] == c["contract_id"]]
            for _li in lis:
                for inv in invs:
                    for _t in tkts:
                        naive_rows += 1
                        inflated_arr += c["annual_contract_value_usd"]
                        inflated_invoice_total += inv["amount_usd"]

        return {
            "account_id": account_id,
            "joined_row_count": naive_rows,
            "inflated_active_arr_usd": inflated_arr,
            "inflated_invoice_total_usd": inflated_invoice_total,
        }
