"""Clinical decision support: critical values and drug interactions."""
from __future__ import annotations

import hashlib

from .metrics import Metrics
from .models import Alert, LabObservation, MedicationOrder
from .store import Store

# (critical_low, critical_high) per lab code; None means unbounded on that side.
CRITICAL_THRESHOLDS: dict[str, tuple[float | None, float | None]] = {
    "K": (2.8, 6.0),
    "NA": (120.0, 160.0),
    "GLU": (40.0, 500.0),
    "HGB": (7.0, None),
    "WBC": (1.0, 30.0),
    "CRE": (None, 4.0),
    "TROPONIN": (None, 1000.0),
    "LACTATE": (None, 4.0),
}

INTERACTION_PAIRS: dict[frozenset, tuple[str, str]] = {
    frozenset(("WARFARIN", "ASPIRIN")): ("high", "bleeding risk: anticoagulant plus antiplatelet"),
    frozenset(("WARFARIN", "HEPARIN")): ("critical", "dual anticoagulation bleeding risk"),
    frozenset(("AMIODARONE", "DIGOXIN")): ("high", "digoxin toxicity risk"),
    frozenset(("LISINOPRIL", "FUROSEMIDE")): ("medium", "hypotension and renal monitoring"),
    frozenset(("INSULIN", "METFORMIN")): ("medium", "hypoglycaemia monitoring"),
}

SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}


def _alert_id(dedupe_key: str) -> str:
    digest = hashlib.sha256(dedupe_key.encode("utf-8")).hexdigest()[:16]
    return f"SYN-A-{digest}"


class CdsEngine:
    def __init__(self, store: Store, metrics: Metrics):
        self.store = store
        self.metrics = metrics

    def evaluate_lab(self, lab: LabObservation) -> Alert | None:
        low, high = CRITICAL_THRESHOLDS.get(lab.code, (None, None))
        breached = None
        if low is not None and lab.value < low:
            breached = f"below critical low {low}"
        elif high is not None and lab.value > high:
            breached = f"above critical high {high}"
        if breached is None:
            return None
        dedupe = f"critical:{lab.idempotency_key or lab.id}"
        return Alert(
            id=_alert_id(dedupe),
            patient_id=lab.patient_id,
            kind="critical_value",
            severity="critical",
            message=f"{lab.code}={lab.value} {lab.unit} {breached}",
            created_at=lab.observed_at,
            dedupe_key=dedupe,
        )

    def is_critical(self, lab: LabObservation) -> bool:
        return self.evaluate_lab(lab) is not None

    def check_interactions(self, active_orders: list[dict],
                           new_order: MedicationOrder) -> list[Alert]:
        alerts = []
        active_drugs = {row["drug_code"] for row in active_orders
                        if row.get("status", "active") == "active"}
        for drug in sorted(active_drugs):
            pair = frozenset((drug, new_order.drug_code))
            if len(pair) < 2 or pair not in INTERACTION_PAIRS:
                continue
            severity, message = INTERACTION_PAIRS[pair]
            dedupe = f"interaction:{new_order.idempotency_key or new_order.id}:{drug}"
            alerts.append(Alert(
                id=_alert_id(dedupe),
                patient_id=new_order.patient_id,
                kind="drug_interaction",
                severity=severity,
                message=f"{drug} + {new_order.drug_code}: {message}",
                created_at=new_order.ordered_at,
                dedupe_key=dedupe,
            ))
        return alerts

    def persist_alert(self, alert: Alert) -> bool:
        created = self.store.insert_alert(alert)
        if created:
            self.metrics.incr("alerts_created")
            if alert.severity == "critical":
                self.metrics.incr("critical_alerts_created")
        else:
            self.metrics.incr("alerts_deduped")
        return created

    def evaluate_and_persist_lab(self, lab: LabObservation) -> Alert | None:
        alert = self.evaluate_lab(lab)
        if alert is None:
            return None
        self.persist_alert(alert)
        return alert

    def acknowledge(self, alert_id: str) -> bool:
        changed = self.store.execute(
            "UPDATE alerts SET acknowledged = 1 WHERE id = ?", (alert_id,)
        )
        self.store.commit()
        if changed:
            self.metrics.incr("alerts_acknowledged")
        return bool(changed)

    def unacknowledged_critical(self, patient_id: str) -> list[dict]:
        rows = self.store.alerts_for_patient(patient_id)
        return [row for row in rows
                if row["severity"] == "critical" and not row["acknowledged"]]

    @staticmethod
    def severity_rank(severity: str) -> int:
        return SEVERITY_RANK.get(severity, 0)
