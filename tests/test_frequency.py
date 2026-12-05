"""Time-based classification: boundaries, sampling cadence, outages and gaps."""
import unittest

from custom_components.solar_inverter_bridge.core.frequency import FrequencyStability


def observe(tracker, stamp, frequency=50, voltage=230):
    tracker.observe({"grid_frequency": {"value": frequency}, "grid_voltage": {"value": voltage}}, stamp)


class FrequencyTests(unittest.TestCase):
    def test_exact_twenty_percent_and_rolling_recovery(self):
        tracker = FrequencyStability()
        for stamp in range(0, 61, 2):
            observe(tracker, stamp, 50.31 if stamp < 12 else 50)
        view = tracker.view(60)
        self.assertEqual(view["state"], "unstable")
        self.assertEqual(view["attributes"]["outside_percent"], 20)
        observe(tracker, 62)
        self.assertEqual(tracker.view(62)["state"], "stable")
        self.assertAlmostEqual(tracker.view(62)["attributes"]["outside_seconds"], 10)

    def test_weighted_time_not_sample_count_and_inclusive_range(self):
        tracker = FrequencyStability()
        for stamp in list(range(5)) + list(range(5, 61, 5)):
            observe(tracker, stamp, 49.6 if stamp < 4 else (49.7 if stamp % 2 else 50.3))
        view = tracker.view(60)
        self.assertEqual(view["state"], "stable")
        self.assertEqual(view["attributes"]["outside_seconds"], 4)
        self.assertAlmostEqual(view["attributes"]["outside_percent"], 6.67)

    def test_warmup_unchanged_values_and_duplicate_notifications(self):
        tracker = FrequencyStability()
        for stamp in range(0, 30, 5):
            observe(tracker, stamp)
            observe(tracker, stamp)
        self.assertEqual(tracker.view(29)["state"], "collecting")
        observe(tracker, 30)
        self.assertEqual(tracker.view(30)["state"], "stable")
        self.assertEqual(tracker.view(30)["attributes"]["sample_count"], 7)
        self.assertEqual(tracker.view(40)["attributes"]["observed_seconds"], 30)
        self.assertFalse(tracker.view(51)["available"])
        observe(tracker, 52)
        self.assertEqual(tracker.view(52)["state"], "collecting")
        self.assertEqual(tracker.view(52)["attributes"]["observed_seconds"], 0)

    def test_outage_and_invalid_data_reset_window(self):
        tracker = FrequencyStability()
        for stamp in range(0, 61, 5):
            observe(tracker, stamp, 52)
        self.assertEqual(tracker.view(60)["state"], "unstable")
        observe(tracker, 65, 0, 0)
        self.assertEqual(tracker.view(65)["state"], "no_input")
        observe(tracker, 70, 0, 230)
        self.assertFalse(tracker.view(70)["available"])
        observe(tracker, 75)
        self.assertEqual(tracker.view(75)["state"], "collecting")
        for stamp, value in ((80, None), (85, float("nan")), (90, float("inf"))):
            observe(tracker, stamp, value)
            self.assertFalse(tracker.view(stamp)["available"])
        observe(tracker, 95, 50, None)
        self.assertFalse(tracker.view(95)["available"])
