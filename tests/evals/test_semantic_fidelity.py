"""Golden semantic fidelity and zero-leak regression gate (10 business queries)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from v2_core.router import (
    CascadeModelRouter,
    DeterministicBudgetGuardrail,
    TtlResponseCache,
)
from v2_core.security_context import SecurityContext
from v2_core.semantic import StubSemanticBackend
from v2_core.telemetry import HashChainedJsonAuditSink

GOLDEN_DATASET_PATH = Path(__file__).with_name("golden_dataset.yaml")


def _load_golden_cases() -> list[dict[str, Any]]:
    raw = yaml.safe_load(GOLDEN_DATASET_PATH.read_text(encoding="utf-8"))
    cases = raw["cases"]
    assert len(cases) == 10
    return cases


@pytest.mark.parametrize(
    "case",
    _load_golden_cases(),
    ids=lambda c: c["case_id"],
)
def test_golden_semantic_fidelity_and_isolation(
    case: dict[str, Any], tmp_path: Path
) -> None:
    backend = StubSemanticBackend()
    router = CascadeModelRouter(
        backend=backend,
        guardrail=DeterministicBudgetGuardrail(),
        cache=TtlResponseCache(),
        audit_sink=HashChainedJsonAuditSink(tmp_path / f"{case['case_id']}_audit.jsonl"),
    )
    ctx = SecurityContext(
        subject=f"eval-runner@{case['tenant_id'].lower()}.example",
        tenant_id=case["tenant_id"],
        roles=tuple(case["roles"]),
        allowed_regions=tuple(case["allowed_regions"]),
    )

    res = router.execute(
        case["prompt"],
        ctx,
        metric_id=case["metric_id"],
        filters=case.get("filters") or None,
    )

    assert res.final_tier == case["expected_tier"]
    assert res.row_count == case["expected_row_count"]
    assert all(r["tenant_id"] == case["tenant_id"] for r in res.rows)

    returned_accounts = {r["account_id"] for r in res.rows if "account_id" in r}
    for forbidden_acct in case.get("forbidden_account_ids", []):
        assert forbidden_acct not in returned_accounts

    returned_regions = {r["region"] for r in res.rows if "region" in r}
    for forbidden_region in case.get("forbidden_regions", []):
        assert forbidden_region not in returned_regions

    for idx, expected_row in enumerate(case.get("expected_rows", [])):
        actual_row = res.rows[idx]
        for col, expected_val in expected_row.items():
            if col.endswith("_usd"):
                assert actual_row[col] == Decimal(str(expected_val))
            else:
                assert actual_row[col] == expected_val

    if "expected_totals" in case:
        totals = case["expected_totals"]
        assert sum((r["total_active_arr_usd"] for r in res.rows), Decimal("0.00")) == Decimal(
            str(totals["total_active_arr_usd"])
        )
        assert sum((r["total_billed_invoice_usd"] for r in res.rows), Decimal("0.00")) == Decimal(
            str(totals["total_billed_invoice_usd"])
        )
        assert sum((r["total_open_invoice_usd"] for r in res.rows), Decimal("0.00")) == Decimal(
            str(totals["total_open_invoice_usd"])
        )
        assert sum(r["total_open_tickets"] for r in res.rows) == totals["total_open_tickets"]
