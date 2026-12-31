import json
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from helpers import PATIENT, make_service
from emr_platform.api_server import start_server
from emr_platform.synthetic import BASE_TS

ROOT = Path(__file__).resolve().parent.parent


def http(method, url, body=None, headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = make_service()
        cls.server = start_server(cls.service, "127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.service.close()

    def test_health_endpoint(self):
        status, body = http("GET", f"{self.base}/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")

    def test_timeline_endpoint(self):
        status, body = http("GET", f"{self.base}/patients/{PATIENT}/timeline?limit=5")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["entries"]), 5)

    def test_summary_endpoint(self):
        status, body = http("GET", f"{self.base}/patients/{PATIENT}/summary")
        self.assertEqual(status, 200)
        self.assertEqual(body["patient_id"], PATIENT)

    def test_unknown_patient_404(self):
        status, body = http("GET", f"{self.base}/patients/SYN-P-9999/summary")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"], "not_found")

    def test_analytics_shed_but_critical_accepted_over_http(self):
        status, body = http("GET", f"{self.base}/analytics?report=census",
                            headers={"X-Simulated-Load": "90"})
        self.assertEqual(status, 429)
        self.assertEqual(body["error"], "load_shed")
        status, body = http("POST", f"{self.base}/alerts/critical", {
            "patient_id": PATIENT, "message": "http critical",
            "created_at": BASE_TS + 7777,
        }, headers={"X-Simulated-Load": "90"})
        self.assertEqual(status, 201)
        self.assertTrue(body["created"])
        http("GET", f"{self.base}/health", headers={"X-Simulated-Load": "0"})

    def test_lab_batch_over_http(self):
        encounter_id = self.service.store.encounters_for_patient(PATIENT)[0]["id"]
        status, body = http("POST", f"{self.base}/labs/batch", {"labs": [{
            "id": "http-lab-1", "patient_id": PATIENT,
            "encounter_id": encounter_id, "code": "K", "value": 6.8,
            "unit": "mmol/L", "observed_at": BASE_TS + 8888,
            "idempotency_key": "http-lab-1",
        }]})
        self.assertEqual(status, 201)
        self.assertEqual(body["accepted"], 1)
        self.assertEqual(body["alerts_created"], 1)


class CliTests(unittest.TestCase):
    def _run_cli(self, *args):
        proc = subprocess.run(
            [sys.executable, "-m", "emr_platform.cli", *args],
            cwd=ROOT, capture_output=True, text=True, timeout=60)
        return proc

    def test_cli_benchmark_sla_counters(self):
        proc = self._run_cli("benchmark")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertLessEqual(payload["timeline_queries"], 4)
        self.assertLessEqual(payload["ingest"]["commits_used"], 8)
        self.assertEqual(payload["first_processed_kinds"][0], "critical_alert")
        self.assertEqual(payload["analytics_under_load"], "load_shed")
        self.assertTrue(payload["critical_under_load_created"])

    def test_cli_wiring(self):
        proc = self._run_cli("wiring")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(len(payload["subsystems"]), 11)

    def test_cli_capacity(self):
        proc = self._run_cli("capacity")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)["wards"]), 3)


if __name__ == "__main__":
    unittest.main()
