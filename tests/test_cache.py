import threading
import unittest

from helpers import PATIENT, critical_lab, lab_payload, make_service


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.service = make_service(summary_compute_delay_seconds=0.05)
        self.encounter_id = self.service.store.encounters_for_patient(PATIENT)[0]["id"]

    def tearDown(self):
        self.service.close()

    def test_concurrent_cold_reads_recompute_once(self):
        barrier = threading.Barrier(16)
        results, errors = [], []

        def reader():
            try:
                barrier.wait(timeout=10)
                results.append(self.service.get_summary(PATIENT))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=reader) for _ in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 16)
        recomputations = self.service.metrics.counter("cache_recomputations")
        self.assertEqual(recomputations, 1,
                         f"stampede: {recomputations} recomputations")

    def test_summary_cached_second_read(self):
        first = self.service.get_summary(PATIENT)
        second = self.service.get_summary(PATIENT)
        self.assertEqual(first, second)
        self.assertGreaterEqual(self.service.metrics.counter("cache_hits"), 1)

    def test_summary_reflects_new_lab_batch(self):
        before = self.service.get_summary(PATIENT)
        batch = [lab_payload(PATIENT, self.encounter_id, i, prefix="fresh")
                 for i in range(7)]
        self.service.ingest_labs(batch)
        after = self.service.get_summary(PATIENT)
        self.assertEqual(after["lab_count"], before["lab_count"] + 7)

    def test_summary_reflects_critical_alert(self):
        before = self.service.get_summary(PATIENT)
        self.service.ingest_labs(
            [critical_lab(PATIENT, self.encounter_id, 1, prefix="freshcrit")])
        after = self.service.get_summary(PATIENT)
        self.assertEqual(after["critical_lab_count"],
                         before["critical_lab_count"] + 1)
        self.assertEqual(after["unacknowledged_critical_alerts"],
                         before["unacknowledged_critical_alerts"] + 1)

    def test_summary_reflects_new_order(self):
        before = self.service.get_summary(PATIENT)
        self.service.place_order({
            "id": "t-order-1", "patient_id": PATIENT,
            "encounter_id": self.encounter_id, "drug_code": "CEFTRIAXONE",
            "dose_mg": 1000, "ordered_at": 1999999000,
            "idempotency_key": "t-order-1",
        })
        after = self.service.get_summary(PATIENT)
        self.assertEqual(after["active_order_count"],
                         before["active_order_count"] + 1)
        self.assertIn("CEFTRIAXONE", after["active_drugs"])

    def test_different_patients_compute_independently(self):
        one = self.service.get_summary("SYN-P-0002")
        two = self.service.get_summary("SYN-P-0003")
        self.assertEqual(one["patient_id"], "SYN-P-0002")
        self.assertEqual(two["patient_id"], "SYN-P-0003")
        self.assertEqual(self.service.metrics.counter("cache_recomputations"), 2)

    def test_refresh_summary_write_through(self):
        self.service.get_summary(PATIENT)
        refreshed = self.service.refresh_summary(PATIENT)
        cached = self.service.get_summary(PATIENT)
        self.assertEqual(refreshed["lab_count"], cached["lab_count"])


if __name__ == "__main__":
    unittest.main()
