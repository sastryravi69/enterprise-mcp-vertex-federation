"""Tenant- and region-scoped TTL response cache with Redis + in-memory fallback."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import time
from decimal import Decimal
from typing import Any, Callable, Mapping

from ..interfaces import ResponseCache
from ..security_context import SecurityContext


def _canonicalize(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _canonicalize(value[k]) for k in sorted(value.keys(), key=str)}
    if isinstance(value, (list, tuple)):
        return [_canonicalize(item) for item in value]
    if isinstance(value, Decimal):
        return str(value)
    return value


def build_scoped_cache_key(
    ctx: SecurityContext,
    metric_id: str,
    filters: Mapping[str, Any] | None = None,
    limit: int | None = None,
    extra: Mapping[str, Any] | None = None,
) -> str:
    """Build a deterministic SHA-256 key scoped strictly to tenant, regions, metric, and filters."""
    regions_tuple = tuple(sorted(ctx.allowed_regions))
    canonical_filters = _canonicalize(filters or {})
    key_tuple: dict[str, Any] = {
        "tenant_id": ctx.tenant_id,
        "allowed_regions": list(regions_tuple),
        "metric_id": metric_id,
        "filters": canonical_filters,
        "limit": limit,
    }
    if extra:
        key_tuple["extra"] = _canonicalize(extra)
    encoded = json.dumps(key_tuple, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return f"v2:metric:{ctx.tenant_id}:{metric_id}:{digest}"


def _encode_json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return {"__decimal__": str(value)}
    if isinstance(value, Mapping):
        return {str(k): _encode_json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_encode_json_safe(v) for v in value]
    if isinstance(value, tuple):
        return [_encode_json_safe(v) for v in value]
    return value


def _decode_json_safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        if set(value.keys()) == {"__decimal__"} and isinstance(value["__decimal__"], str):
            return Decimal(value["__decimal__"])
        return {k: _decode_json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_decode_json_safe(v) for v in value]
    return value


class TtlResponseCache(ResponseCache):
    """Thread-safe TTL cache supporting optional Redis with automatic in-memory fallback."""

    def __init__(
        self,
        redis_url: str | None = None,
        default_ttl_seconds: int = 300,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> None:
        if default_ttl_seconds <= 0:
            raise ValueError("default_ttl_seconds must be > 0.")
        self._default_ttl = default_ttl_seconds
        self._clock = monotonic_clock or time.monotonic
        self._lock = threading.Lock()
        self._memory_store: dict[str, tuple[float, dict[str, Any]]] = {}
        self._redis_client: Any = None

        resolved_url = (redis_url if redis_url is not None else os.getenv("V2_REDIS_URL", "")).strip()
        if resolved_url:
            self._redis_client = self._try_connect_redis(resolved_url)

    @staticmethod
    def _try_connect_redis(url: str) -> Any:
        try:
            import redis  # type: ignore[import-not-found]
        except ImportError:
            return None
        try:
            client = redis.Redis.from_url(
                url,
                decode_responses=True,
                socket_connect_timeout=0.5,
                socket_timeout=0.5,
            )
            client.ping()
            return client
        except Exception:
            return None

    @property
    def backend_mode(self) -> str:
        """Return 'redis' if connected to a live Redis instance, else 'memory'."""
        return "redis" if self._redis_client is not None else "memory"

    @staticmethod
    def _namespaced_key(cache_key: str, ctx: SecurityContext) -> str:
        # Defense-in-depth: prevent cross-tenant/cross-region collisions even for raw keys.
        scope = json.dumps(
            {
                "tenant_id": ctx.tenant_id,
                "allowed_regions": sorted(ctx.allowed_regions),
                "cache_key": cache_key,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return f"v2:ns:{hashlib.sha256(scope.encode('utf-8')).hexdigest()}"

    def get(self, cache_key: str, ctx: SecurityContext) -> dict[str, Any] | None:
        namespaced = self._namespaced_key(cache_key, ctx)
        if self._redis_client is not None:
            try:
                raw = self._redis_client.get(namespaced)
                if raw is None:
                    return None
                return _decode_json_safe(json.loads(raw))
            except Exception:
                self._redis_client = None

        now = self._clock()
        with self._lock:
            entry = self._memory_store.get(namespaced)
            if entry is None:
                return None
            expires_at, payload = entry
            if now >= expires_at:
                del self._memory_store[namespaced]
                return None
            return copy.deepcopy(payload)

    def set(
        self,
        cache_key: str,
        value: Mapping[str, Any],
        ctx: SecurityContext,
        ttl_seconds: int = 300,
    ) -> None:
        effective_ttl = ttl_seconds if ttl_seconds > 0 else self._default_ttl
        namespaced = self._namespaced_key(cache_key, ctx)
        payload = copy.deepcopy(dict(value))

        if self._redis_client is not None:
            try:
                encoded = json.dumps(_encode_json_safe(payload), separators=(",", ":"))
                self._redis_client.setex(namespaced, effective_ttl, encoded)
                return
            except Exception:
                self._redis_client = None

        expires_at = self._clock() + effective_ttl
        with self._lock:
            self._memory_store[namespaced] = (expires_at, payload)

    def invalidate(self, cache_key: str, ctx: SecurityContext) -> None:
        namespaced = self._namespaced_key(cache_key, ctx)
        if self._redis_client is not None:
            try:
                self._redis_client.delete(namespaced)
            except Exception:
                self._redis_client = None
        with self._lock:
            self._memory_store.pop(namespaced, None)
