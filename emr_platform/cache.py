"""Patient clinical-summary cache.

Starter behaviour: check-then-compute with no coordination, so a burst of
concurrent readers on a cold key all recompute the summary (cache stampede),
and invalidation deletes a legacy key prefix that reads no longer use, so a
fresh lab or order leaves a stale summary behind (invalidation drift).
"""
from __future__ import annotations

import json
import threading
import time

from .errors import InfraError
from .metrics import Metrics


class MemoryBackend:
    def __init__(self):
        self._data: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> str | None:
        with self._lock:
            item = self._data.get(key)
            if item is None:
                return None
            value, expires_at = item
            if expires_at and expires_at < time.monotonic():
                del self._data[key]
                return None
            return value

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        with self._lock:
            expires = time.monotonic() + ttl_seconds if ttl_seconds else 0.0
            self._data[key] = (value, expires)

    def delete(self, key: str) -> int:
        with self._lock:
            return 1 if self._data.pop(key, None) is not None else 0

    def incr(self, key: str) -> int:
        with self._lock:
            current = self._data.get(key)
            value = int(current[0]) + 1 if current else 1
            self._data[key] = (str(value), 0.0)
            return value

    def ping(self) -> bool:
        return True

    def stats(self) -> dict:
        with self._lock:
            return {"backend": "memory", "keys": len(self._data)}


class RedisBackend:
    def __init__(self, redis_url: str):
        try:
            import redis
        except ImportError as exc:
            raise InfraError("redis package is required for live cache mode") from exc
        self._client = redis.Redis.from_url(redis_url, decode_responses=True)
        try:
            self._client.ping()
        except Exception as exc:
            raise InfraError(f"cannot connect to Redis: {exc}") from exc

    def get(self, key: str) -> str | None:
        return self._client.get(key)

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        if ttl_seconds:
            self._client.set(key, value, ex=ttl_seconds)
        else:
            self._client.set(key, value)

    def delete(self, key: str) -> int:
        return int(self._client.delete(key))

    def incr(self, key: str) -> int:
        return int(self._client.incr(key))

    def ping(self) -> bool:
        return bool(self._client.ping())

    def stats(self) -> dict:
        info = self._client.info("stats")
        return {
            "backend": "redis",
            "keys": int(self._client.dbsize()),
            "keyspace_hits": int(info.get("keyspace_hits", 0)),
            "keyspace_misses": int(info.get("keyspace_misses", 0)),
        }


def make_backend(redis_url: str):
    if redis_url:
        return RedisBackend(redis_url)
    return MemoryBackend()


class SummaryCache:
    KEY_PREFIX = "summary:v2:"
    LEGACY_PREFIX = "summary:v1:"

    def __init__(self, backend, metrics: Metrics, ttl_seconds: int = 120):
        self.backend = backend
        self.metrics = metrics
        self.ttl_seconds = ttl_seconds

    def key_for(self, patient_id: str) -> str:
        return f"{self.KEY_PREFIX}{patient_id}"

    def get_cached(self, patient_id: str) -> dict | None:
        raw = self.backend.get(self.key_for(patient_id))
        if raw is None:
            self.metrics.incr("cache_misses")
            return None
        self.metrics.incr("cache_hits")
        return json.loads(raw)

    def put(self, patient_id: str, summary: dict) -> None:
        self.backend.set(self.key_for(patient_id), json.dumps(summary), self.ttl_seconds)
        self.metrics.incr("cache_writes")

    def get_or_compute(self, patient_id: str, compute) -> dict:
        cached = self.get_cached(patient_id)
        if cached is not None:
            return cached
        self.metrics.incr("cache_recomputations")
        summary = compute(patient_id)
        self.put(patient_id, summary)
        return summary

    def invalidate(self, patient_id: str) -> None:
        # Starter bug: deletes the legacy v1 key while reads use v2.
        self.backend.delete(f"{self.LEGACY_PREFIX}{patient_id}")
        self.metrics.incr("cache_invalidations")

    def write_through(self, patient_id: str, summary: dict) -> None:
        self.put(patient_id, summary)
        self.metrics.incr("cache_write_throughs")

    def stats(self) -> dict:
        return self.backend.stats()
