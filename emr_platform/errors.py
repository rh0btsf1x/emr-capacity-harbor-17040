"""Typed errors shared by the service layer and the HTTP API."""
from __future__ import annotations


class EmrError(Exception):
    code = "emr_error"
    status = 500

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {"error": self.code, "message": self.message, "details": self.details}


class ValidationError(EmrError):
    code = "validation_error"
    status = 400


class NotFoundError(EmrError):
    code = "not_found"
    status = 404


class ConflictError(EmrError):
    code = "conflict"
    status = 409


class CapacityError(EmrError):
    code = "ward_at_capacity"
    status = 409


class BackpressureError(EmrError):
    code = "backpressure"
    status = 429

    def __init__(self, message: str, *, retry_after_seconds: int = 5, details: dict | None = None):
        merged = dict(details or {})
        merged["retry_after_seconds"] = retry_after_seconds
        super().__init__(message, details=merged)
        self.retry_after_seconds = retry_after_seconds


class LoadShedError(EmrError):
    code = "load_shed"
    status = 429

    def __init__(self, message: str, *, work_class: str, load: int):
        super().__init__(message, details={"work_class": work_class, "load": load})
        self.work_class = work_class
        self.load = load


class InfraError(EmrError):
    code = "infra_unavailable"
    status = 503


def error_payload(exc: Exception) -> tuple[int, dict]:
    if isinstance(exc, EmrError):
        return exc.status, exc.to_dict()
    return 500, {"error": "internal_error", "message": str(exc), "details": {}}
