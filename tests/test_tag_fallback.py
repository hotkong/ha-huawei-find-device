"""Tag refresh falls back to the device list's last cloud-known result."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from custom_components.huawei_find.api import HuaweiFindClient, HuaweiFindAuthError
from custom_components.huawei_find.coordinator import (
    _is_newer_tag_result,
    async_refresh_device,
)

TAG = {"id": "tag1", "name": "Backpack", "per_device_type": "3"}
PHONE = {"id": "phone1", "name": "Phone", "per_device_type": "0"}
NEW_FIX = "2026-12-14T02:00:00+00:00"
OLD_FIX = "2026-12-14T01:00:00+00:00"


def _tag_result(fix=NEW_FIX, lat=18.2529, lng=109.5120, **over):
    result = {
        "status": "ok",
        "latitude": lat,
        "longitude": lng,
        "fix_time": fix,
        "result_time": fix,
        "result_stale": True,
    }
    result.update(over)
    return result


class ItemLastResultTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = HuaweiFindClient("A=1")

    async def test_parses_the_last_result_from_the_items_tab(self):
        locate_result = {
            "cptLocateInfoList": [
                {
                    "cptList": "0",
                    "batteryStatus": json.dumps({"percentage": "100"}),
                    "coordinateInfoList": [
                        json.dumps(
                            {
                                "sysType": "1",
                                "latitude": 18.2528,
                                "longitude": 109.5119,
                                "accuracy": 12.6,
                                "time": "1797075637165",
                            }
                        )
                    ],
                }
            ],
            "executeTime": 1797075637165,
            "currentTime": 0,
            "exeResult": "900",
            "code": "0",
        }
        data = {
            "_code": 0,
            "deviceList": [
                {"deviceId": "other", "locateResult": {}},
                {
                    "deviceId": "tag1",
                    "perDeviceType": "3",
                    "locateResult": json.dumps(locate_result),
                },
            ],
        }
        with patch.object(self.client, "_post", AsyncMock(return_value=data)):
            result = await self.client.async_get_item_last_result(TAG)

        self.assertEqual(result["status"], "ok")
        self.assertAlmostEqual(result["latitude"], 18.2528, places=5)
        self.assertAlmostEqual(result["longitude"], 109.5119, places=5)
        self.assertEqual(result["battery"], 100)
        self.assertTrue(result["result_stale"])

    async def test_missing_device_returns_none(self):
        data = {"_code": 0, "deviceList": [{"deviceId": "other"}]}
        with patch.object(self.client, "_post", AsyncMock(return_value=data)):
            self.assertIsNone(await self.client.async_get_item_last_result(TAG))

    async def test_authentication_failure_is_raised(self):
        data = {"_code": 990, "info": "Authentication failed"}
        with patch.object(self.client, "_post", AsyncMock(return_value=data)):
            with self.assertRaises(HuaweiFindAuthError):
                await self.client.async_get_item_last_result(TAG)


class NewerTagResultTests(unittest.TestCase):
    def test_accepts_a_newer_fix_over_a_failed_query(self):
        self.assertTrue(
            _is_newer_tag_result(
                _tag_result(),
                {"status": "error", "last_error": "not ready"},
                _tag_result(fix=OLD_FIX, lat=18.2528),
            )
        )

    def test_rejects_an_older_fix_than_the_cached_result(self):
        self.assertFalse(
            _is_newer_tag_result(_tag_result(fix=OLD_FIX), {"status": "error"}, _tag_result())
        )

    def test_rejects_an_older_fix_than_a_failed_but_cached_result(self):
        self.assertFalse(
            _is_newer_tag_result(
                _tag_result(fix=OLD_FIX),
                {"status": "error", "last_error": "device inactive"},
                _tag_result(status="error"),
            )
        )

    def test_rejects_an_older_fix_than_the_query_result(self):
        self.assertFalse(
            _is_newer_tag_result(
                _tag_result(fix=OLD_FIX),
                _tag_result(fix=NEW_FIX),
                {},
            )
        )

    def test_rejects_a_candidate_without_coordinates(self):
        self.assertFalse(
            _is_newer_tag_result({"status": "ok", "fix_time": NEW_FIX}, {}, {})
        )


class TagFallbackRefreshTests(unittest.IsolatedAsyncioTestCase):
    def _runtime(self, device, previous, last_result):
        client = SimpleNamespace(
            async_locate_and_wait=AsyncMock(),
            async_get_item_last_result=AsyncMock(return_value=last_result),
        )
        return SimpleNamespace(
            entry=SimpleNamespace(entry_id="e1"),
            client=client,
            devices={device["id"]: device},
            results={device["id"]: previous} if previous else {},
            locks={},
            refreshing=set(),
            tasks=set(),
            semaphore=asyncio.Semaphore(1),
            geocode_provider="none",
            unloading=False,
            auth_generation=0,
            reauth_requested=False,
            store=None,
        )

    async def _refresh(self, runtime):
        with (
            patch(
                "custom_components.huawei_find.coordinator._async_locate_with_retry",
                AsyncMock(
                    return_value={
                        "status": "error",
                        "last_error": "Locate did not complete within the polling window",
                    }
                ),
            ),
            patch(
                "custom_components.huawei_find.coordinator._async_save_results",
                AsyncMock(),
            ),
            patch("custom_components.huawei_find.coordinator.async_dispatcher_send"),
            patch(
                "custom_components.huawei_find.coordinator.persistent_notification.async_dismiss"
            ),
        ):
            return await async_refresh_device(None, runtime, "tag1")

    async def test_tag_uses_the_newer_items_result(self):
        runtime = self._runtime(TAG, _tag_result(fix=OLD_FIX), _tag_result())

        result = await self._refresh(runtime)

        runtime.client.async_get_item_last_result.assert_awaited_once()
        self.assertEqual(result["status"], "ok")
        self.assertAlmostEqual(result["latitude"], 18.2529, places=5)
        self.assertEqual(result["last_error"], "Locate did not complete within the polling window")
        self.assertTrue(result["result_stale"])

    async def test_tag_keeps_a_newer_cached_fix_when_the_list_is_older(self):
        runtime = self._runtime(TAG, _tag_result(), _tag_result(fix=OLD_FIX))

        result = await self._refresh(runtime)

        runtime.client.async_get_item_last_result.assert_awaited_once()
        self.assertEqual(result["status"], "error")
        self.assertAlmostEqual(result["latitude"], 18.2529, places=5)

    async def test_phone_does_not_read_the_items_tab(self):
        runtime = self._runtime(PHONE, _tag_result(fix=OLD_FIX), _tag_result())

        result = await self._refresh(runtime)

        runtime.client.async_get_item_last_result.assert_not_awaited()
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
