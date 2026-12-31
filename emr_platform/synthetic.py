"""Deterministic synthetic clinical data generation (zero real PHI)."""
from __future__ import annotations

import random

from .models import (
    DRUG_CODES, LAB_UNITS, Bed, Encounter, LabObservation, MedicationOrder,
    Patient, Ward,
)

BASE_TS = 1_735_689_600  # 2025-01-01T00:00:00Z, synthetic epoch anchor
LAB_RANGES = {
    "K": (3.4, 5.2), "NA": (132.0, 148.0), "GLU": (65.0, 240.0),
    "HGB": (9.0, 16.5), "WBC": (3.0, 14.0), "CRE": (0.5, 2.4),
    "TROPONIN": (2.0, 900.0), "LACTATE": (0.6, 4.5),
}
WARD_DEFS = (("WARD-A", "Synthetic Ward A", 24), ("WARD-B", "Synthetic Ward B", 18),
             ("WARD-ED", "Synthetic Emergency Department", 30))


class SyntheticGenerator:
    def __init__(self, seed: int = 17040):
        self.rng = random.Random(seed)
        self.seed = seed

    def wards_and_beds(self) -> tuple[list[Ward], list[Bed]]:
        wards, beds = [], []
        for ward_id, name, capacity in WARD_DEFS:
            wards.append(Ward(id=ward_id, name=name, capacity=capacity))
            for index in range(1, capacity + 1):
                beds.append(Bed(id=f"{ward_id}-BED-{index:02d}", ward_id=ward_id,
                                label=f"Bed {index:02d}"))
        return wards, beds

    def patients(self, count: int) -> list[Patient]:
        patients = []
        for index in range(1, count + 1):
            patients.append(Patient(
                id=f"SYN-P-{index:04d}",
                display_name=f"Synthetic Patient {index:04d}",
                birth_year=self.rng.randint(1940, 2015),
                sex_code=self.rng.choice(("F", "M", "X")),
                risk_score=round(self.rng.random(), 3),
            ))
        return patients

    def encounters(self, patient: Patient, count: int, start_index: int = 1) -> list[Encounter]:
        encounters = []
        for offset in range(count):
            admitted = BASE_TS + self.rng.randint(0, 300) * 86400 + offset * 3600
            stay = self.rng.randint(4, 240) * 3600
            encounters.append(Encounter(
                id=f"SYN-E-{patient.id[-4:]}-{start_index + offset:03d}",
                patient_id=patient.id,
                ward_id=self.rng.choice([w[0] for w in WARD_DEFS]),
                kind=self.rng.choice(("inpatient", "ed", "observation", "icu")),
                admitted_at=admitted,
                discharged_at=admitted + stay,
                acuity=self.rng.randint(1, 5),
            ))
        return encounters

    def labs(self, encounter: Encounter, count: int, start_index: int = 1) -> list[LabObservation]:
        labs = []
        codes = list(LAB_RANGES.keys())
        for offset in range(count):
            code = codes[(start_index + offset) % len(codes)]
            low, high = LAB_RANGES[code]
            value = round(self.rng.uniform(low, high), 2)
            labs.append(LabObservation(
                id=f"SYN-L-{encounter.id[-7:]}-{start_index + offset:03d}",
                patient_id=encounter.patient_id,
                encounter_id=encounter.id,
                code=code,
                value=value,
                unit=LAB_UNITS[code],
                observed_at=encounter.admitted_at + (offset + 1) * 1800,
                critical=0,
                idempotency_key=f"seed-lab-{encounter.id}-{start_index + offset}",
            ))
        return labs

    def orders(self, encounter: Encounter, count: int, start_index: int = 1) -> list[MedicationOrder]:
        orders = []
        for offset in range(count):
            drug = DRUG_CODES[(start_index + offset) % len(DRUG_CODES)]
            orders.append(MedicationOrder(
                id=f"SYN-O-{encounter.id[-7:]}-{start_index + offset:03d}",
                patient_id=encounter.patient_id,
                encounter_id=encounter.id,
                drug_code=drug,
                dose_mg=float(self.rng.choice((2, 5, 10, 25, 50, 100, 500))),
                ordered_at=encounter.admitted_at + (offset + 1) * 2400,
                status="active",
                idempotency_key=f"seed-order-{encounter.id}-{start_index + offset}",
            ))
        return orders

    def cohort(self, patient_count: int = 12, encounters_per_patient: int = 6,
               labs_per_encounter: int = 5, orders_per_encounter: int = 2) -> dict:
        wards, beds = self.wards_and_beds()
        patients = self.patients(patient_count)
        encounters, labs, orders = [], [], []
        for patient in patients:
            patient_encounters = self.encounters(patient, encounters_per_patient)
            encounters.extend(patient_encounters)
            for encounter in patient_encounters:
                labs.extend(self.labs(encounter, labs_per_encounter))
                orders.extend(self.orders(encounter, orders_per_encounter))
        return {"wards": wards, "beds": beds, "patients": patients,
                "encounters": encounters, "labs": labs, "orders": orders}

    def lab_batch(self, patient_id: str, encounter_id: str, count: int,
                  start_ts: int, key_prefix: str) -> list[dict]:
        batch = []
        codes = list(LAB_RANGES.keys())
        for index in range(count):
            code = codes[index % len(codes)]
            low, high = LAB_RANGES[code]
            batch.append({
                "id": f"{key_prefix}-LAB-{index:04d}",
                "patient_id": patient_id,
                "encounter_id": encounter_id,
                "code": code,
                "value": round((low + high) / 2.0, 2),
                "unit": LAB_UNITS[code],
                "observed_at": start_ts + index * 60,
                "idempotency_key": f"{key_prefix}-{index:04d}",
            })
        return batch
