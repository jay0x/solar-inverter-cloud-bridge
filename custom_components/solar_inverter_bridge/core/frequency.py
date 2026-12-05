"""Time-weighted AC frequency classification from successful telemetry only."""
from collections import deque
import math

WINDOW_SECONDS = 60
WARMUP_SECONDS = 30
MAX_GAP_SECONDS = 20
MIN_SAMPLES = 6
LOWER_HZ, UPPER_HZ = 49.7, 50.3
UNSTABLE_FRACTION = .20
NO_INPUT_VOLTS = 0
STATES = ["stable", "unstable", "no_input", "collecting"]

DESCRIPTOR = {"key": "grid_frequency_stability", "name": "Grid frequency stability",
              "unit": None, "device_class": "enum", "state_class": None, "options": STATES}


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class FrequencyStability:
    def __init__(self):
        self.samples = deque(maxlen=256)
        self.last = None
        self.mode = None

    def observe(self, values, stamp):
        if self.last is not None and stamp <= self.last:
            return  # Notifications and duplicate snapshots are not new observations.
        if self.last is not None and stamp - self.last > MAX_GAP_SECONDS:
            self.samples.clear()
        self.last = stamp
        voltage = values.get("grid_voltage", {}).get("value")
        frequency = values.get("grid_frequency", {}).get("value")
        if not finite(voltage) or voltage < 0:
            self.mode = None
        elif voltage <= NO_INPUT_VOLTS:
            self.mode = "no_input"
        elif not finite(frequency) or frequency <= 0:
            self.mode = None
        else:
            self.mode = "measuring"
        if self.mode != "measuring":
            self.samples.clear()
            return
        self.samples.append((stamp, frequency))
        # Retain the one observation immediately preceding the window boundary.
        while len(self.samples) > 2 and self.samples[1][0] <= stamp - WINDOW_SECONDS:
            self.samples.popleft()

    def view(self, now):
        attributes = {"window_seconds": WINDOW_SECONDS, "warmup_seconds": WARMUP_SECONDS,
                      "lower_hz": LOWER_HZ, "upper_hz": UPPER_HZ, "unstable_percent": 20,
                      "max_gap_seconds": MAX_GAP_SECONDS, "minimum_samples": MIN_SAMPLES,
                      "no_input_volts": NO_INPUT_VOLTS}
        if self.last is None or now - self.last > MAX_GAP_SECONDS or now < self.last or self.mode is None:
            return {"available": False, "state": None, "attributes": attributes}
        if self.mode == "no_input":
            return {"available": True, "state": "no_input", "attributes": attributes}
        samples = list(self.samples)
        cutoff = self.last - WINDOW_SECONDS
        intervals = [(right[0] - max(left[0], cutoff), left[1])
                     for left, right in zip(samples, samples[1:]) if right[0] > cutoff]
        duration = sum(seconds for seconds, _ in intervals)
        outside = sum(seconds for seconds, value in intervals if value < LOWER_HZ or value > UPPER_HZ)
        fraction = outside / duration if duration else 0
        attributes.update(sample_count=len(samples), observed_seconds=round(duration, 2),
                          outside_seconds=round(outside, 2), outside_percent=round(100 * fraction, 2))
        if duration:
            mean = sum(seconds * value for seconds, value in intervals) / duration
            attributes.update(mean_hz=round(mean, 3), min_hz=min(v for _, v in intervals),
                              max_hz=max(v for _, v in intervals),
                              standard_deviation_hz=round(math.sqrt(sum(
                                  seconds * (value - mean)**2 for seconds, value in intervals) / duration), 3))
        state = ("collecting" if duration < WARMUP_SECONDS or len(samples) < MIN_SAMPLES
                 else "unstable" if fraction >= UNSTABLE_FRACTION - 1e-12 else "stable")
        return {"available": True, "state": state, "attributes": attributes}
