"""Longitudinal patient timeline.

Starter behaviour: load every encounter, then issue two extra queries per
encounter for its labs and orders (classic N+1 amplification), merge and
sort in Python, and page by offset. Correct results, ruinous query count
for a patient with a long history.
"""
from __future__ import annotations

import base64
import json

from .config import Settings
from .errors import NotFoundError, ValidationError
from .metrics import Metrics, Timer
from .store import Store


def encode_cursor(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor(cursor: str) -> dict:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValidationError("invalid timeline cursor") from exc
    if not isinstance(payload, dict):
        raise ValidationError("invalid timeline cursor")
    return payload


def encounter_entry(row: dict) -> dict:
    return {
        "id": row["id"], "kind": "encounter", "ts": row["admitted_at"],
        "patient_id": row["patient_id"], "ward_id": row["ward_id"],
        "summary": f"{row['kind']} encounter acuity {row['acuity']}",
        "acuity": row["acuity"],
    }


def lab_entry(row: dict) -> dict:
    return {
        "id": row["id"], "kind": "lab", "ts": row["observed_at"],
        "patient_id": row["patient_id"], "encounter_id": row["encounter_id"],
        "summary": f"{row['code']}={row['value']} {row['unit']}",
        "code": row["code"], "value": row["value"], "critical": row["critical"],
    }


def order_entry(row: dict) -> dict:
    return {
        "id": row["id"], "kind": "order", "ts": row["ordered_at"],
        "patient_id": row["patient_id"], "encounter_id": row["encounter_id"],
        "summary": f"{row['drug_code']} {row['dose_mg']}mg {row['status']}",
        "drug_code": row["drug_code"], "status": row["status"],
    }


class TimelineService:
    def __init__(self, store: Store, metrics: Metrics, settings: Settings):
        self.store = store
        self.metrics = metrics
        self.settings = settings

    def _clamp_limit(self, limit: int | None) -> int:
        if limit is None:
            return self.settings.timeline_default_limit
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            raise ValidationError("limit must be a positive integer")
        return min(limit, self.settings.timeline_max_limit)

    def get_timeline(self, patient_id: str, limit: int | None = None,
                     cursor: str | None = None) -> dict:
        page_size = self._clamp_limit(limit)
        offset = 0
        if cursor:
            payload = decode_cursor(cursor)
            offset = payload.get("offset")
            if not isinstance(offset, int) or offset < 0:
                raise ValidationError("invalid timeline cursor")
        with Timer(self.metrics, "timeline_latency"):
            patient = self.store.get_patient(patient_id)
            if patient is None:
                raise NotFoundError(f"patient {patient_id} not found")
            entries: list[dict] = []
            for encounter in self.store.encounters_for_patient(patient_id):
                entries.append(encounter_entry(encounter))
                for lab in self.store.labs_for_encounter(encounter["id"]):
                    entries.append(lab_entry(lab))
                for order in self.store.orders_for_encounter(encounter["id"]):
                    entries.append(order_entry(order))
            entries.sort(key=lambda e: (e["ts"], e["id"]), reverse=True)
            page = entries[offset:offset + page_size]
            next_offset = offset + page_size
            next_cursor = (
                encode_cursor({"offset": next_offset})
                if next_offset < len(entries) else None
            )
            self.metrics.incr("timeline_requests")
            return {
                "patient_id": patient_id,
                "entries": page,
                "next_cursor": next_cursor,
                "total_known": len(entries),
            }

    def timeline_kinds(self, patient_id: str) -> dict:
        result = self.get_timeline(patient_id, limit=self.settings.timeline_max_limit)
        counts: dict[str, int] = {}
        for entry in result["entries"]:
            counts[entry["kind"]] = counts.get(entry["kind"], 0) + 1
        return counts
