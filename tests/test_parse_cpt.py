"""Wearable/earbud locate results (cptLocateInfoList) parsing tests."""

import json
import time
import unittest

from custom_components.huawei_find.api import _parse_locate_info, components_from_locate_result


def _payload(coords, battery="81", exe_result="0"):
    return {
        "locateInfo": "",
        "exeResult": exe_result,
        "executeTime": int(time.time() * 1000),
        "cptLocateInfoList": [
            {
                "cptList": "0",
                "batteryStatus": json.dumps({"percentage": battery}),
                "coordinateInfoList": coords,
            }
        ],
    }


def _earbud_payload():
    """Trimmed copy of a real FreeBuds Lipstick queryLocateResult (2026-11-19)."""
    coords = [
        json.dumps(
            {
                "accuracy": "16.6",
                "latitude": 18.2665054,
                "longitude": 109.5188577,
                "sysType": "2",
                "time": "1794200959231",
            }
        ),
        json.dumps(
            {
                "accuracy": "16.6",
                "latitude": 18.2623886,
                "longitude": 109.5077233,
                "sysType": "1",
                "time": "1794200959231",
            }
        ),
    ]
    return {
        "locateInfo": "",
        "exeResult": "900",
        "executeTime": 1794200959231,
        "cptLocateInfoList": [
            {
                "cptList": "0",
                "connectType": -1,
                "batteryStatus": "",
                "coordinateInfoList": [],
            },
            {
                "cptList": "1",
                "connectType": -1,
                "batteryStatus": json.dumps({"percentage": "57"}),
                "coordinateInfoList": coords,
            },
            {
                "cptList": "2",
                "connectType": -1,
                "batteryStatus": json.dumps({"percentage": "63"}),
                "coordinateInfoList": coords,
            },
        ],
    }


class CptParseTests(unittest.TestCase):
    def test_prefers_wgs84_entry(self):
        payload = _payload(
            [
                json.dumps({"latitude": 18.161487, "longitude": 109.507257, "sysType": "2", "accuracy": "17.2"}),
                json.dumps({"latitude": 18.1575733, "longitude": 109.4960412, "sysType": "1", "accuracy": "17.2"}),
            ]
        )
        result = _parse_locate_info(payload)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["latitude"], 18.1575733, places=5)
        self.assertAlmostEqual(result["longitude"], 109.4960412, places=5)
        self.assertEqual(result["coordinate_system"], "wgs84")
        self.assertEqual(result["battery"], 81)
        self.assertEqual(result["batteries"]["main"]["percentage"], 81)

    def test_converts_bd09_when_only_bd09(self):
        payload = _payload(
            [json.dumps({"latitude": 18.161487, "longitude": 109.507257, "sysType": "2"})]
        )
        result = _parse_locate_info(payload)
        self.assertIsNotNone(result)
        self.assertEqual(result["coordinate_system"], "bd09")
        self.assertAlmostEqual(result["latitude"], 18.1575733, places=3)
        self.assertAlmostEqual(result["longitude"], 109.4960412, places=3)

    def test_empty_payload(self):
        self.assertIsNone(_parse_locate_info({"locateInfo": ""}))
        self.assertIsNone(_parse_locate_info({}))


