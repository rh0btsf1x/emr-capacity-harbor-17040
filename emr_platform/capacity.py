"""Ward bed capacity, admission control and load shedding.

Starter behaviour: admissions are accepted as fast as callers arrive until
beds physically run out, and under overload nothing is shed at all, so bulk
analytics competes head-on with critical alert traffic.
"""
from __future__ import annotations

import threading
import time
import uuid

from .config import Settings
from .errors import CapacityError, LoadShedError, NotFoundError
from .metrics import Metrics
from .store import Store

WORK_CLASSES = ("critical", "normal", "analytics")


class LoadShedder:
    def __init__(self, metrics: Metrics, settings: Settings):
        self.metrics = metrics
        self.settings = settings

    def decide(self, work_class: str, load: int | None = None) -> bool:
        if work_class not in WORK_CLASSES:
            raise ValueError(f"unknown work class {work_class}")
        current = self.metrics.current_load() if load is None else load
        # Starter: no shedding policy at all; everything is admitted.
        self.metrics.incr(f"shed_decisions_{work_class}")
        return True

    def check(self, work_class: str, load: int | None = None) -> None:
        current = self.metrics.current_load() if load is None else load
        if not self.decide(work_class, current):
            self.metrics.incr(f"load_shed_{work_class}")
            raise LoadShedError(
                f"{work_class} work shed at load {current}",
                work_class=work_class, load=current,
            )


class CapacityService:
    def __init__(self, store: Store, metrics: Metrics, settings: Settings):
        self.store = store
        self.metrics = metrics
        self.settings = settings
        self.shedder = LoadShedder(metrics, settings)
        self._lock = threading.Lock()
        self._admission_times: list[float] = []

    def ward_status(self, ward_id: str) -> dict:
        ward = self.store.query_one("SELECT * FROM wards WHERE id = ?", (ward_id,))
        if ward is None:
            raise NotFoundError(f"ward {ward_id} not found")
        beds = self.store.query(
            "SELECT * FROM beds WHERE ward_id = ? ORDER BY id", (ward_id,)
        )
        occupied = sum(1 for bed in beds if bed["occupied_by"])
        return {
            "ward_id": ward_id,
            "name": ward["name"],
            "capacity": ward["capacity"],
            "beds_total": len(beds),
            "beds_occupied": occupied,
            "beds_free": len(beds) - occupied,
            "occupancy_ratio": round(occupied / len(beds), 3) if beds else 0.0,
        }

    def all_ward_status(self) -> list[dict]:
        rows = self.store.query("SELECT id FROM wards ORDER BY id")
        return [self.ward_status(row["id"]) for row in rows]

    def _free_bed(self, ward_id: str) -> dict | None:
        return self.store.query_one(
            "SELECT * FROM beds WHERE ward_id = ? AND occupied_by IS NULL ORDER BY id",
            (ward_id,),
        )

    def admit(self, patient_id: str, ward_id: str, admitted_at: int,
              urgent: bool = False) -> dict:
        with self._lock:
            patient = self.store.get_patient(patient_id)
            if patient is None:
                raise NotFoundError(f"patient {patient_id} not found")
            status = self.ward_status(ward_id)
            bed = self._free_bed(ward_id)
            if bed is None:
                self.metrics.incr("admissions_rejected_capacity")
                raise CapacityError(
                    f"ward {ward_id} has no free beds",
                    details={"ward_id": ward_id, "capacity": status["capacity"]},
                )
            admission_id = f"SYN-ADM-{uuid.uuid4().hex[:12]}"
            with self.store.transaction():
                self.store.execute(
                    "UPDATE beds SET occupied_by = ? WHERE id = ?",
                    (patient_id, bed["id"]),
                )
                self.store.execute(
                    "INSERT INTO admissions (id, patient_id, ward_id, bed_id, "
                    "admitted_at, status) VALUES (?, ?, ?, ?, ?, 'admitted')",
                    (admission_id, patient_id, ward_id, bed["id"], admitted_at),
                )
            self._admission_times.append(time.monotonic())
            self.metrics.incr("admissions_accepted")
            return {
                "admission_id": admission_id,
                "patient_id": patient_id,
                "ward_id": ward_id,
                "bed_id": bed["id"],
                "admitted_at": admitted_at,
                "urgent": urgent,
                "status": "admitted",
            }

    def discharge(self, patient_id: str) -> dict:
        with self._lock:
            row = self.store.query_one(
                "SELECT * FROM admissions WHERE patient_id = ? AND status = 'admitted' "
                "ORDER BY admitted_at DESC",
                (patient_id,),
            )
            if row is None:
                raise NotFoundError(f"no active admission for {patient_id}")
            with self.store.transaction():
                self.store.execute(
                    "UPDATE beds SET occupied_by = NULL WHERE id = ?", (row["bed_id"],)
                )
                self.store.execute(
                    "UPDATE admissions SET status = 'discharged' WHERE id = ?",
                    (row["id"],),
                )
            self.metrics.incr("discharges")
            return {"patient_id": patient_id, "bed_id": row["bed_id"],
                    "ward_id": row["ward_id"], "status": "discharged"}

    def recent_admission_count(self, window_seconds: float = 60.0) -> int:
        cutoff = time.monotonic() - window_seconds
        with self._lock:
            self._admission_times = [t for t in self._admission_times if t >= cutoff]
            return len(self._admission_times)
