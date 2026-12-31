import unittest

from helpers import PATIENT, make_service


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.service = make_service()

    def tearDown(self):
        self.service.close()

    def test_census_query_count_constant(self):
        before = self.service.metrics.counter("db_queries")
        report = self.service.analytics.ward_census()
        used = self.service.metrics.counter("db_queries") - before
        self.assertEqual(len(report["wards"]), 3)
        self.assertLessEqual(used, 3, f"census used {used} queries")

    def test_lab_volume_query_count_constant(self):
        before = self.service.metrics.counter("db_queries")
        report = self.service.analytics.lab_volume_by_code()
        used = self.service.metrics.counter("db_queries") - before
        self.assertGreater(report["total_labs"], 0)
        self.assertLessEqual(used, 2, f"lab volume used {used} queries")

    def test_lab_volume_matches_store(self):
        report = self.service.analytics.lab_volume_by_code()
        self.assertEqual(report["total_labs"],
                         self.service.store.count("lab_observations"))
        for code, stats in report["by_code"].items():
            expected = self.service.store.count(
                "lab_observations", "code = ?", (code,))
            self.assertEqual(stats["count"], expected)

    def test_census_totals_match_beds(self):
        report = self.service.analytics.ward_census()
        self.assertEqual(report["total_capacity"], 24 + 18 + 30)
        for ward in report["wards"]:
            self.assertEqual(ward["beds_occupied"] + ward["beds_free"],
                             ward["capacity"])

    def test_length_of_stay_report(self):
        report = self.service.analytics.length_of_stay()
        self.assertTrue(report["by_ward"])
        for stats in report["by_ward"].values():
            self.assertGreater(stats["mean_hours"], 0)
            self.assertGreaterEqual(stats["max_hours"], stats["mean_hours"])

    def test_full_report_shape(self):
        report = self.service.analytics_report("full")
        self.assertEqual(sorted(report.keys()),
                         ["census", "lab_volume", "length_of_stay"])

    def test_health_and_metrics(self):
        health = self.service.health()
        self.assertEqual(health["status"], "ok")
        self.assertGreater(health["patients"], 0)
        self.service.get_summary(PATIENT)
        snapshot = self.service.metrics_snapshot()
        self.assertIn("counters", snapshot)
        self.assertIn("queue_depth_by_kind", snapshot)


if __name__ == "__main__":
    unittest.main()
