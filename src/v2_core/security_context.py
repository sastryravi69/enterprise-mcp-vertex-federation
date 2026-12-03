"""Immutable security context and semantic query result contracts for v2_core.

Strictly free of vendor SDK or database driver dependencies so pluggable
implementations can evolve independently across feature branches.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

_TENANT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_REGION_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"SecurityContext.{field_name} must be a non-empty string.")
    return value.strip()


@dataclass(frozen=True, slots=True)
class SecurityContext:
    """Propagated Zero-Trust caller identity, tenant scope, and regional entitlements."""

    subject: str
    tenant_id: str
    roles: tuple[str, ...]
    allowed_regions: tuple[str, ...]
    clearance_level: str = "RESTRICTED"
    auth_method: str = "oidc"
    trace_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self) -> None:
        subject = _require_non_empty_str(self.subject, "subject")
        tenant_id = _require_non_empty_str(self.tenant_id, "tenant_id")
        if not _TENANT_RE.fullmatch(tenant_id):
            raise ValueError(
                f"SecurityContext.tenant_id contains unsupported characters: {tenant_id!r}"
            )

        if isinstance(self.roles, str) or not isinstance(self.roles, Sequence):
            raise ValueError("SecurityContext.roles must be a sequence of role strings.")
        normalized_roles = tuple(
            _require_non_empty_str(role, "roles[]") for role in self.roles
        )
        if not normalized_roles:
            raise ValueError("SecurityContext.roles must contain at least one role.")

        if isinstance(self.allowed_regions, str) or not isinstance(
            self.allowed_regions, Sequence
        ):
            raise ValueError(
                "SecurityContext.allowed_regions must be a sequence of region strings."
            )
        normalized_regions: list[str] = []
        for region in self.allowed_regions:
            clean_region = _require_non_empty_str(region, "allowed_regions[]")
            if not _REGION_RE.fullmatch(clean_region):
                raise ValueError(
                    f"SecurityContext.allowed_regions contains unsupported code: {clean_region!r}"
                )
            normalized_regions.append(clean_region)

        clearance_level = _require_non_empty_str(
            self.clearance_level, "clearance_level"
        )
        auth_method = _require_non_empty_str(self.auth_method, "auth_method")
        trace_id = _require_non_empty_str(self.trace_id, "trace_id")

        object.__setattr__(self, "subject", subject)
        object.__setattr__(self, "tenant_id", tenant_id)
        object.__setattr__(self, "roles", normalized_roles)
        object.__setattr__(self, "allowed_regions", tuple(normalized_regions))
        object.__setattr__(self, "clearance_level", clearance_level)
        object.__setattr__(self, "auth_method", auth_method)
        object.__setattr__(self, "trace_id", trace_id)

    def has_role(self, role: str) -> bool:
        """Return True when the caller holds the exact role."""
        return role in self.roles

    def can_access_region(self, region: str) -> bool:
        """Return True when the caller is entitled to query the given region."""
        return region in self.allowed_regions


@dataclass(frozen=True, slots=True)
class SemanticResult:
    """Governed result returned from a SemanticBackend metric execution."""

    metric_id: str
    metric_version: str
    sql_view_used: str
    rows: tuple[dict[str, Any], ...]
    row_count: int
    execution_ms: float
    redacted_columns: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        metric_id = _require_non_empty_str(self.metric_id, "metric_id")
        metric_version = _require_non_empty_str(self.metric_version, "metric_version")
        sql_view_used = _require_non_empty_str(self.sql_view_used, "sql_view_used")

        if isinstance(self.rows, (str, bytes)) or not isinstance(self.rows, Sequence):
            raise ValueError("SemanticResult.rows must be a sequence of row mappings.")
        normalized_rows = tuple(
            dict(row) if isinstance(row, Mapping) else _invalid_row(row)
            for row in self.rows
        )

        if self.row_count < 0 or self.row_count != len(normalized_rows):
            raise ValueError(
                f"SemanticResult.row_count ({self.row_count}) must match len(rows) ({len(normalized_rows)})."
            )
        if self.execution_ms < 0:
            raise ValueError("SemanticResult.execution_ms must be >= 0.")

        if isinstance(self.redacted_columns, str) or not isinstance(
            self.redacted_columns, Sequence
        ):
            raise ValueError(
                "SemanticResult.redacted_columns must be a sequence of column names."
            )
        normalized_redacted = tuple(
            _require_non_empty_str(col, "redacted_columns[]")
            for col in self.redacted_columns
        )

        object.__setattr__(self, "metric_id", metric_id)
        object.__setattr__(self, "metric_version", metric_version)
        object.__setattr__(self, "sql_view_used", sql_view_used)
        object.__setattr__(self, "rows", normalized_rows)
        object.__setattr__(self, "execution_ms", float(self.execution_ms))
        object.__setattr__(self, "redacted_columns", normalized_redacted)


def _invalid_row(row: Any) -> dict[str, Any]:
    raise ValueError(f"Each entry in SemanticResult.rows must be a mapping, got {type(row).__name__}.")
