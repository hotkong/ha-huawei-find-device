"""Smoke tests: entity classes must construct without a running HA."""

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from custom_components.huawei_find import HuaweiFindRuntime, build_account_device_info
from custom_components.huawei_find.binary_sensor import (
    HuaweiChargingSensor,
    HuaweiHeartbeatSensor,
)
from custom_components.huawei_find.helpers import battery_components
from custom_components.huawei_find.sensor import (
    HuaweiBatterySensor,
    HuaweiComponentBatterySensor,
    HuaweiLastAutoLoginSensor,
    HuaweiLocationSensor,
    HuaweiNetworkSensor,
    HuaweiNetworkSignalSensor,
    HuaweiNetworkTypeSensor,
    HuaweiPositionStatusSensor,
)

DEVICE = {
    "id": "abc123",
    "name": "Test Phone",
    "model": "HUAWEI Test",
    "is_shared": False,
}

EARBUDS = {
    "id": "abc123",
    "name": "Test Buds",
    "model": "HUAWEI FreeBuds",
    "per_device_type": "1",
    "components": ["case", "left", "right"],
    "is_shared": False,
}


class FakeRuntime(HuaweiFindRuntime):
    """Minimal object exposing what the entity constructors touch."""

    def __init__(self, results=None, geocode_provider="none"):
        self.entry = SimpleNamespace(entry_id="01TEST", data={}, options={})
        self.results = results or {}
        self.refreshing = set()
        self.devices = {DEVICE["id"]: DEVICE}
        self.geocode_provider = geocode_provider
        self.heartbeat_ok = None
        self.heartbeat_failures = 0
        self.last_heartbeat = None
        self.last_auto_login_success = None
        self.last_auto_login_method = None
        self.login_error = None
        self.reauth_requested = False


RESULT = {
    "status": "ok",
    "latitude": 18.2528,
    "longitude": 109.5119,
    "accuracy": 12.0,
    "battery": 76,
    "battery_charging": False,
    "stale": False,
    "address": "Somewhere",
    "located_at": None,
    "last_attempt": None,
}


PHONE = {**DEVICE, "per_device_type": "0"}
NETWORK_RESULT = dict(RESULT, network_name="tytcp_5G", network_type="wifi", network_signal=4, network_signal_max=4, network_stale=False)


class AccountSensorTests(unittest.TestCase):
    def test_account_device_has_a_translated_display_name(self):
        info = build_account_device_info("entry-1")
        self.assertEqual(info.name, "账号管理")
        self.assertEqual(info.translation_key, "account")

    def test_heartbeat_sensor_is_diagnostic_and_disabled_by_default(self):
        runtime = FakeRuntime()
        runtime.heartbeat_ok = True
        runtime.heartbeat_failures = 2
        runtime.last_heartbeat = datetime(2026, 12, 19, 1, 2, tzinfo=timezone.utc)
        entity = HuaweiHeartbeatSensor(runtime)

        self.assertTrue(entity.is_on)
        self.assertFalse(entity.entity_registry_enabled_default)
        self.assertEqual(
            entity.extra_state_attributes["last_heartbeat"],
            "2026-12-19T01:02:00+00:00",
        )
        self.assertEqual(entity.extra_state_attributes["heartbeat_failures"], 2)
        self.assertTrue(entity.unique_id.endswith("_heartbeat"))

    def test_last_auto_login_sensor_exposes_timestamp_and_method(self):
        runtime = FakeRuntime()
        runtime.last_auto_login_success = datetime(
            2026, 12, 19, 1, 2, tzinfo=timezone.utc
        )
        runtime.last_auto_login_method = "browserless"
        runtime.login_error = "last error"
        runtime.reauth_requested = True
        entity = HuaweiLastAutoLoginSensor(runtime)

        self.assertEqual(entity.native_value, runtime.last_auto_login_success)
        self.assertFalse(entity.entity_registry_enabled_default)
        self.assertEqual(entity.extra_state_attributes["method"], "browserless")
        self.assertEqual(entity.extra_state_attributes["last_login_error"], "last error")
        self.assertTrue(entity.extra_state_attributes["reauth_requested"])
        self.assertTrue(entity.unique_id.endswith("_last_auto_login"))


