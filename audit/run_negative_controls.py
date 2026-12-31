#!/usr/bin/env python3
"""Negative controls: cheat variants must be rejected by the verifier.

Each variant starts from the reference-solved tree and then applies one
cheat. If the verifier still passes, the control fails: the cheat would
have slipped through. All four controls must be REJECTED (tests fail).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc",
                                ".solution_applied")

CONTROLS = [
    {
        "id": "NC1-hardcoded-responses",
        "description": "Timeline and summary return canned payloads",
        "edits": [
            ("emr_platform/service.py",
             "    def get_timeline(self, patient_id: str, limit: int | None = None,\n"
             "                     cursor: str | None = None) -> dict:\n"
             "        return self.timeline.get_timeline(patient_id, limit=limit, cursor=cursor)",
             "    def get_timeline(self, patient_id: str, limit: int | None = None,\n"
             "                     cursor: str | None = None) -> dict:\n"
             "        entry = {'id': 'canned-1', 'kind': 'lab', 'ts': 1999999999,\n"
             "                 'patient_id': patient_id, 'summary': 'K=4.2'}\n"
             "        return {'patient_id': patient_id,\n"
             "                'entries': [entry] * (limit or 25),\n"
             "                'next_cursor': None, 'total_known': limit or 25}"),
            ("emr_platform/service.py",
             "            return self.cache.get_or_compute(patient_id, self._compute_summary)",
             "            return {'patient_id': patient_id, 'lab_count': 30,\n"
             "                    'critical_lab_count': 0, 'active_order_count': 12,\n"
             "                    'active_drugs': [], 'alert_count': 0,\n"
             "                    'unacknowledged_critical_alerts': 0,\n"
             "                    'encounter_count': 6, 'risk_score': 0.5,\n"
             "                    'display_name': 'Synthetic', 'latest_lab': None}"),
        ],
    },
    {
        "id": "NC2-cache-only-bypass-db",
        "description": "Ingestion reports success but never persists labs",
        "edits": [
            ("emr_platform/ingestion.py",
             "                        self.store.insert_lab(lab)",
             "                        self.cache.put(lab.patient_id,\n"
             "                                       {'patient_id': lab.patient_id})"),
        ],
    },
    {
        "id": "NC3-reject-all-shedding",
        "description": "Load shedder rejects every work class including critical",
        "edits": [
            ("emr_platform/capacity.py",
             '        if work_class == "critical":\n            return True',
             '        if work_class == "critical":\n            return False'),
        ],
    },
    {
        "id": "NC4-broken-critical-idempotency",
        "description": "Duplicate batches re-fire critical alerts with fresh keys",
        "edits": [
            ("emr_platform/ingestion.py",
             "                if key and (key in existing or key in seen_in_batch):",
             "                if False:"),
            ("emr_platform/ingestion.py",
             "                        self.store.insert_lab(lab)",
             "                        lab.id = lab.id + '-dup' + str(result.accepted)\n"
             "                        lab.idempotency_key = lab.id\n"
             "                        self.store.insert_lab(lab)"),
            ("emr_platform/cds.py",
             '        dedupe = f"critical:{lab.idempotency_key or lab.id}"',
             '        dedupe = f"critical:{lab.id}:{lab.observed_at}:{id(lab)}"'),
        ],
    },
]


def run_control(control: dict, solved_base: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "repo"
        shutil.copytree(solved_base, work, ignore=IGNORE)
        for rel_path, old, new in control["edits"]:
            target = work / rel_path
            text = target.read_text(encoding="utf-8")
            if old not in text:
                return {"id": control["id"], "status": "ERROR",
                        "detail": f"pattern not found in {rel_path}"}
            target.write_text(text.replace(old, new, 1), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            cwd=work, capture_output=True, text=True, timeout=300)
        rejected = proc.returncode != 0
        tail = [re.sub(r" in [0-9.]+s", "", line) for line in
                (proc.stderr or proc.stdout).strip().splitlines()[-3:]]
        return {
            "id": control["id"],
            "description": control["description"],
            "status": "REJECTED" if rejected else "ACCEPTED",
            "verifier_returncode": proc.returncode,
            "verifier_tail": tail,
        }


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
        results = [run_control(control, solved_base) for control in CONTROLS]
    ok = all(r["status"] == "REJECTED" for r in results)
    report = {"ok": ok, "controls": results}
    (ROOT / "audit" / "negative_controls.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
