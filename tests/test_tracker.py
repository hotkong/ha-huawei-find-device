"""Device tracker publish policy: only fixes that move forward in time."""

import unittest
from types import SimpleNamespace

from custom_components.huawei_find.device_tracker import HuaweiLocationTracker

DEVICE = {"id": "d1", "name": "Phone"}


def _runtime(result=None):
    return SimpleNamespace(
        entry=SimpleNamespace(entry_id="e1"),
        results={DEVICE["id"]: result} if result else {},
        refreshing=set(),
        devices={DEVICE["id"]: DEVICE},
    )


def _result(fix="2026-12-14T01:00:00+00:00", lat=18.2528, lng=109.5119, **over):
    result = {
        "status": "ok",
        "latitude": lat,
        "longitude": lng,
        "accuracy": 10,
        "fix_time": fix,
        "result_time": fix,
        "result_stale": False,
        "located_at": "2026-12-14T09:00:05+08:00",
    }
    result.update(over)
    return result


class TrackerPublishPolicyTests(unittest.TestCase):
    def _tracker(self, result):
        return HuaweiLocationTracker(_runtime(result), DEVICE)

    def test_first_result_is_published(self):
        tracker = self._tracker(_result())
        self.assertAlmostEqual(tracker.latitude, 18.2528)
        self.assertEqual(
            tracker.extra_state_attributes["fix_time"], "2026-12-14T01:00:00+00:00"
        )
        self.assertNotIn("refreshing", tracker.extra_state_attributes)

    def test_same_fix_time_is_ignored(self):
        tracker = self._tracker(_result())
        # A refresh-start write still carries the previous result.
        applied = tracker._apply_result(_result(lat=18.99))
        self.assertFalse(applied)
        self.assertAlmostEqual(tracker.latitude, 18.2528)

    def test_newer_fix_time_is_published(self):
        tracker = self._tracker(_result())
        applied = tracker._apply_result(
            _result(fix="2026-12-14T01:15:00+00:00", lat=18.2529)
        )
        self.assertTrue(applied)
        self.assertAlmostEqual(tracker.latitude, 18.2529)

    def test_older_fix_time_is_ignored(self):
        tracker = self._tracker(_result(fix="2026-12-14T01:15:00+00:00"))
        applied = tracker._apply_result(
            _result(fix="2026-12-14T01:00:00+00:00", lat=18.10)
        )
        self.assertFalse(applied)
        self.assertAlmostEqual(tracker.latitude, 18.2528)

    def test_failed_refresh_keeps_the_previous_position(self):
        tracker = self._tracker(_result())
        applied = tracker._apply_result(
            _result(status="error", lat=18.10, last_error="Not online")
        )
        self.assertFalse(applied)
        self.assertAlmostEqual(tracker.latitude, 18.2528)

    def test_stale_bootstrap_is_published_once(self):
        stale = _result(fix="2026-12-10T05:44:10+00:00", result_stale=True)
        tracker = self._tracker(stale)
        self.assertTrue(tracker.extra_state_attributes["result_stale"])
        self.assertFalse(tracker._apply_result(stale))

    def test_results_without_timestamps_publish_on_real_moves_only(self):
        no_time = _result(fix=None)
        no_time.pop("fix_time")
        no_time.pop("result_time")
        tracker = self._tracker(no_time)
        same = dict(no_time)
        self.assertFalse(tracker._apply_result(same))
        moved = dict(no_time, latitude=18.50)
        self.assertTrue(tracker._apply_result(moved))
        self.assertAlmostEqual(tracker.latitude, 18.50)
