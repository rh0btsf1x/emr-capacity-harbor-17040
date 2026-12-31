import unittest

from helpers import PATIENT, make_service
from emr_platform.errors import BackpressureError, CapacityError, LoadShedError
from emr_platform.synthetic import BASE_TS


class CapacityTests(unittest.TestCase):
    def setUp(self):
        self.service = make_service()

    def tearDown(self):
        self.service.close()

    def test_admit_occupies_bed(self):
        before = self.service.capacity.ward_status("WARD-A")
        result = self.service.admit(PATIENT, "WARD-A", BASE_TS + 1000)
        after = self.service.capacity.ward_status("WARD-A")
        self.assertEqual(result["status"], "admitted")
        self.assertEqual(after["beds_occupied"], before["beds_occupied"] + 1)
        self.assertEqual(after["beds_free"], before["beds_free"] - 1)

    def test_discharge_frees_bed(self):
        self.service.admit(PATIENT, "WARD-B", BASE_TS + 1000)
        mid = self.service.capacity.ward_status("WARD-B")
        self.service.discharge(PATIENT)
        after = self.service.capacity.ward_status("WARD-B")
        self.assertEqual(after["beds_occupied"], mid["beds_occupied"] - 1)

    def test_admission_rate_limited(self):
        patients = [f"SYN-P-{i:04d}" for i in range(1, 9)]
        accepted, rejected = 0, 0
        for patient_id in patients:
            try:
                self.service.admit(patient_id, "WARD-ED", BASE_TS + 2000)
                accepted += 1
            except BackpressureError:
                rejected += 1
        limit = self.service.settings.admission_rate_per_minute
        self.assertLessEqual(accepted, limit)
        self.assertGreater(rejected, 0)

    def test_urgent_admission_bypasses_rate_limit(self):
        for index in range(1, 7):
            try:
                self.service.admit(f"SYN-P-{index:04d}", "WARD-ED", BASE_TS + 3000)
            except BackpressureError:
                pass
        result = self.service.admit("SYN-P-0008", "WARD-ED", BASE_TS + 3001,
                                     urgent=True)
        self.assertEqual(result["status"], "admitted")

    def test_full_ward_rejects(self):
        ward = self.service.capacity.ward_status("WARD-B")
        free = ward["beds_free"]
        # Fill via direct bed updates to isolate capacity from rate limiting.
        beds = self.service.store.query(
            "SELECT id FROM beds WHERE ward_id = 'WARD-B' AND occupied_by IS NULL")
        with self.service.store.transaction():
            for bed in beds:
                self.service.store.execute(
                    "UPDATE beds SET occupied_by = 'SYN-P-0002' WHERE id = ?",
                    (bed["id"],))
        self.assertEqual(free, len(beds))
        with self.assertRaises(CapacityError):
            self.service.admit(PATIENT, "WARD-B", BASE_TS + 4000, urgent=True)


class LoadSheddingTests(unittest.TestCase):
    def setUp(self):
        self.service = make_service()

    def tearDown(self):
        self.service.close()

    def test_analytics_shed_under_overload(self):
        self.service.set_simulated_load(90)
        with self.assertRaises(LoadShedError):
            self.service.analytics_report("census")

    def test_bulk_report_shed_under_overload(self):
        self.service.set_simulated_load(90)
        with self.assertRaises(LoadShedError):
            self.service.enqueue_bulk_report("census")

    def test_critical_alert_preserved_under_overload(self):
        self.service.set_simulated_load(500)
        result = self.service.raise_critical_alert(
            PATIENT, "critical under extreme load", BASE_TS + 5000)
        self.assertTrue(result["created"])
        alerts = self.service.store.alerts_for_patient(PATIENT)
        self.assertTrue(any(a["message"] == "critical under extreme load"
                            for a in alerts))

    def test_analytics_served_at_low_load(self):
        self.service.set_simulated_load(0)
        report = self.service.analytics_report("census")
        self.assertIn("wards", report)

    def test_shedder_decisions_by_class(self):
        shedder = self.service.capacity.shedder
        self.assertTrue(shedder.decide("critical", load=10000))
        self.assertFalse(shedder.decide("analytics", load=10000))
        self.assertTrue(shedder.decide("analytics", load=0))
        self.assertFalse(shedder.decide("normal", load=10000))
        self.assertTrue(shedder.decide("normal", load=50))


if __name__ == "__main__":
    unittest.main()
