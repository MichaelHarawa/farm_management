from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.poultry.models import Batch, BatchWeightSample
from apps.poultry.services.growth import get_target_weight_g


@override_settings(MOBILE_SYNC_CAPTURE=False)
class GrowthTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="growth-manager")
        user.roles.add(Role.objects.get(slug="farm_manager"))
        self.when = timezone.now()
        self.batch = Batch.objects.create(
            quantity=100, entry_date=self.when - timedelta(days=18),
            expected_maturity_date=self.when + timedelta(days=24), created_by=user, status="active",
        )
        self.client = APIClient()
        self.client.force_authenticate(user)
        self.url = f"/api/v1/poultry-management/{self.batch.pk}/weight_samples"

    def post(self, **data):
        return self.client.post(self.url, {
            "reported_by_name": "Worker", "sampled_at": self.when.isoformat(), **data,
        }, format="json")

    def record(self, **data):
        response = self.post(**data)
        self.assertEqual(response.status_code, 201, response.data)
        return self.client.get(self.url).data["latest_status"]

    def test_target_average_does_not_hide_extremes_in_history_or_dashboard(self):
        # Illustrative ten readings, with the mean exactly on the Ross day-18 target.
        weights = [330, 765, 770, 780, 785, 795, 795, 800, 804, 1266]
        status = self.record(individual_weights_g=weights, age_in_days=999)
        self.assertEqual(status["age_in_days"], 18)
        self.assertEqual(status["sample_size"], 10)
        self.assertEqual(status["average_weight_g"], 789)
        self.assertEqual(status["deviation_percent"], 0)
        self.assertEqual(status["mean_severity"], "ok")
        self.assertEqual(status["severity"], "action")
        self.assertIn("Reweigh", status["recommended_actions"][0])
        self.assertEqual(status["spread"], {
            "min_g": 330, "max_g": 1266, "median_g": 790, "cv_percent": 28.01,
            "uniformity_percent": 80, "below_count": 1, "within_count": 8, "above_count": 1,
            "over_15_pct_below_target_count": 1, "severity": "action",
        })
        history = self.client.get(self.url).data
        self.assertEqual(history["samples"][0]["individual_weights_g"], weights)
        self.assertEqual(history["series"][0]["spread"], status["spread"])
        self.assertEqual(history["series"][0]["severity"], "action")
        dashboard = self.client.get("/api/v1/poultry-management/dashboard").data
        self.assertEqual(dashboard["batches"][0]["latest_growth"], status)
        self.assertTrue(any(a.get("tab") == "growth" and "Uneven" in a["message"] for a in dashboard["alerts"]))

    def test_average_and_range_does_not_invent_a_distribution(self):
        status = self.record(sample_size=10, average_weight_g=800, min_weight_g=330, max_weight_g=1266)
        self.assertEqual(status["severity"], "action")
        self.assertIsNone(status["spread"]["cv_percent"])
        self.assertIsNone(status["spread"]["within_count"])
        self.assertIsNone(status["spread"]["median_g"])
        self.assertIn("unknown", status["message"])

    def test_cv_and_endpoint_watch_and_action_thresholds_are_inclusive(self):
        for step, expected in [(0, "ok"), (100, "watch"), (120, "action")]:
            with self.subTest(step=step):
                status = self.record(individual_weights_g=[1000 - step, 1000, 1000 + step])
                self.assertEqual(status["spread"]["cv_percent"], step / 10)
                self.assertEqual(status["severity"], expected)
        for low, expected in [(801, "ok"), (800, "watch"), (700, "action")]:
            with self.subTest(low=low):
                status = self.record(sample_size=10, average_weight_g=1000, min_weight_g=low, max_weight_g=1050)
                self.assertEqual(status["severity"], expected)
                self.assertIsNone(status["spread"]["uniformity_percent"])

    def test_legacy_mean_and_single_reading_leave_uniformity_unknown(self):
        old = self.record(average_weight_g=789, sample_size=10)
        self.assertIsNone(old["spread"])
        self.assertIn("unknown", old["message"])
        latest = self.record(individual_weights_g=[330])
        self.assertEqual(latest["severity"], "urgent")
        self.assertIsNone(latest["spread"])
        self.assertGreater(latest["sample_id"], old["sample_id"])

    def test_low_average_retains_urgent_priority_even_with_spread_alert(self):
        status = self.record(individual_weights_g=[330, 600, 610, 620])
        self.assertEqual(status["severity"], "urgent")
        self.assertEqual(status["spread"]["severity"], "action")
        self.assertIn("below", status["message"])
        self.assertIn("Uneven", status["message"])

    def test_range_checks_work_without_target_and_even_for_one_outlier_in_100(self):
        self.batch.bird_type = "layers"
        self.batch.save()
        status = self.record(individual_weights_g=[600] + [1000] * 99)
        self.assertIsNone(status["target_weight_g"])
        self.assertIsNone(status["spread"]["over_15_pct_below_target_count"])
        self.assertLess(status["spread"]["cv_percent"], 10)
        self.assertEqual(status["severity"], "action")

    def test_uniformity_has_inclusive_boundaries_and_uses_unrounded_mean(self):
        status = self.record(individual_weights_g=[900, 1000, 1000, 1100])
        self.assertEqual(status["spread"]["uniformity_percent"], 100)
        self.assertEqual(status["severity"], "ok")
        status = self.record(individual_weights_g=[900, 1000, 1000, 1101])
        self.assertEqual(status["average_weight_g"], 1000)
        self.assertEqual(status["spread"]["within_count"], 2)
        self.assertEqual(status["severity"], "watch")
        status = self.record(individual_weights_g=[800, 801])
        self.assertEqual(status["average_weight_g"], 801)
        self.assertEqual(status["spread"]["median_g"], 800.5)

    def test_rejects_malformed_or_contradictory_measurements_before_save(self):
        for fields in [
            {}, {"average_weight_g": 500}, {"sample_size": 3}, {"individual_weights_g": []},
            {"individual_weights_g": [300, 0]}, {"individual_weights_g": [100, -1]},
            {"individual_weights_g": [1.5]}, {"individual_weights_g": [False]},
            {"individual_weights_g": [900] * 101},
            {"individual_weights_g": [500, 600], "sample_size": 1},
            {"individual_weights_g": [500, 600], "average_weight_g": 500},
            {"individual_weights_g": [500, 600], "min_weight_g": 450},
            {"sample_size": 4, "average_weight_g": 500, "max_weight_g": 800},
            {"sample_size": 3, "average_weight_g": 500, "min_weight_g": 490, "max_weight_g": 900},
            {"sample_size": 1, "average_weight_g": 500, "min_weight_g": 400, "max_weight_g": 600},
        ]:
            with self.subTest(fields=fields):
                self.assertEqual(self.post(**fields).status_code, 400)
        self.assertFalse(BatchWeightSample.objects.exists())

    def test_broiler_reference_weights_and_age_limits(self):
        for strain, expected in [("ross308", (44, 213, 533, 1012, 2998)), ("cobb500", (42, 202, 570, 1116, 3278))]:
            self.assertEqual(tuple(get_target_weight_g(day, strain) for day in (0, 7, 14, 21, 42)), expected)
            self.assertIsNone(get_target_weight_g(43, strain))
            self.assertIsNone(get_target_weight_g(-1, strain))
        self.assertIsNone(get_target_weight_g(18, "n/a"))
