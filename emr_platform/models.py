"""Synthetic clinical domain models. No real patient data anywhere."""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .errors import ValidationError

LAB_UNITS = {
    "K": "mmol/L",
    "NA": "mmol/L",
    "GLU": "mg/dL",
    "HGB": "g/dL",
    "WBC": "10^9/L",
    "CRE": "mg/dL",
    "TROPONIN": "ng/L",
    "LACTATE": "mmol/L",
}

DRUG_CODES = (
    "WARFARIN", "ASPIRIN", "HEPARIN", "INSULIN", "METFORMIN",
    "LISINOPRIL", "AMIODARONE", "DIGOXIN", "FUROSEMIDE", "CEFTRIAXONE",
)


def require_text(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} must be a non-empty string")
    return value.strip()


def require_ts(value: int, field_name: str = "ts") -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValidationError(f"{field_name} must be a non-negative integer epoch second")
    return value


@dataclass
class Patient:
    id: str
    display_name: str
    birth_year: int
    sex_code: str
    risk_score: float

    def validate(self) -> "Patient":
        require_text(self.id, "patient id")
        require_text(self.display_name, "display_name")
        if not 1920 <= self.birth_year <= 2026:
            raise ValidationError("birth_year out of synthetic range")
        if self.sex_code not in ("F", "M", "X"):
            raise ValidationError("sex_code must be F, M or X")
        if not 0.0 <= self.risk_score <= 1.0:
            raise ValidationError("risk_score must be within [0, 1]")
        return self

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Encounter:
    id: str
    patient_id: str
    ward_id: str
    kind: str
    admitted_at: int
    discharged_at: int | None
    acuity: int

    def validate(self) -> "Encounter":
        require_text(self.id, "encounter id")
        require_text(self.patient_id, "patient_id")
        if self.kind not in ("inpatient", "ed", "observation", "icu"):
            raise ValidationError("unknown encounter kind")
        require_ts(self.admitted_at, "admitted_at")
        if self.discharged_at is not None and self.discharged_at < self.admitted_at:
            raise ValidationError("discharge precedes admission")
        if not 1 <= self.acuity <= 5:
            raise ValidationError("acuity must be 1..5")
        return self

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class LabObservation:
    id: str
    patient_id: str
    encounter_id: str
    code: str
    value: float
    unit: str
    observed_at: int
    critical: int = 0
    idempotency_key: str = ""

    def validate(self) -> "LabObservation":
        require_text(self.id, "lab id")
        require_text(self.patient_id, "patient_id")
        if self.code not in LAB_UNITS:
            raise ValidationError(f"unknown lab code {self.code}")
        if not isinstance(self.value, (int, float)) or isinstance(self.value, bool):
            raise ValidationError("lab value must be numeric")
        require_ts(self.observed_at, "observed_at")
        if self.critical not in (0, 1):
            raise ValidationError("critical flag must be 0 or 1")
        return self

    @classmethod
    def from_payload(cls, payload: dict) -> "LabObservation":
        if not isinstance(payload, dict):
            raise ValidationError("lab payload must be an object")
        code = str(payload.get("code", "")).upper()
        lab = cls(
            id=str(payload.get("id", "")),
            patient_id=str(payload.get("patient_id", "")),
            encounter_id=str(payload.get("encounter_id", "")),
            code=code,
            value=payload.get("value"),
            unit=str(payload.get("unit") or LAB_UNITS.get(code, "")),
            observed_at=payload.get("observed_at"),
            critical=int(payload.get("critical", 0) or 0),
            idempotency_key=str(payload.get("idempotency_key", "")),
        )
        return lab.validate()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MedicationOrder:
    id: str
    patient_id: str
    encounter_id: str
    drug_code: str
    dose_mg: float
    ordered_at: int
    status: str = "active"
    idempotency_key: str = ""

    def validate(self) -> "MedicationOrder":
        require_text(self.id, "order id")
        require_text(self.patient_id, "patient_id")
        if self.drug_code not in DRUG_CODES:
            raise ValidationError(f"unknown drug code {self.drug_code}")
        if not isinstance(self.dose_mg, (int, float)) or self.dose_mg <= 0:
            raise ValidationError("dose_mg must be positive")
        require_ts(self.ordered_at, "ordered_at")
        if self.status not in ("active", "held", "completed", "cancelled"):
            raise ValidationError("unknown order status")
        return self

    @classmethod
    def from_payload(cls, payload: dict) -> "MedicationOrder":
        if not isinstance(payload, dict):
            raise ValidationError("order payload must be an object")
        order = cls(
            id=str(payload.get("id", "")),
            patient_id=str(payload.get("patient_id", "")),
            encounter_id=str(payload.get("encounter_id", "")),
            drug_code=str(payload.get("drug_code", "")).upper(),
            dose_mg=payload.get("dose_mg"),
            ordered_at=payload.get("ordered_at"),
            status=str(payload.get("status", "active")),
            idempotency_key=str(payload.get("idempotency_key", "")),
        )
        return order.validate()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Alert:
    id: str
    patient_id: str
    kind: str
    severity: str
    message: str
    created_at: int
    acknowledged: int = 0
    dedupe_key: str = ""

    def validate(self) -> "Alert":
        require_text(self.id, "alert id")
        require_text(self.patient_id, "patient_id")
        if self.severity not in ("critical", "high", "medium", "low"):
            raise ValidationError("unknown alert severity")
        require_ts(self.created_at, "created_at")
        return self

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Ward:
    id: str
    name: str
    capacity: int

    def validate(self) -> "Ward":
        require_text(self.id, "ward id")
        if self.capacity <= 0:
            raise ValidationError("ward capacity must be positive")
        return self

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Bed:
    id: str
    ward_id: str
    label: str
    occupied_by: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)