class EarbudBatteryTests(unittest.TestCase):
    def test_components_are_kept_separately(self):
        result = _parse_locate_info(_earbud_payload(), per_device_type="1")
        self.assertIsNotNone(result)
        batteries = result["batteries"]
        self.assertEqual(set(batteries), {"case", "left", "right"})
        self.assertEqual(batteries["left"]["percentage"], 57)
        self.assertEqual(batteries["right"]["percentage"], 63)
        self.assertIsNone(batteries["case"]["percentage"])
        # Aggregate = lowest reported value
        self.assertEqual(result["battery"], 57)

    def test_cached_result_is_flagged_stale(self):
        result = _parse_locate_info(_earbud_payload(), per_device_type="1")
        self.assertTrue(result["result_stale"])
        self.assertTrue(result["battery_stale"])
        self.assertEqual(result["result_time"], "2026-11-09T05:09:19.231000+00:00")
        self.assertIsNone(result["located_at"])
        self.assertTrue(all(item["stale"] for item in result["batteries"].values()))

    def test_component_time_is_normalized(self):
        result = _parse_locate_info(_earbud_payload(), per_device_type="1")
        self.assertEqual(
            result["batteries"]["left"]["reported_at"],
            "2026-11-09T05:09:19.231000+00:00",
        )
        self.assertEqual(result["device_time"], "2026-11-09T05:09:19.231000+00:00")

    def test_old_result_without_exe_result_is_still_stale(self):
        payload = _earbud_payload()
        payload.pop("exeResult")
        result = _parse_locate_info(payload, per_device_type="1")
        # No exeResult, but the fix itself is 10 days old -> stale by age.
        self.assertTrue(result["result_stale"])
        self.assertTrue(result["battery_stale"])  # component timestamps are 10 days old

    def test_watch_uses_main_component(self):
        result = _parse_locate_info(
            _payload(
                [json.dumps({"latitude": 18.2528, "longitude": 109.5119, "sysType": "1"})],
                battery="86",
            ),
            per_device_type="2",
        )
        self.assertEqual(result["batteries"]["main"]["percentage"], 86)
        self.assertEqual(result["battery"], 86)
        self.assertFalse(result["battery_stale"])

    def test_unknown_component_keeps_its_number(self):
        payload = _payload(
            [json.dumps({"latitude": 18.2528, "longitude": 109.5119, "sysType": "1"})]
        )
        payload["cptLocateInfoList"][0]["cptList"] = "9"
        result = _parse_locate_info(payload, per_device_type="1")
        self.assertIn("component_9", result["batteries"])

    def test_exe_result_zero_with_an_old_fix_is_stale(self):
        """Earbuds away from the phone answer "0" with the last sync time."""
        payload = {
            "exeResult": "0",
            "executeTime": 1796881450094,
            "currentTime": 1797076747206,
            "cptLocateInfoList": [
                {
                    "cptList": "0",
                    "coordinateInfoList": [
                        json.dumps(
                            {
                                "latitude": 18.1575733,
                                "longitude": 109.4960412,
                                "sysType": "1",
                                "time": "1796990553699",
                            }
                        )
                    ],
                }
            ],
        }
        result = _parse_locate_info(payload, per_device_type="1")
        self.assertIsNotNone(result)
        self.assertTrue(result["result_stale"])
        # int() truncates: 86193.507s between currentTime and the last sync.
        self.assertEqual(result["result_age"], 86193)
        # fix_time uses the freshest evidence (the coordinate time is newer).
        self.assertEqual(result["fix_time"], "2026-12-11T12:02:33.699000+00:00")

    def test_fresh_fix_is_not_stale(self):
        payload = _payload(
            [
                json.dumps(
                    {
                        "latitude": 18.2528,
                        "longitude": 109.5119,
                        "sysType": "1",
                        "time": "1797076740000",
                    }
                )
            ],
            exe_result="0",
        )
        payload["executeTime"] = 1797076740000
        payload["currentTime"] = 1797076745000
        result = _parse_locate_info(payload, per_device_type="1")
        self.assertFalse(result["result_stale"])
        self.assertEqual(result["result_age"], 5)
        self.assertIsNotNone(result["located_at"])
        self.assertEqual(result["fix_time"], "2026-12-12T11:59:00+00:00")


if __name__ == "__main__":
    unittest.main()


class MultiComponentDetectionTests(unittest.TestCase):
    def test_multiple_entries_are_named_without_per_device_type(self):
        payload = {
            "cptLocateInfoList": [
                {"cptList": "0", "batteryStatus": json.dumps({"percentage": 80})},
                {"cptList": "1", "batteryStatus": json.dumps({"percentage": 60})},
            ]
        }
        self.assertEqual(
            components_from_locate_result(payload, None), ["case", "left"]
        )

    def test_single_entry_stays_main(self):
        payload = {"cptLocateInfoList": [{"cptList": "0", "batteryStatus": ""}]}
        self.assertEqual(components_from_locate_result(payload, "9"), ["main"])


class FreshnessTests(unittest.TestCase):
    """The age rule: position age vs. battery age are separate signals."""

    # Anchored to wall-clock time so the battery's own 6-hour check (which
    # compares against time.time()) stays deterministic whenever tests run.
    BASE = int(time.time() * 1000)

    def _payload(self, *, age_ms, extra=None):
        locate_info = {
            "latitude_WGS": 18.2528,
            "longitude_WGS": 109.5119,
            "batteryStatus": json.dumps({"percentage": "50"}),
        }
        locate_info.update(extra or {})
        return {
            "exeResult": "0",
            "executeTime": self.BASE - age_ms,
            "currentTime": self.BASE,
            "locateInfo": json.dumps(locate_info),
        }

    def test_age_threshold_boundary(self):
        at_limit = self._payload(age_ms=3600 * 1000)
        self.assertFalse(_parse_locate_info(at_limit)["result_stale"])
        over_limit = self._payload(age_ms=3601 * 1000)
        self.assertTrue(_parse_locate_info(over_limit)["result_stale"])

    def test_age_ignores_server_now_fallbacks(self):
        """locateInfo.updateTime (and friends) must not make a fix look new."""
        payload = self._payload(age_ms=48 * 3600 * 1000)
        locate = json.loads(payload["locateInfo"])
        locate["updateTime"] = self.BASE
        locate["locateTime"] = self.BASE
        payload["locateInfo"] = json.dumps(locate)
        result = _parse_locate_info(payload)
        self.assertTrue(result["result_stale"])
        self.assertGreater(result["result_age"], 3600)

    def test_old_position_does_not_age_battery(self):
        payload = self._payload(age_ms=2 * 3600 * 1000)
        result = _parse_locate_info(payload)
        self.assertTrue(result["result_stale"])
        self.assertFalse(result["battery_stale"])
        self.assertFalse(result["network_stale"])
