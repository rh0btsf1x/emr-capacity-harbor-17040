"""In-process counters and latency samples used to prove SLA behaviour."""
from __future__ import annotations

import math
import threading
import time
from collections import defaultdict


class Metrics:
    def __init__(self):
        self._lock = threading.Lock()
        self._counters: dict[str, int] = defaultdict(int)
        self._samples: dict[str, list[float]] = defaultdict(list)
        self.in_flight = 0
        self.simulated_load = 0

    def incr(self, name: str, amount: int = 1) -> int:
        with self._lock:
            self._counters[name] += amount
            return self._counters[name]

    def counter(self, name: str) -> int:
        with self._lock:
            return self._counters.get(name, 0)

    def observe(self, name: str, value: float) -> None:
        with self._lock:
            bucket = self._samples[name]
            bucket.append(float(value))
            if len(bucket) > 5000:
                del bucket[:1000]

    def percentile(self, name: str, pct: float) -> float:
        with self._lock:
            values = sorted(self._samples.get(name, []))
        if not values:
            return 0.0
        rank = math.ceil((pct / 100.0) * len(values))
        index = min(len(values) - 1, max(0, rank - 1))
        return values[index]

    def sample_count(self, name: str) -> int:
        with self._lock:
            return len(self._samples.get(name, []))

    def set_simulated_load(self, load: int) -> int:
        with self._lock:
            self.simulated_load = max(0, int(load))
            return self.simulated_load

    def current_load(self) -> int:
        with self._lock:
            return self.in_flight + self.simulated_load

    def begin_request(self) -> int:
        with self._lock:
            self.in_flight += 1
            return self.in_flight + self.simulated_load

    def end_request(self) -> None:
        with self._lock:
            self.in_flight = max(0, self.in_flight - 1)

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._samples.clear()
            self.in_flight = 0
            self.simulated_load = 0

    def snapshot(self) -> dict:
        with self._lock:
            counters = dict(self._counters)
            sample_names = list(self._samples.keys())
            load = self.in_flight + self.simulated_load
        latencies = {}
        for name in sample_names:
            latencies[name] = {
                "count": self.sample_count(name),
                "p50_ms": round(self.percentile(name, 50), 3),
                "p95_ms": round(self.percentile(name, 95), 3),
                "p99_ms": round(self.percentile(name, 99), 3),
            }
        return {"counters": counters, "latencies": latencies, "current_load": load}


class Timer:
    def __init__(self, metrics: Metrics, name: str):
        self.metrics = metrics
        self.name = name
        self.started = 0.0

    def __enter__(self) -> "Timer":
        self.started = time.monotonic()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        elapsed_ms = (time.monotonic() - self.started) * 1000.0
        self.metrics.observe(self.name, elapsed_ms)
        return False
