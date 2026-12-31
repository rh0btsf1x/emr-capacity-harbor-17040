import unittest

from helpers import PATIENT, make_service
from emr_platform.cds import CdsEngine
from emr_platform.models import LabObservation, MedicationOrder
from emr_platform.synthetic import BASE_TS


class CdsTests(unittest.TestCase):
    def setUp(self):
        self.service = make_service()
        self.encounter_id = self.service.store.encounters_for_patient(PATIENT)[0]["id"]

    def tearDown(self):
        self.service.close()

    def _lab(self, code, value):
        return LabObservation(id="cds-lab", patient_id=PATIENT,
                              encounter_id=self.encounter_id, code=code,
                              value=value, unit="u", observed_at=BASE_TS,
                              idempotency_key="cds-lab")

    def test_critical_high_detected(self):
        self.assertIsNotNone(self.service.cds.evaluate_lab(self._lab("K", 6.5)))

    def test_critical_low_detected(self):
        self.assertIsNotNone(self.service.cds.evaluate_lab(self._lab("K", 2.5)))

    def test_normal_value_no_alert(self):
        self.assertIsNone(self.service.cds.evaluate_lab(self._lab("K", 4.4)))

    def test_boundary_value_not_critical(self):
        self.assertIsNone(self.service.cds.evaluate_lab(self._lab("K", 6.0)))

    def test_drug_interaction_alert(self):
        self.service.place_order({
            "id": "cds-o1", "patient_id": PATIENT,
            "encounter_id": self.encounter_id, "drug_code": "WARFARIN",
            "dose_mg": 5, "ordered_at": BASE_TS + 1000,
            "idempotency_key": "cds-o1"})
        result = self.service.place_order({
            "id": "cds-o2", "patient_id": PATIENT,
            "encounter_id": self.encounter_id, "drug_code": "HEPARIN",
            "dose_mg": 5000, "ordered_at": BASE_TS + 2000,
            "idempotency_key": "cds-o2"})
        severities = [a["severity"] for a in result["interaction_alerts"]]
        self.assertIn("critical", severities)

    def test_no_interaction_for_safe_pair(self):
        active = [{"drug_code": "CEFTRIAXONE", "status": "active"}]
        order = MedicationOrder(id="cds-o3", patient_id=PATIENT,
                                encounter_id=self.encounter_id,
                                drug_code="FUROSEMIDE", dose_mg=40,
                                ordered_at=BASE_TS, idempotency_key="cds-o3")
        self.assertEqual(self.service.cds.check_interactions(active, order), [])

    def test_severity_rank_ordering(self):
        self.assertGreater(CdsEngine.severity_rank("critical"),
                           CdsEngine.severity_rank("high"))
        self.assertGreater(CdsEngine.severity_rank("medium"),
                           CdsEngine.severity_rank("low"))


class QueuePriorityTests(unittest.TestCase):
    def setUp(self):
        self.service = make_service()

    def tearDown(self):
        self.service.close()

    def test_critical_jumps_bulk_queue(self):
        for index in range(50):
            self.service.enqueue_bulk_report(f"report-{index}")
        self.service.raise_critical_alert(PATIENT, "K critical", BASE_TS + 9000)
        first = self.service.process_work(max_items=1)["processed"][0]
        self.assertEqual(first["kind"], "critical_alert")

    def test_priority_order_all_classes(self):
        queue = self.service.work_queue
        queue.enqueue("bulk_report", {"n": "bulk"})
        queue.enqueue("admission", {"n": "normal"})
        queue.enqueue("drug_interaction", {"n": "high"})
        queue.enqueue("critical_alert", {"n": "critical"})
        processed = self.service.process_work()["processed"]
        self.assertEqual([p["kind"] for p in processed],
                         ["critical_alert", "drug_interaction",
                          "admission", "bulk_report"])

    def test_fifo_within_priority_class(self):
        queue = self.service.work_queue
        for index in range(5):
            queue.enqueue("critical_alert", {"n": index})
        processed = self.service.process_work()["processed"]
        self.assertEqual([p["payload"]["n"] for p in processed], [0, 1, 2, 3, 4])

    def test_critical_position_within_sla_under_load(self):
        for index in range(200):
            self.service.enqueue_bulk_report(f"bulk-{index}")
        self.service.raise_critical_alert(PATIENT, "troponin critical",
                                          BASE_TS + 9500)
        processed = self.service.process_work(max_items=3)["processed"]
        kinds = [p["kind"] for p in processed]
        self.assertIn("critical_alert", kinds)
        self.assertEqual(kinds[0], "critical_alert")

    def test_queue_depth_by_kind(self):
        self.service.enqueue_bulk_report("a")
        self.service.enqueue_bulk_report("b")
        self.service.raise_critical_alert(PATIENT, "x", BASE_TS + 9600)
        depth = self.service.work_queue.depth_by_kind()
        self.assertEqual(depth["bulk_report"], 2)
        self.assertEqual(depth["critical_alert"], 1)


if __name__ == "__main__":
    unittest.main()
