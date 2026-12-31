import unittest

from helpers import PATIENT, critical_lab, lab_payload, make_service
from emr_platform.errors import ValidationError
from emr_platform.synthetic import SyntheticGenerator, BASE_TS


class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.service = make_service()
        self.encounter_id = self.service.store.encounters_for_patient(PATIENT)[0]["id"]

    def tearDown(self):
        self.service.close()

    def _batch(self, count, prefix):
        generator = SyntheticGenerator(7)
        return generator.lab_batch(PATIENT, self.encounter_id, count,
                                   BASE_TS + 500 * 86400, prefix)

    def test_batch_commit_count_is_batched(self):
        result = self.service.ingest_labs(self._batch(200, "commitbatch"))
        self.assertEqual(result["accepted"], 200)
        self.assertLessEqual(result["commits_used"], 8,
                             f"commit storm: {result['commits_used']} commits")

    def test_oversized_batch_is_bounded_and_deferred(self):
        result = self.service.ingest_labs(self._batch(350, "toobig"))
        capacity = self.service.settings.ingestion_queue_capacity
        self.assertLessEqual(result["accepted"], capacity)
        self.assertEqual(result["accepted"] + result["deferred"], 350)
        self.assertGreater(result["deferred"], 0)
        self.assertEqual(len(result["deferred_keys"]), result["deferred"])

    def test_deferred_labs_are_not_persisted(self):
        before = self.service.store.count("lab_observations")
        result = self.service.ingest_labs(self._batch(350, "defercheck"))
        after = self.service.store.count("lab_observations")
        self.assertEqual(after - before, result["accepted"])

    def test_idempotent_resubmit_no_duplicates(self):
        batch = self._batch(40, "idem")
        first = self.service.ingest_labs(batch)
        labs_after_first = self.service.store.count("lab_observations")
        second = self.service.ingest_labs(batch)
        self.assertEqual(first["accepted"], 40)
        self.assertEqual(second["accepted"], 0)
        self.assertEqual(second["duplicates"], 40)
        self.assertEqual(self.service.store.count("lab_observations"),
                         labs_after_first)

    def test_critical_alert_exactly_once_on_resubmit(self):
        batch = [critical_lab(PATIENT, self.encounter_id, i, prefix="critidem")
                 for i in range(3)]
        self.service.ingest_labs(batch)
        alerts_first = self.service.store.count(
            "alerts", "patient_id = ? AND kind = 'critical_value'", (PATIENT,))
        self.service.ingest_labs(batch)
        alerts_second = self.service.store.count(
            "alerts", "patient_id = ? AND kind = 'critical_value'", (PATIENT,))
        self.assertEqual(alerts_first, 3)
        self.assertEqual(alerts_second, 3)

    def test_critical_labs_create_alerts_and_queue_items(self):
        batch = [critical_lab(PATIENT, self.encounter_id, i, prefix="critq")
                 for i in range(4)]
        result = self.service.ingest_labs(batch)
        self.assertEqual(result["critical_labs"], 4)
        self.assertEqual(result["alerts_created"], 4)
        kinds = self.service.work_queue.depth_by_kind()
        self.assertEqual(kinds.get("critical_alert"), 4)

    def test_normal_labs_create_no_alerts(self):
        batch = [lab_payload(PATIENT, self.encounter_id, i, prefix="normal")
                 for i in range(10)]
        result = self.service.ingest_labs(batch)
        self.assertEqual(result["alerts_created"], 0)
        self.assertEqual(result["accepted"], 10)

    def test_invalid_lab_rejected(self):
        with self.assertRaises(ValidationError):
            self.service.ingest_labs([{
                "id": "bad-1", "patient_id": PATIENT,
                "encounter_id": self.encounter_id, "code": "NOPE",
                "value": 1.0, "observed_at": BASE_TS,
                "idempotency_key": "bad-1",
            }])

    def test_mixed_batch_counts(self):
        batch = [lab_payload(PATIENT, self.encounter_id, i, prefix="mixed")
                 for i in range(5)]
        batch += [critical_lab(PATIENT, self.encounter_id, i, prefix="mixedcrit")
                  for i in range(2)]
        result = self.service.ingest_labs(batch)
        self.assertEqual(result["accepted"], 7)
        self.assertEqual(result["critical_labs"], 2)
        self.assertEqual(result["deferred"], 0)


if __name__ == "__main__":
    unittest.main()
