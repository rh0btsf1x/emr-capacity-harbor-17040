"""Runtime settings for the synthetic EMR capacity platform."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    """All tunables that decide whether the platform meets its SLAs."""

    database_url: str = ""
    redis_url: str = ""
    api_base_url: str = "http://127.0.0.1:8765"
    require_live_infra: bool = False
    cache_ttl_seconds: int = 120
    summary_compute_delay_seconds: float = 0.0
    timeline_default_limit: int = 25
    timeline_max_limit: int = 100
    ingestion_batch_size: int = 50
    ingestion_queue_capacity: int = 200
    admission_rate_per_minute: int = 5
    analytics_shed_load: int = 40
    normal_shed_load: int = 80
    work_queue_capacity: int = 1000
    seed: int = 17040
    ward_ids: tuple = field(default_factory=lambda: ("WARD-A", "WARD-B", "WARD-ED"))

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", ""),
            redis_url=os.environ.get("REDIS_URL", ""),
            api_base_url=os.environ.get("API_BASE_URL", "http://127.0.0.1:8765"),
            require_live_infra=os.environ.get("REQUIRE_LIVE_INFRA", "") == "1",
            cache_ttl_seconds=_env_int("EMR_CACHE_TTL", 120),
            summary_compute_delay_seconds=_env_float("EMR_SUMMARY_DELAY", 0.0),
            ingestion_batch_size=_env_int("EMR_INGEST_BATCH", 50),
            ingestion_queue_capacity=_env_int("EMR_INGEST_CAPACITY", 200),
            admission_rate_per_minute=_env_int("EMR_ADMISSION_RATE", 5),
            analytics_shed_load=_env_int("EMR_ANALYTICS_SHED_LOAD", 40),
            normal_shed_load=_env_int("EMR_NORMAL_SHED_LOAD", 80),
            seed=_env_int("EMR_SEED", 17040),
        )

    def validate(self) -> "Settings":
        if self.cache_ttl_seconds <= 0:
            raise ValueError("cache_ttl_seconds must be positive")
        if self.ingestion_batch_size <= 0:
            raise ValueError("ingestion_batch_size must be positive")
        if self.ingestion_queue_capacity < self.ingestion_batch_size:
            raise ValueError("ingestion_queue_capacity must cover one batch")
        if self.admission_rate_per_minute <= 0:
            raise ValueError("admission_rate_per_minute must be positive")
        if not 0 < self.analytics_shed_load < self.normal_shed_load:
            raise ValueError("shed thresholds must be increasing and positive")
        if self.timeline_max_limit < self.timeline_default_limit:
            raise ValueError("timeline limits are inconsistent")
        return self

    @property
    def live_mode(self) -> bool:
        return self.require_live_infra or bool(self.database_url)

    def public_dict(self) -> dict:
        return {
            "live_mode": self.live_mode,
            "cache_ttl_seconds": self.cache_ttl_seconds,
            "ingestion_batch_size": self.ingestion_batch_size,
            "ingestion_queue_capacity": self.ingestion_queue_capacity,
            "admission_rate_per_minute": self.admission_rate_per_minute,
            "analytics_shed_load": self.analytics_shed_load,
            "normal_shed_load": self.normal_shed_load,
            "timeline_max_limit": self.timeline_max_limit,
        }
