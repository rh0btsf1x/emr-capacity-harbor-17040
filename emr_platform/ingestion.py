"""Batch lab ingestion.

Starter behaviour: one global lock held for the whole batch, one INSERT and
one COMMIT per row, no bound on how much work a caller can pile up, and a
duplicate idempotency key re-fires its critical-value alert. Under a burst
from the lab analyser fleet this serialises every other writer.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

from .cache import SummaryCache
from .cds import CdsEngine
from .config import Settings
from .errors import ValidationError
from .metrics import Metrics, Timer
from .models import LabObservation
from .queueing import BoundedIngestionQueue, WorkQueue
from .store import Store


@dataclass
class IngestResult:
    accepted: int = 0
    duplicates: int = 0
    deferred: int = 0
    alerts_created: int = 0
    critical_labs: int = 0
    commits_used: int = 0
    deferred_keys: list = field(default_factory=list)
    affected_patients: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "accepted": self.accepted,
            "duplicates": self.duplicates,
            "deferred": self.deferred,
            "alerts_created": self.alerts_created,
            "critical_labs": self.critical_labs,
            "commits_used": self.commits_used,
            "deferred_keys": self.deferred_keys,
            "affected_patients": self.affected_patients,
        }


class LabIngestionService:
    def __init__(self, store: Store, cds: CdsEngine, cache: SummaryCache,
                 work_queue: WorkQueue, metrics: Metrics, settings: Settings):
        self.store = store
        self.cds = cds
        self.cache = cache
        self.work_queue = work_queue
        self.metrics = metrics
        self.settings = settings
        self.staging = BoundedIngestionQueue(metrics, settings.ingestion_queue_capacity)
        self._global_lock = threading.Lock()

    def _parse(self, payloads: list[dict]) -> list[LabObservation]:
        if not isinstance(payloads, list):
            raise ValidationError("lab batch must be a list")
        labs = []
        for payload in payloads:
            lab = LabObservation.from_payload(payload)
            alert = self.cds.evaluate_lab(lab)
            lab.critical = 1 if alert is not None else 0
            labs.append(lab)
        return labs

    def ingest_batch(self, payloads: list[dict]) -> IngestResult:
        labs = self._parse(payloads)
        result = IngestResult()
        commits_before = self.metrics.counter("db_commits")
        affected: set[str] = set()
        with Timer(self.metrics, "ingestion_latency"):
            with self._global_lock:
                for lab in labs:
                    if lab.idempotency_key:
                        existing = self.store.existing_lab_keys([lab.idempotency_key])
                        if existing:
                            result.duplicates += 1
                            self.metrics.incr("ingestion_duplicates")
                            # Starter bug: the alert path runs again for a
                            # duplicate, relying on dedupe downstream.
                            alert = self.cds.evaluate_lab(lab)
                            if alert is not None:
                                self.cds.persist_alert(alert)
                                self.store.commit()
                            continue
                    try:
                        self.store.insert_lab(lab)
                    except Exception:
                        self.store.rollback()
                        result.duplicates += 1
                        continue
                    alert = self.cds.evaluate_lab(lab)
                    if alert is not None:
                        result.critical_labs += 1
                        if self.cds.persist_alert(alert):
                            result.alerts_created += 1
                        self.work_queue.enqueue(
                            "critical_alert",
                            {"alert_id": alert.id, "patient_id": lab.patient_id,
                             "message": alert.message},
                        )
                    self.store.commit()
                    result.accepted += 1
                    affected.add(lab.patient_id)
                    self.metrics.incr("labs_ingested")
        for patient_id in sorted(affected):
            self.cache.invalidate(patient_id)
        result.affected_patients = sorted(affected)
        result.commits_used = self.metrics.counter("db_commits") - commits_before
        return result

    def ingest_one(self, payload: dict) -> IngestResult:
        return self.ingest_batch([payload])