class EntityConstructionTests(unittest.TestCase):
    def test_location_sensor(self):
        entity = HuaweiLocationSensor(FakeRuntime({DEVICE["id"]: RESULT}), DEVICE)
        self.assertEqual(entity.native_value, "Somewhere")
        self.assertEqual(entity.extra_state_attributes["latitude"], 18.2528)

    def test_location_sensor_without_address(self):
        result = dict(RESULT)
        result.pop("address")
        entity = HuaweiLocationSensor(FakeRuntime({DEVICE["id"]: result}), DEVICE)
        self.assertIn("18.252800", entity.native_value)

    def test_location_sensor_hides_coords_when_provider_configured(self):
        result = dict(RESULT)
        result.pop("address")
        entity = HuaweiLocationSensor(
            FakeRuntime({DEVICE["id"]: result}, "huawei"), DEVICE
        )
        self.assertEqual(entity.native_value, "Address unavailable")
        self.assertNotIn("18.2528", entity.native_value)
        # coordinates stay available as attributes
        self.assertEqual(entity.extra_state_attributes["latitude"], 18.2528)

    def test_location_sensor_keeps_address_with_provider(self):
        entity = HuaweiLocationSensor(
            FakeRuntime({DEVICE["id"]: RESULT}, "huawei"), DEVICE
        )
        self.assertEqual(entity.native_value, "Somewhere")

    def test_network_sensors(self):
        runtime = FakeRuntime({PHONE["id"]: NETWORK_RESULT})
        name = HuaweiNetworkSensor(runtime, PHONE)
        kind = HuaweiNetworkTypeSensor(runtime, PHONE)
        signal = HuaweiNetworkSignalSensor(runtime, PHONE)
        self.assertEqual(name.native_value, "tytcp_5G")
        self.assertEqual(kind.native_value, "wifi")
        self.assertEqual(signal.native_value, 4)
        self.assertEqual(name.extra_state_attributes["network_signal_max"], 4)
        self.assertTrue(name.unique_id.endswith("_network"))
        self.assertTrue(kind.unique_id.endswith("_network_type"))
        self.assertTrue(signal.unique_id.endswith("_network_signal"))

    def test_network_sensors_empty(self):
        runtime = FakeRuntime({})
        for cls in (HuaweiNetworkSensor, HuaweiNetworkTypeSensor, HuaweiNetworkSignalSensor):
            entity = cls(runtime, PHONE)
            self.assertIsNone(entity.native_value)

    def test_battery_sensor(self):
        entity = HuaweiBatterySensor(FakeRuntime({DEVICE["id"]: RESULT}), DEVICE)
        self.assertEqual(entity.native_value, 76)
        self.assertTrue(entity.unique_id.endswith("_battery"))

    def test_charging_sensor(self):
        entity = HuaweiChargingSensor(FakeRuntime({DEVICE["id"]: RESULT}), DEVICE)
        self.assertIs(entity.is_on, False)

    def test_position_status_ok(self):
        entity = HuaweiPositionStatusSensor(FakeRuntime({DEVICE["id"]: RESULT}), DEVICE)
        self.assertEqual(entity.native_value, "ok")

    def test_position_status_stale(self):
        result = dict(RESULT, stale=True)
        entity = HuaweiPositionStatusSensor(FakeRuntime({DEVICE["id"]: result}), DEVICE)
        self.assertEqual(entity.native_value, "stale")

    def test_position_status_cached_result_is_stale(self):
        result = dict(RESULT, result_stale=True)
        entity = HuaweiPositionStatusSensor(FakeRuntime({DEVICE["id"]: result}), DEVICE)
        self.assertEqual(entity.native_value, "stale")

    def test_position_status_unknown(self):
        entity = HuaweiPositionStatusSensor(FakeRuntime({}), DEVICE)
        self.assertEqual(entity.native_value, "unknown")

    def test_position_status_failed_without_coords(self):
        result = {"status": "error", "last_error": "boom", "stale": False}
        entity = HuaweiPositionStatusSensor(FakeRuntime({DEVICE["id"]: result}), DEVICE)
        self.assertEqual(entity.native_value, "stale")

    def test_empty_results(self):
        runtime = FakeRuntime({})
        for cls in (
            HuaweiLocationSensor,
            HuaweiBatterySensor,
            HuaweiChargingSensor,
            HuaweiPositionStatusSensor,
        ):
            entity = cls(runtime, DEVICE)
            self.assertIsNotNone(entity.unique_id)


