#!/usr/bin/env python3
"""Mutation suite over the reference-solved tree.

Each mutant is a small, realistic business-logic change. A mutant is
KILLED when the verifier subset that covers its subsystem fails. The kill
rate must be at least 90 percent.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc",
                                ".solution_applied")

# (id, file, old, new, test file patterns)
MUTANTS = [
    ("M01-skip-composite-indexes", "emr_platform/store.py",
     "for statement in STARTER_INDEXES:",
     "for statement in STARTER_INDEXES[:5]:",
     ["test_timeline.py", "test_live_infra.py"]),
    ("M02-timeline-no-lookahead", "emr_platform/timeline.py",
     "tuple(params + [page_size + 1])", "tuple(params + [page_size])",
     ["test_timeline.py"]),
    ("M03-timeline-oldest-first", "emr_platform/timeline.py",
     "ORDER BY ts DESC, id DESC", "ORDER BY ts ASC, id ASC",
     ["test_timeline.py"]),
    ("M04-keyset-direction-flipped", "emr_platform/timeline.py",
     'keyset = "AND (ts < ? OR (ts = ? AND id < ?))"',
     'keyset = "AND (ts > ? OR (ts = ? AND id > ?))"',
     ["test_timeline.py"]),
    ("M05-timeline-limit-unclamped", "emr_platform/timeline.py",
     "return min(limit, self.settings.timeline_max_limit)",
     "return limit",
     ["test_timeline.py"]),
    ("M06-cache-invalidate-wrong-key", "emr_platform/cache.py",
     "            self.backend.delete(self.key_for(patient_id))",
     "            self.backend.delete(f'{self.LEGACY_PREFIX}stale')",
     ["test_cache.py", "test_live_infra.py"]),
    ("M07-singleflight-lock-per-caller", "emr_platform/cache.py",
     "            lock = self._key_locks.get(patient_id)",
     "            lock = None",
     ["test_cache.py"]),
    ("M08-cache-stores-empty-summary", "emr_platform/cache.py",
     "self.backend.set(self.key_for(patient_id), json.dumps(summary), self.ttl_seconds)",
     "self.backend.set(self.key_for(patient_id), json.dumps({}), self.ttl_seconds)",
     ["test_cache.py"]),
    ("M09-cache-never-hits", "emr_platform/cache.py",
     "        raw = self.backend.get(self.key_for(patient_id))",
     "        raw = None",
     ["test_cache.py"]),
    ("M10-ingestion-unbounded", "emr_platform/ingestion.py",
     "            admitted, deferred = self.staging.offer_many(labs)",
     "            admitted, deferred = labs, []",
     ["test_ingestion.py"]),
    ("M11-ingestion-commit-per-row", "emr_platform/ingestion.py",
     "            batch_size = self.settings.ingestion_batch_size",
     "            batch_size = 1",
     ["test_ingestion.py"]),
    ("M12-ingestion-no-dedupe", "emr_platform/ingestion.py",
     "                if key and (key in existing or key in seen_in_batch):",
     "                if False:",
     ["test_ingestion.py"]),
    ("M13-critical-alert-not-persisted", "emr_platform/ingestion.py",
     "                            if self.cds.persist_alert(alert):",
     "                            if False:",
     ["test_ingestion.py"]),
    ("M14-deferred-keys-hidden", "emr_platform/ingestion.py",
     "            result.deferred_keys = [\n"
     "                lab.idempotency_key or lab.id for lab in deferred\n"
     "            ]",
     "            result.deferred_keys = []",
     ["test_ingestion.py"]),
    ("M15-ingestion-no-cache-invalidate", "emr_platform/ingestion.py",
     "            self.cache.invalidate(patient_id)",
     "            self.metrics.incr('cache_invalidations')",
     ["test_cache.py"]),
    ("M16-potassium-threshold-raised", "emr_platform/cds.py",
     '"K": (2.8, 6.0),', '"K": (2.8, 9.0),',
     ["test_cds_queue.py", "test_ingestion.py"]),
    ("M17-potassium-low-threshold-lowered", "emr_platform/cds.py",
     '"K": (2.8, 6.0),', '"K": (1.0, 6.0),',
     ["test_cds_queue.py"]),
    ("M18-interaction-severity-downgraded", "emr_platform/cds.py",
     'frozenset(("WARFARIN", "HEPARIN")): ("critical",',
     'frozenset(("WARFARIN", "HEPARIN")): ("low",',
     ["test_cds_queue.py"]),
    ("M19-critical-comparison-inverted", "emr_platform/cds.py",
     "        elif high is not None and lab.value > high:",
     "        elif high is not None and lab.value < high:",
     ["test_cds_queue.py", "test_ingestion.py"]),
    ("M20-severity-rank-flattened", "emr_platform/cds.py",
     'SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1}',
     'SEVERITY_RANK = {"critical": 1, "high": 3, "medium": 2, "low": 4}',
     ["test_cds_queue.py"]),
    ("M21-queue-priority-inverted", "emr_platform/queueing.py",
     "heapq.heappush(self._heap, (-item.priority, item.sequence, item))",
     "heapq.heappush(self._heap, (item.priority, item.sequence, item))",
     ["test_cds_queue.py"]),
    ("M22-queue-lifo-within-class", "emr_platform/queueing.py",
     "heapq.heappush(self._heap, (-item.priority, item.sequence, item))",
     "heapq.heappush(self._heap, (-item.priority, -item.sequence, item))",
     ["test_cds_queue.py"]),
    ("M23-critical-priority-demoted", "emr_platform/queueing.py",
     '"critical_alert": PRIORITY_CRITICAL,',
     '"critical_alert": PRIORITY_LOW,',
     ["test_cds_queue.py"]),
    ("M24-analytics-never-shed", "emr_platform/capacity.py",
     "            return current < self.settings.analytics_shed_load",
     "            return True",
     ["test_capacity_shedding.py"]),
    ("M25-critical-shed-under-load", "emr_platform/capacity.py",
     '        if work_class == "critical":\n            return True',
     '        if work_class == "critical":\n            return current < 10',
     ["test_capacity_shedding.py"]),
    ("M26-admission-rate-limit-raised", "emr_platform/capacity.py",
     "if recent >= self.settings.admission_rate_per_minute:",
     "if recent >= self.settings.admission_rate_per_minute + 100:",
     ["test_capacity_shedding.py"]),
    ("M27-urgent-bypass-removed", "emr_platform/capacity.py",
     "            if not urgent:",
     "            if True:",
     ["test_capacity_shedding.py"]),
    ("M28-bed-not-occupied-on-admit", "emr_platform/capacity.py",
     "                    (patient_id, bed[\"id\"]),",
     "                    (None, bed[\"id\"]),",
     ["test_capacity_shedding.py"]),
    ("M29-census-capacity-inflated", "emr_platform/analytics.py",
     '"total_capacity": sum(c["capacity"] for c in census)}',
     '"total_capacity": sum(c["capacity"] for c in census) + 1}',
     ["test_analytics_service.py"]),
    ("M30-lab-volume-count-inflated", "emr_platform/analytics.py",
     '                        "count": int(row["n"]),',
     '                        "count": int(row["n"]) + 1,',
     ["test_analytics_service.py"]),
    ("M31-summary-active-drugs-hidden", "emr_platform/service.py",
     '            "active_drugs": sorted({o["drug_code"] for o in active_orders}),',
     '            "active_drugs": [],',
     ["test_cache.py"]),
    ("M32-order-no-cache-invalidate", "emr_platform/service.py",
     "        self.cache.invalidate(order.patient_id)",
     "        self.metrics.incr('cache_invalidations')",
     ["test_cache.py"]),
    ("M33-critical-checked-as-analytics", "emr_platform/service.py",
     '        self.capacity.shedder.check("critical")',
     '        self.capacity.shedder.check("analytics")',
     ["test_capacity_shedding.py", "test_api_cli.py"]),
    ("M34-bulk-report-not-shed", "emr_platform/service.py",
     '    def enqueue_bulk_report(self, report_name: str) -> dict:\n'
     '        self.capacity.shedder.check("analytics")',
     '    def enqueue_bulk_report(self, report_name: str) -> dict:\n'
     '        self.capacity.shedder.check("critical")',
     ["test_capacity_shedding.py"]),
    ("M35-unknown-lab-code-accepted", "emr_platform/models.py",
     "        if self.code not in LAB_UNITS:",
     "        if False:",
     ["test_ingestion.py"]),
    ("M36-ingestion-capacity-inflated", "emr_platform/config.py",
     "    ingestion_queue_capacity: int = 200",
     "    ingestion_queue_capacity: int = 100000",
     ["test_ingestion.py"]),
    ("M37-existing-keys-lookup-empty", "emr_platform/store.py",
     '        return {row["idempotency_key"] for row in rows}',
     "        return set()",
     ["test_ingestion.py"]),
    ("M38-summary-critical-count-zeroed", "emr_platform/service.py",
     '            "critical_lab_count": len(critical_labs),',
     '            "critical_lab_count": 0,',
     ["test_cache.py"]),
]


def run_mutant(mutant, solved_base: Path) -> dict:
    mid, rel_path, old, new, patterns = mutant
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "repo"
        shutil.copytree(solved_base, work, ignore=IGNORE)
        target = work / rel_path
        text = target.read_text(encoding="utf-8")
        if old not in text:
            return {"id": mid, "file": rel_path, "status": "ERROR",
                    "detail": "pattern not found"}
        target.write_text(text.replace(old, new, 1), encoding="utf-8")
        killed = False
        for pattern in patterns:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover",
                 "-s", "tests", "-p", pattern],
                cwd=work, capture_output=True, text=True, timeout=300)
            if proc.returncode != 0:
                killed = True
                break
        return {"id": mid, "file": rel_path,
                "status": "KILLED" if killed else "SURVIVED",
                "tests": patterns}


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        solved_base = Path(tmp) / "solved"
        shutil.copytree(ROOT, solved_base, ignore=IGNORE)
        proc = subprocess.run(
            [sys.executable, "solution/apply_patch.py",
             "solution/reference.patch"],
            cwd=solved_base, capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            print(json.dumps({"ok": False, "error": "reference patch failed",
                              "detail": proc.stderr[-500:]}))
            return 1
        results = [run_mutant(mutant, solved_base) for mutant in MUTANTS]
    killed = sum(1 for r in results if r["status"] == "KILLED")
    total = len(results)
    rate = round(killed / total, 4) if total else 0.0
    report = {
        "ok": rate >= 0.90,
        "mutants_total": total,
        "mutants_killed": killed,
        "kill_rate": rate,
        "results": results,
    }
    (ROOT / "audit" / "mutation_results.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        "# Mutation Report",
        "",
        f"Mutants: {total}  Killed: {killed}  Kill rate: {rate:.1%}",
        "",
        "| Mutant | File | Status |",
        "| --- | --- | --- |",
    ]
    for result in results:
        lines.append(f"| {result['id']} | {result['file']} | "
                     f"{result['status']} |")
    lines.append("")
    (ROOT / "audit" / "mutation_report.md").write_text(
        "\n".join(lines), encoding="utf-8")
    print(json.dumps({k: report[k] for k in
                      ("ok", "mutants_total", "mutants_killed", "kill_rate")},
                     indent=2, sort_keys=True))
    survivors = [r["id"] for r in results if r["status"] != "KILLED"]
    if survivors:
        print("survivors:", ", ".join(survivors))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
