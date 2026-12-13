"""Splunk/Loki-ready hash-chained JSONL audit sink for v2_core."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from ..interfaces import AuditSink
from ..security_context import SecurityContext

GENESIS_HASH = "0" * 64


def _canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=_json_default)


def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def _compute_digest(record_without_digest: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(record_without_digest).encode("utf-8")).hexdigest()


class HashChainedJsonAuditSink(AuditSink):
    """Appends tamper-evident, hash-chained JSONL audit records formatted for Splunk HEC / Loki."""

    def __init__(self, log_path: str | Path) -> None:
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._last_hash = self._load_tail_hash()

    def _load_tail_hash(self) -> str:
        if not self.log_path.exists():
            return GENESIS_HASH
        lines = [
            line.strip()
            for line in self.log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not lines:
            return GENESIS_HASH
        last_record = json.loads(lines[-1])
        digest = last_record.get("sha256_digest")
        if not isinstance(digest, str) or len(digest) != 64:
            raise ValueError(f"Corrupt tail record in audit log {self.log_path}")
        return digest

    def emit(self, event: Mapping[str, Any], ctx: SecurityContext) -> None:
        """Append a Splunk/Loki-ready hash-chained audit record to the JSONL log."""
        with self._lock:
            record_body: dict[str, Any] = {
                "timestamp": str(
                    event.get("timestamp") or datetime.now(timezone.utc).isoformat()
                ),
                "trace_id": str(event.get("trace_id") or ctx.trace_id),
                "tenant_id": ctx.tenant_id,
                "subject": ctx.subject,
                "allowed_regions": list(ctx.allowed_regions),
                "metric_id": str(event.get("metric_id", "")),
                "sql_view_used": str(event.get("sql_view_used", "")),
                "model_tier": str(event.get("model_tier", "")),
                "escalated": bool(event.get("escalated", False)),
                "escalation_reason": event.get("escalation_reason"),
                "cache_hit": bool(event.get("cache_hit", False)),
                "hops_used": int(event.get("hops_used", 0)),
                "execution_ms": float(event.get("execution_ms", 0.0)),
                "estimated_cost_usd": float(event.get("estimated_cost_usd", 0.0)),
                "prev_hash": self._last_hash,
            }
            # Preserve any extra governance fields inside the digest boundary
            for key, val in event.items():
                if key not in record_body and key != "sha256_digest":
                    record_body[key] = val

            digest = _compute_digest(record_body)
            full_record = {**record_body, "sha256_digest": digest}
            serialized = json.dumps(
                full_record, sort_keys=True, separators=(",", ":"), default=_json_default
            )
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(serialized + "\n")
            self._last_hash = digest

    def read_records(self) -> list[dict[str, Any]]:
        """Read all JSONL audit records currently persisted on disk."""
        if not self.log_path.exists():
            return []
        records: list[dict[str, Any]] = []
        with self._lock:
            for line in self.log_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if stripped:
                    records.append(json.loads(stripped))
        return records

    def verify_chain_detailed(self) -> tuple[bool, str | None]:
        """Verify cryptographic hash linkage across the entire JSONL audit file."""
        if not self.log_path.exists():
            return True, None

        expected_prev = GENESIS_HASH
        with self._lock:
            raw_lines = self.log_path.read_text(encoding="utf-8").splitlines()

        for idx, raw_line in enumerate(raw_lines):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError as exc:
                return False, f"Line {idx + 1}: invalid JSON ({exc})"

            if not isinstance(record, dict):
                return False, f"Line {idx + 1}: record must be a JSON object"

            prev_hash = record.get("prev_hash")
            stored_digest = record.get("sha256_digest")
            if prev_hash != expected_prev:
                return (
                    False,
                    f"Line {idx + 1}: prev_hash mismatch (expected {expected_prev}, got {prev_hash})",
                )
            if not isinstance(stored_digest, str) or len(stored_digest) != 64:
                return False, f"Line {idx + 1}: missing or malformed sha256_digest"

            body = {k: v for k, v in record.items() if k != "sha256_digest"}
            recomputed = _compute_digest(body)
            if recomputed != stored_digest:
                return (
                    False,
                    f"Line {idx + 1}: sha256_digest mismatch (tampered record)",
                )
            expected_prev = stored_digest

        return True, None

    def verify_chain(self) -> bool:
        """Return True iff every record's digest and prev_hash link verifies cleanly."""
        ok, _ = self.verify_chain_detailed()
        return ok
