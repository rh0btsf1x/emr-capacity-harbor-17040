"""Work queue for CDS alerts and bulk reports.

Starter behaviour: one shared FIFO queue. A critical-value alert enqueued
behind fifty bulk reports waits behind all fifty, which breaches the alert
latency SLA under exactly the load that produces critical values.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

from .errors import BackpressureError
from .metrics import Metrics

PRIORITY_CRITICAL = 100
PRIORITY_HIGH = 60
PRIORITY_NORMAL = 30
PRIORITY_LOW = 10

KIND_PRIORITY = {
    "critical_alert": PRIORITY_CRITICAL,
    "drug_interaction": PRIORITY_HIGH,
    "admission": PRIORITY_NORMAL,
    "summary_refresh": PRIORITY_NORMAL,
    "bulk_report": PRIORITY_LOW,
    "analytics": PRIORITY_LOW,
}


@dataclass
class WorkItem:
    kind: str
    payload: dict
    priority: int
    enqueued_at: float = field(default_factory=time.monotonic)
    sequence: int = 0

    @property
    def is_critical(self) -> bool:
        return self.priority >= PRIORITY_CRITICAL


class WorkQueue:
    """Single FIFO queue shared by every work class (starter design)."""

    def __init__(self, metrics: Metrics, capacity: int = 1000):
        self.metrics = metrics
        self.capacity = capacity
        self._items: deque[WorkItem] = deque()
        self._lock = threading.Lock()
        self._sequence = 0

    def enqueue(self, kind: str, payload: dict, priority: int | None = None) -> WorkItem:
        with self._lock:
            if len(self._items) >= self.capacity and kind != "critical_alert":
                self.metrics.incr("queue_rejected_full")
                raise BackpressureError("work queue is full", retry_after_seconds=2)
            self._sequence += 1
            item = WorkItem(
                kind=kind,
                payload=dict(payload),
                priority=KIND_PRIORITY.get(kind, PRIORITY_NORMAL)
                if priority is None else priority,
                sequence=self._sequence,
            )
            self._items.append(item)
            self.metrics.incr("queue_enqueued")
            self.metrics.incr(f"queue_enqueued_{kind}")
            return item

    def dequeue(self) -> WorkItem | None:
        with self._lock:
            if not self._items:
                return None
            item = self._items.popleft()
            wait_ms = (time.monotonic() - item.enqueued_at) * 1000.0
            self.metrics.observe(f"queue_wait_{item.kind}", wait_ms)
            self.metrics.incr("queue_dequeued")
            return item

    def peek(self) -> WorkItem | None:
        with self._lock:
            return self._items[0] if self._items else None

    def depth(self) -> int:
        with self._lock:
            return len(self._items)

    def depth_by_kind(self) -> dict:
        with self._lock:
            counts: dict[str, int] = {}
            for item in self._items:
                counts[item.kind] = counts.get(item.kind, 0) + 1
            return counts

    def process(self, handler, max_items: int | None = None) -> list[WorkItem]:
        processed = []
        while max_items is None or len(processed) < max_items:
            item = self.dequeue()
            if item is None:
                break
            handler(item)
            processed.append(item)
        return processed

    def clear(self) -> int:
        with self._lock:
            count = len(self._items)
            self._items.clear()
            return count


class BoundedIngestionQueue:
    """Bounded staging buffer used to apply backpressure to lab batches."""

    def __init__(self, metrics: Metrics, capacity: int):
        self.metrics = metrics
        self.capacity = capacity
        self._items: deque = deque()
        self._lock = threading.Lock()
        self.max_depth_seen = 0

    def offer(self, item) -> bool:
        with self._lock:
            if len(self._items) >= self.capacity:
                self.metrics.incr("ingestion_backpressure_rejections")
                return False
            self._items.append(item)
            self.max_depth_seen = max(self.max_depth_seen, len(self._items))
            return True

    def offer_many(self, items: list) -> tuple[list, list]:
        accepted, deferred = [], []
        for item in items:
            if self.offer(item):
                accepted.append(item)
            else:
                deferred.append(item)
        return accepted, deferred

    def drain(self, batch_size: int) -> list:
        with self._lock:
            batch = []
            while self._items and len(batch) < batch_size:
                batch.append(self._items.popleft())
            return batch

    def depth(self) -> int:
        with self._lock:
            return len(self._items)