EARBUD_RESULT = {
    "status": "ok",
    "latitude": 18.2528,
    "longitude": 109.5119,
    "battery": 57,
    "battery_stale": True,
    "batteries": {
        "case": {"percentage": None, "stale": True, "reported_at": None},
        "left": {
            "percentage": 57,
            "stale": True,
            "reported_at": "2026-11-09T11:49:19+00:00",
            "connect_type": -1,
        },
        "right": {
            "percentage": 63,
            "stale": True,
            "reported_at": "2026-11-09T11:49:19+00:00",
            "connect_type": -1,
        },
    },
}


class EarbudEntityTests(unittest.TestCase):
    def _runtime(self):
        return FakeRuntime({EARBUDS["id"]: EARBUD_RESULT})

    def test_each_component_has_its_own_sensor(self):
        runtime = self._runtime()
        left = HuaweiComponentBatterySensor(runtime, EARBUDS, "left")
        right = HuaweiComponentBatterySensor(runtime, EARBUDS, "right")
        case = HuaweiComponentBatterySensor(runtime, EARBUDS, "case")
        self.assertEqual(left.native_value, 57)
        self.assertEqual(right.native_value, 63)
        self.assertIsNone(case.native_value)
        self.assertEqual(left.translation_key, "battery_left")

    def test_component_attributes_expose_freshness(self):
        entity = HuaweiComponentBatterySensor(self._runtime(), EARBUDS, "left")
        self.assertEqual(
            entity.extra_state_attributes["reported_at"],
            "2026-11-09T11:49:19+00:00",
        )
        self.assertTrue(entity.extra_state_attributes["stale"])

    def test_aggregate_entity_is_lowest_and_keeps_legacy_unique_id(self):
        entity = HuaweiBatterySensor(self._runtime(), EARBUDS)
        self.assertEqual(entity.native_value, 57)
        self.assertEqual(entity.translation_key, "battery_lowest")
        self.assertTrue(entity.unique_id.endswith("_battery"))
        attributes = entity.extra_state_attributes
        self.assertEqual(attributes["aggregate"], "min")
        self.assertEqual(attributes["components"], {"case": None, "left": 57, "right": 63})
        self.assertTrue(attributes["stale"])

    def test_phone_battery_keeps_plain_translation_key(self):
        entity = HuaweiBatterySensor(FakeRuntime({DEVICE["id"]: RESULT}), DEVICE)
        self.assertEqual(entity.translation_key, "battery")


class BatteryComponentSelectionTests(unittest.TestCase):
    def test_earbuds_report_component_entities(self):
        self.assertEqual(battery_components(EARBUDS), ("case", "left", "right"))

    def test_earbuds_without_cached_components_fall_back_to_buds(self):
        device = dict(EARBUDS)
        device["components"] = []
        self.assertEqual(battery_components(device), ("left", "right"))

    def test_capability_bell_without_components_falls_back_to_buds(self):
        self.assertEqual(
            battery_components({"per_device_type": "9", "capability": ["bell"]}),
            ("left", "right"),
        )

    def test_phones_and_watches_have_no_component_sensors(self):
        self.assertEqual(battery_components(DEVICE), ())
        self.assertEqual(battery_components({"per_device_type": "2"}), ())


if __name__ == "__main__":
    unittest.main()
