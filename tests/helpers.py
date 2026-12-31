"""Shared fixtures: a seeded offline service with deterministic data."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from emr_platform.config import Settings
from emr_platform.models import Encounter, LabObservation, MedicationOrder, Patient
from emr_platform.service import EmrService
from emr_platform.synthetic import BASE_TS, SyntheticGenerator

PATIENT = "SYN-P-0001"


def make_service(**overrides) -> EmrService:
    settings = Settings()
    for key, value in overrides.items():
        setattr(settings, key, value)
    service = EmrService(settings)
    service.init_schema()
    service.seed_synthetic(patient_count=8, encounters_per_patient=6,
                           labs_per_encounter=5, orders_per_encounter=2)
    return service


def add_long_history(service: EmrService, patient_id: str = PATIENT,
                     encounters: int = 30) -> str:
    """Give one patient a long longitudinal history; return an encounter id."""
    generator = SyntheticGenerator(99)
    patient = Patient(id=patient_id, display_name="Synthetic Patient 0001",
                      birth_year=1970, sex_code="F", risk_score=0.5)
    first_encounter = None
    with service.store.transaction():
        for index in range(encounters):
            encounter = Encounter(
                id=f"SYN-E-LONG-{index:03d}", patient_id=patient_id,
                ward_id="WARD-A", kind="inpatient",
                admitted_at=BASE_TS + index * 86400,
                discharged_at=BASE_TS + index * 86400 + 43200, acuity=3,
            )
            service.store.insert_encounter(encounter)
            if first_encounter is None:
                first_encounter = encounter.id
            for lab in generator.labs(encounter, 4, start_index=index * 4 + 1):
                service.store.insert_lab(lab)
            for order in generator.orders(encounter, 2, start_index=index * 2 + 1):
                service.store.insert_order(order)
    return first_encounter


def lab_payload(patient_id: str, encounter_id: str, index: int, *,
                code: str = "K", value: float = 4.2, prefix: str = "t",
                observed_at: int | None = None) -> dict:
    return {
        "id": f"{prefix}-LAB-{index:04d}",
        "patient_id": patient_id,
        "encounter_id": encounter_id,
        "code": code,
        "value": value,
        "unit": "mmol/L",
        "observed_at": BASE_TS + 500 * 86400 + index * 60
        if observed_at is None else observed_at,
        "idempotency_key": f"{prefix}-{index:04d}",
    }


def critical_lab(patient_id: str, encounter_id: str, index: int,
                 prefix: str = "crit") -> dict:
    return lab_payload(patient_id, encounter_id, index, code="K", value=6.9,
                       prefix=prefix)
