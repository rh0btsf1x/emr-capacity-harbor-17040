import unittest

from helpers import PATIENT, add_long_history, make_service
from emr_platform.errors import NotFoundError, ValidationError


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.service = make_service()
        self.encounter_id = add_long_history(self.service)

    def tearDown(self):
        self.service.close()

    def test_timeline_query_count_is_constant(self):
        before = self.service.metrics.counter("db_queries")
        page = self.service.get_timeline(PATIENT, limit=25)
        used = self.service.metrics.counter("db_queries") - before
        self.assertEqual(len(page["entries"]), 25)
        self.assertLessEqual(used, 4, f"timeline used {used} queries (N+1?)")

    def test_timeline_newest_first(self):
        page = self.service.get_timeline(PATIENT, limit=50)
        stamps = [(e["ts"], e["id"]) for e in page["entries"]]
        self.assertEqual(stamps, sorted(stamps, reverse=True))

    def test_keyset_pagination_no_skip_no_repeat(self):
        seen, cursor, pages = [], None, 0
        while True:
            page = self.service.get_timeline(PATIENT, limit=17, cursor=cursor)
            seen.extend(e["id"] for e in page["entries"])
            cursor = page["next_cursor"]
            pages += 1
            if cursor is None or pages > 40:
                break
        self.assertEqual(len(seen), len(set(seen)), "duplicate entries across pages")
        total = (
            self.service.store.count("encounters", "patient_id = ?", (PATIENT,))
            + self.service.store.count("lab_observations", "patient_id = ?", (PATIENT,))
            + self.service.store.count("medication_orders", "patient_id = ?", (PATIENT,))
        )
        self.assertEqual(len(seen), total)

    def test_timeline_merges_all_kinds(self):
        page = self.service.get_timeline(PATIENT, limit=100)
        kinds = {e["kind"] for e in page["entries"]}
        self.assertEqual(kinds, {"encounter", "lab", "order"})

    def test_timeline_unknown_patient(self):
        with self.assertRaises(NotFoundError):
            self.service.get_timeline("SYN-P-9999")

    def test_timeline_invalid_cursor(self):
        with self.assertRaises(ValidationError):
            self.service.get_timeline(PATIENT, cursor="not-a-cursor!!")

    def test_timeline_limit_clamped(self):
        page = self.service.get_timeline(PATIENT, limit=10000)
        self.assertLessEqual(len(page["entries"]), 100)

    def test_timeline_reflects_new_lab_first(self):
        self.service.ingest_labs([{
            "id": "t-newest-lab", "patient_id": PATIENT,
            "encounter_id": self.encounter_id, "code": "GLU", "value": 111.0,
            "unit": "mg/dL", "observed_at": 1999999999,
            "idempotency_key": "t-newest-lab",
        }])
        page = self.service.get_timeline(PATIENT, limit=5)
        self.assertEqual(page["entries"][0]["id"], "t-newest-lab")

    def test_composite_indexes_exist_after_migrate(self):
        self.service.migrate()
        definitions = " ".join(self.service.store.index_definitions()).lower()
        self.assertIn("patient_id", definitions)
        self.assertTrue(
            "observed_at" in definitions and "admitted_at" in definitions
            and "ordered_at" in definitions,
            f"missing composite patient+time indexes: {definitions}",
        )


if __name__ == "__main__":
    unittest.main()
