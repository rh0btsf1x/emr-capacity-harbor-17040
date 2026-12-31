"""EmrService: the coupled application facade over every subsystem."""
from __future__ import annotations

import time
import uuid

from .analytics import AnalyticsService
from .cache import SummaryCache, make_backend
from .capacity import CapacityService
from .cds import CdsEngine
from .config import Settings
from .errors import NotFoundError, ValidationError
from .ingestion import LabIngestionService
from .metrics import Metrics, Timer
from .models import Alert, MedicationOrder
from .queueing import WorkItem, WorkQueue
from .store import Store
from .synthetic import SyntheticGenerator
from .timeline import TimelineService


class EmrService:
    def __init__(self, settings: Settings | None = None):
        self.settings = (settings or Settings.from_env()).validate()
        self.metrics = Metrics()
        self.store = Store(self.metrics, self.settings.database_url)
        self.cache = SummaryCache(
            make_backend(self.settings.redis_url),
            self.metrics,
            ttl_seconds=self.settings.cache_ttl_seconds,
        )
        self.cds = CdsEngine(self.store, self.metrics)
        self.work_queue = WorkQueue(self.metrics, self.settings.work_queue_capacity)
        self.timeline = TimelineService(self.store, self.metrics, self.settings)
        self.ingestion = LabIngestionService(
            self.store, self.cds, self.cache, self.work_queue,
            self.metrics, self.settings,
        )
        self.capacity = CapacityService(self.store, self.metrics, self.settings)
        self.analytics = AnalyticsService(self.store, self.metrics)
        self.generator = SyntheticGenerator(self.settings.seed)

    # -- lifecycle ------------------------------------------------------
    def init_schema(self) -> dict:
        self.store.init_schema()
        return {"backend": self.store.backend, "indexes": self.store.index_definitions()}

    def migrate(self) -> dict:
        indexes = self.store.ensure_indexes()
        return {"backend": self.store.backend, "ensured_indexes": indexes,
                "index_definitions": self.store.index_definitions()}

    def seed_synthetic(self, patient_count: int = 12,
                       encounters_per_patient: int = 6,
                       labs_per_encounter: int = 5,
                       orders_per_encounter: int = 2) -> dict:
        cohort = self.generator.cohort(
            patient_count, encounters_per_patient, labs_per_encounter,
            orders_per_encounter,
        )
        with self.store.transaction():
            for ward in cohort["wards"]:
                self.store.insert_ward(ward)
            for bed in cohort["beds"]:
                self.store.insert_bed(bed)
            for patient in cohort["patients"]:
                self.store.insert_patient(patient)
            for encounter in cohort["encounters"]:
                self.store.insert_encounter(encounter)
            for lab in cohort["labs"]:
                alert = self.cds.evaluate_lab(lab)
                lab.critical = 1 if alert is not None else 0
                try:
                    self.store.insert_lab(lab)
                except Exception:
                    self.metrics.incr("seed_lab_conflicts")
            for order in cohort["orders"]:
                try:
                    self.store.insert_order(order)
                except Exception:
                    self.metrics.incr("seed_order_conflicts")
        self.metrics.incr("seed_runs")
        return {
            "patients": len(cohort["patients"]),
            "encounters": len(cohort["encounters"]),
            "labs": len(cohort["labs"]),
            "orders": len(cohort["orders"]),
            "wards": len(cohort["wards"]),
            "beds": len(cohort["beds"]),
        }

    def health(self) -> dict:
        cache_stats = self.cache.stats()
        return {
            "status": "ok",
            "backend": self.store.backend,
            "cache": cache_stats,
            "patients": self.store.count("patients"),
            "queue_depth": self.work_queue.depth(),
            "settings": self.settings.public_dict(),
        }

    # -- clinical reads ---------------------------------------------------
    def get_timeline(self, patient_id: str, limit: int | None = None,
                     cursor: str | None = None) -> dict:
        return self.timeline.get_timeline(patient_id, limit=limit, cursor=cursor)

    def _compute_summary(self, patient_id: str) -> dict:
        if self.settings.summary_compute_delay_seconds:
            time.sleep(self.settings.summary_compute_delay_seconds)
        patient = self.store.get_patient(patient_id)
        if patient is None:
            raise NotFoundError(f"patient {patient_id} not found")
        encounters = self.store.encounters_for_patient(patient_id)
        labs = self.store.labs_for_patient(patient_id)
        orders = self.store.orders_for_patient(patient_id)
        alerts = self.store.alerts_for_patient(patient_id)
        critical_labs = [lab for lab in labs if lab["critical"]]
        active_orders = [o for o in orders if o["status"] == "active"]
        return {
            "patient_id": patient_id,
            "display_name": patient["display_name"],
            "risk_score": patient["risk_score"],
            "encounter_count": len(encounters),
            "lab_count": len(labs),
            "critical_lab_count": len(critical_labs),
            "active_order_count": len(active_orders),
            "active_drugs": sorted({o["drug_code"] for o in active_orders}),
            "alert_count": len(alerts),
            "unacknowledged_critical_alerts": sum(
                1 for a in alerts
                if a["severity"] == "critical" and not a["acknowledged"]
            ),
            "latest_lab": (
                {"code": labs[0]["code"], "value": labs[0]["value"],
                 "observed_at": labs[0]["observed_at"]} if labs else None
            ),
        }

    def get_summary(self, patient_id: str) -> dict:
        with Timer(self.metrics, "summary_latency"):
            return self.cache.get_or_compute(patient_id, self._compute_summary)

    def refresh_summary(self, patient_id: str) -> dict:
        summary = self._compute_summary(patient_id)
        self.cache.write_through(patient_id, summary)
        return summary

    # -- clinical writes --------------------------------------------------
    def ingest_labs(self, payloads: list[dict]) -> dict:
        return self.ingestion.ingest_batch(payloads).to_dict()

    def place_order(self, payload: dict) -> dict:
        order = MedicationOrder.from_payload(payload)
        if self.store.get_patient(order.patient_id) is None:
            raise NotFoundError(f"patient {order.patient_id} not found")
        active = self.store.orders_for_patient(order.patient_id, status="active")
        interaction_alerts = self.cds.check_interactions(active, order)
        with self.store.transaction():
            try:
                self.store.insert_order(order)
            except Exception as exc:
                raise ValidationError(f"order rejected: {exc}") from exc
            for alert in interaction_alerts:
                self.cds.persist_alert(alert)
        for alert in interaction_alerts:
            self.work_queue.enqueue(
                "drug_interaction",
                {"alert_id": alert.id, "patient_id": order.patient_id,
                 "message": alert.message},
            )
        self.cache.invalidate(order.patient_id)
        self.metrics.incr("orders_placed")
        return {
            "order": order.to_dict(),
            "interaction_alerts": [a.to_dict() for a in interaction_alerts],
        }

    def raise_critical_alert(self, patient_id: str, message: str,
                             created_at: int) -> dict:
        self.capacity.shedder.check("critical")
        if self.store.get_patient(patient_id) is None:
            raise NotFoundError(f"patient {patient_id} not found")
        dedupe = f"manual:{patient_id}:{created_at}:{message}"
        alert = Alert(
            id=f"SYN-A-{uuid.uuid4().hex[:16]}",
            patient_id=patient_id,
            kind="manual_critical",
            severity="critical",
            message=message,
            created_at=created_at,
            dedupe_key=dedupe,
        )
        created = self.cds.persist_alert(alert)
        self.store.commit()
        item = self.work_queue.enqueue(
            "critical_alert",
            {"alert_id": alert.id, "patient_id": patient_id, "message": message},
        )
        return {"alert": alert.to_dict(), "created": created,
                "queue_sequence": item.sequence, "queue_depth": self.work_queue.depth()}

    def enqueue_bulk_report(self, report_name: str) -> dict:
        self.capacity.shedder.check("analytics")
        item = self.work_queue.enqueue("bulk_report", {"report": report_name})
        return {"enqueued": report_name, "queue_sequence": item.sequence,
                "queue_depth": self.work_queue.depth()}

    def process_work(self, max_items: int | None = None) -> dict:
        handled: list[dict] = []

        def handler(item: WorkItem) -> None:
            handled.append({"kind": item.kind, "priority": item.priority,
                            "sequence": item.sequence, "payload": item.payload})
            self.metrics.incr(f"work_processed_{item.kind}")

        self.work_queue.process(handler, max_items=max_items)
        return {"processed": handled, "remaining_depth": self.work_queue.depth()}

    # -- capacity and analytics -------------------------------------------
    def admit(self, patient_id: str, ward_id: str, admitted_at: int,
              urgent: bool = False) -> dict:
        return self.capacity.admit(patient_id, ward_id, admitted_at, urgent=urgent)

    def discharge(self, patient_id: str) -> dict:
        return self.capacity.discharge(patient_id)

    def capacity_snapshot(self) -> dict:
        return {"wards": self.capacity.all_ward_status(),
                "recent_admissions": self.capacity.recent_admission_count()}

    def analytics_report(self, report: str = "full") -> dict:
        self.capacity.shedder.check("analytics")
        if report == "census":
            return self.analytics.ward_census()
        if report == "lab_volume":
            return self.analytics.lab_volume_by_code()
        if report == "length_of_stay":
            return self.analytics.length_of_stay()
        if report == "full":
            return self.analytics.full_report()
        raise ValidationError(f"unknown analytics report {report}")

    def set_simulated_load(self, load: int) -> dict:
        self.metrics.set_simulated_load(load)
        return {"simulated_load": load, "current_load": self.metrics.current_load()}

    def metrics_snapshot(self) -> dict:
        snapshot = self.metrics.snapshot()
        snapshot["queue_depth_by_kind"] = self.work_queue.depth_by_kind()
        snapshot["cache"] = self.cache.stats()
        return snapshot

    def close(self) -> None:
        self.store.close()
