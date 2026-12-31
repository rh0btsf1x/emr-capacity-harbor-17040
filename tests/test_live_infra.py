"""Live infrastructure checks.

With REQUIRE_LIVE_INFRA=1 these talk to the real Postgres, Redis and HTTP
API and fail (never skip) when any of them is unreachable or unmigrated.
Offline they verify the embedded adapters and the compose contract.
"""
import json
import os
import unittest
import urllib.request
from pathlib import Path

from helpers import PATIENT, make_service
from emr_platform.config import Settings
from emr_platform.service import EmrService

ROOT = Path(__file__).resolve().parent.parent
LIVE = os.environ.get("REQUIRE_LIVE_INFRA") == "1"


class LiveInfraTests(unittest.TestCase):
    def test_compose_contract(self):
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("internal: true", compose)
        self.assertIn("postgres:16.4-alpine", compose)
        self.assertIn("redis:7.2-alpine", compose)
        self.assertIn("REQUIRE_LIVE_INFRA", compose)
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("python:3.12.7-slim-bookworm", dockerfile)
        for forbidden in ("COPY tests", "COPY solution", "COPY checkpoints",
                          "COPY audit", "COPY . "):
            self.assertNotIn(forbidden, dockerfile)

    def test_requirements_are_pinned_permissive(self):
        lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
        self.assertIn("pg8000==1.31.2", lock)
        self.assertIn("redis==5.2.1", lock)
        self.assertEqual(len([l for l in lock.splitlines() if l.strip()]), 2)

    def test_backend_matches_mode(self):
        if LIVE:
            service = EmrService(Settings.from_env())
            try:
                self.assertEqual(service.store.backend, "postgres")
                self.assertEqual(service.cache.stats()["backend"], "redis")
            finally:
                service.close()
        else:
            service = make_service()
            try:
                self.assertEqual(service.store.backend, "sqlite")
                self.assertEqual(service.cache.stats()["backend"], "memory")
                self.assertTrue(service.cache.backend.ping())
            finally:
                service.close()

    def test_database_indexes_and_query_plan(self):
        if LIVE:
            service = EmrService(Settings.from_env())
            try:
                service.migrate()
                definitions = " ".join(
                    service.store.index_definitions()).lower()
                self.assertIn("patient_id", definitions)
                self.assertIn("observed_at", definitions)
                plan = service.store.explain_timeline(PATIENT).lower()
                self.assertIn("index", plan,
                              f"timeline plan does not use an index: {plan}")
                rows = service.store.query(
                    "SELECT COUNT(*) AS n FROM lab_observations")
                self.assertGreater(int(rows[0]["n"]), 0)
            finally:
                service.close()
        else:
            service = make_service()
            try:
                service.migrate()
                definitions = " ".join(
                    service.store.index_definitions()).lower()
                self.assertIn("patient_id", definitions)
                self.assertIn("observed_at", definitions)
            finally:
                service.close()

    def test_cache_backend_round_trip(self):
        if LIVE:
            service = EmrService(Settings.from_env())
            try:
                service.cache.put(PATIENT, {"patient_id": PATIENT, "probe": 1})
                cached = service.cache.get_cached(PATIENT)
                self.assertEqual(cached["probe"], 1)
                stats = service.cache.stats()
                self.assertEqual(stats["backend"], "redis")
                self.assertGreaterEqual(stats["keys"], 1)
                service.cache.invalidate(PATIENT)
                self.assertIsNone(service.cache.get_cached(PATIENT))
            finally:
                service.close()
        else:
            service = make_service()
            try:
                service.cache.put(PATIENT, {"patient_id": PATIENT, "probe": 2})
                self.assertEqual(service.cache.get_cached(PATIENT)["probe"], 2)
                service.cache.invalidate(PATIENT)
                self.assertIsNone(service.cache.get_cached(PATIENT),
                                  "invalidation left a stale summary")
            finally:
                service.close()

    def test_http_api_live_or_offline_contract(self):
        if LIVE:
            base = os.environ.get("API_BASE_URL", "http://api:8765").rstrip("/")
            with urllib.request.urlopen(f"{base}/health", timeout=15) as resp:
                health = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(health["status"], "ok")
            self.assertEqual(health["backend"], "postgres")
            with urllib.request.urlopen(
                    f"{base}/patients/{PATIENT}/timeline?limit=5",
                    timeout=15) as resp:
                timeline = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(timeline["patient_id"], PATIENT)
            self.assertGreater(len(timeline["entries"]), 0)
        else:
            service = make_service()
            try:
                health = service.health()
                self.assertEqual(health["status"], "ok")
                timeline = service.get_timeline(PATIENT, limit=5)
                self.assertEqual(len(timeline["entries"]), 5)
            finally:
                service.close()


if __name__ == "__main__":
    unittest.main()
