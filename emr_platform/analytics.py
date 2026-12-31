"""Bulk analytics reports.

Starter behaviour: per-ward and per-code Python loops issuing a query for
every slice, then aggregating rows in memory. Fine on a demo dataset,
a full-scan storm at hospital scale.
"""
from __future__ import annotations

from .metrics import Metrics, Timer
from .models import LAB_UNITS
from .store import Store


class AnalyticsService:
    def __init__(self, store: Store, metrics: Metrics):
        self.store = store
        self.metrics = metrics

    def ward_census(self) -> dict:
        with Timer(self.metrics, "analytics_latency"):
            wards = self.store.query("SELECT * FROM wards ORDER BY id")
            census = []
            for ward in wards:
                beds = self.store.query(
                    "SELECT * FROM beds WHERE ward_id = ?", (ward["id"],)
                )
                encounters = self.store.query(
                    "SELECT * FROM encounters WHERE ward_id = ?", (ward["id"],)
                )
                occupied = sum(1 for bed in beds if bed["occupied_by"])
                census.append({
                    "ward_id": ward["id"],
                    "capacity": ward["capacity"],
                    "beds_occupied": occupied,
                    "beds_free": len(beds) - occupied,
                    "encounters_total": len(encounters),
                    "icu_encounters": sum(1 for e in encounters if e["kind"] == "icu"),
                })
            self.metrics.incr("analytics_reports")
            return {"wards": census,
                    "total_occupied": sum(c["beds_occupied"] for c in census),
                    "total_capacity": sum(c["capacity"] for c in census)}

    def lab_volume_by_code(self) -> dict:
        with Timer(self.metrics, "analytics_latency"):
            volumes = {}
            for code in sorted(LAB_UNITS):
                rows = self.store.query(
                    "SELECT value, critical FROM lab_observations WHERE code = ?",
                    (code,),
                )
                if rows:
                    volumes[code] = {
                        "count": len(rows),
                        "critical": sum(1 for r in rows if r["critical"]),
                        "mean_value": round(
                            sum(r["value"] for r in rows) / len(rows), 3),
                    }
            self.metrics.incr("analytics_reports")
            return {"by_code": volumes,
                    "total_labs": sum(v["count"] for v in volumes.values())}

    def length_of_stay(self) -> dict:
        with Timer(self.metrics, "analytics_latency"):
            rows = self.store.query(
                "SELECT ward_id, admitted_at, discharged_at FROM encounters "
                "WHERE discharged_at IS NOT NULL"
            )
            by_ward: dict[str, list[float]] = {}
            for row in rows:
                hours = (row["discharged_at"] - row["admitted_at"]) / 3600.0
                by_ward.setdefault(row["ward_id"], []).append(hours)
            report = {}
            for ward_id, hours_list in sorted(by_ward.items()):
                report[ward_id] = {
                    "encounters": len(hours_list),
                    "mean_hours": round(sum(hours_list) / len(hours_list), 2),
                    "max_hours": round(max(hours_list), 2),
                }
            self.metrics.incr("analytics_reports")
            return {"by_ward": report}

    def full_report(self) -> dict:
        return {
            "census": self.ward_census(),
            "lab_volume": self.lab_volume_by_code(),
            "length_of_stay": self.length_of_stay(),
        }
