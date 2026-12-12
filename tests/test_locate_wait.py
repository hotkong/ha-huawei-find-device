"""Polling a locate result: only a completed run may overwrite the position."""

import json
import unittest
from unittest.mock import AsyncMock, patch

import custom_components.huawei_find.api as api
from custom_components.huawei_find.api import HuaweiFindClient
from custom_components.huawei_find.const import LOCATE_POLL_ATTEMPTS

OLD_MS = 1797075180839  # previous fix (the cloud replays it while locating)
NEW_MS = 1797075637165  # the fix produced by this run

DEVICE = {"id": "d1", "name": "Phone", "per_device_type": "0"}


def _payload(exe_result, execute_time=OLD_MS, lat=18.2528, lng=109.5119, code=0):
    return {
        # _request() adds _code; AsyncMock bypasses it, so set it explicitly.
        "_code": code,
        "code": str(code),
        "info": "Success.",
        "exeResult": exe_result,
        "executeTime": execute_time,
        "currentTime": execute_time + 2000,
        "locateInfo": json.dumps(
            {
                "accuracy": 20,
                "latitude_WGS": lat,
                "longitude_WGS": lng,
                "batteryStatus": json.dumps({"percentage": "68", "isCharging": "0"}),
            }
        ),
    }


class LocatePollingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = HuaweiFindClient("A=1")
        self.client.async_locate = AsyncMock(return_value=True)
        patcher = patch.object(api, "POLL_INTERVAL", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_in_progress_result_is_not_accepted(self):
        self.client.async_query = AsyncMock(
            side_effect=[
                _payload("", OLD_MS, code=1),  # code 1: still locating
                _payload("-1", OLD_MS),  # exeResult -1: previous fix replayed
                _payload("0", NEW_MS, lat=18.2529),
            ]
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, 3)
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["result_stale"])
        self.assertAlmostEqual(result["latitude"], 18.2529, places=5)
        self.assertTrue(result["result_time"].startswith("2026-12-12T11:40:37"))

    async def test_completed_result_is_returned_immediately(self):
        self.client.async_query = AsyncMock(
            return_value=_payload("0", NEW_MS)
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, 1)
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["result_stale"])

    async def test_transient_cache_result_keeps_polling(self):
        # A watch can answer -1 -> 900 -> 0; only "0" proves the run finished.
        self.client.async_query = AsyncMock(
            side_effect=[
                _payload("900", OLD_MS),
                _payload("0", NEW_MS, lat=18.2529),
            ]
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, 2)
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["result_stale"])
        self.assertAlmostEqual(result["latitude"], 18.2529, places=5)

    async def test_persistent_cache_result_falls_back_stale(self):
        self.client.async_query = AsyncMock(
            side_effect=[_payload("900", OLD_MS) for _ in range(LOCATE_POLL_ATTEMPTS + 2)]
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, LOCATE_POLL_ATTEMPTS)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["result_stale"])
        self.assertIsNone(result["located_at"])

    async def test_gives_up_after_the_fixed_number_of_polls(self):
        self.client.async_query = AsyncMock(
            side_effect=[_payload("-1", OLD_MS) for _ in range(LOCATE_POLL_ATTEMPTS + 2)]
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, LOCATE_POLL_ATTEMPTS)
        # Fallback keeps the previous fix, but it must stay flagged stale.
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["result_stale"])
        self.assertTrue(result["result_time"].startswith("2026-12-12T11:33:00"))

    async def test_completed_locate_without_coordinates_reports_error(self):
        payload = _payload("0", NEW_MS)
        payload["locateInfo"] = "{}"
        self.client.async_query = AsyncMock(return_value=payload)

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, 1)
        self.assertEqual(result["status"], "error")
        self.assertIn("no coordinates", result["last_error"])

    async def test_missing_exe_result_is_not_completed(self):
        self.client.async_query = AsyncMock(
            side_effect=[_payload("", OLD_MS) for _ in range(LOCATE_POLL_ATTEMPTS + 2)]
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, LOCATE_POLL_ATTEMPTS)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["result_stale"])
        self.assertIsNone(result["located_at"])
        self.assertIn("did not complete", result["last_error"])

    async def test_unknown_exe_result_is_not_accepted_as_fresh(self):
        self.client.async_query = AsyncMock(
            side_effect=[_payload("2", NEW_MS) for _ in range(LOCATE_POLL_ATTEMPTS + 2)]
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, LOCATE_POLL_ATTEMPTS)
        self.assertTrue(result["result_stale"])

    async def test_code_one_with_completed_exe_result_is_accepted(self):
        self.client.async_query = AsyncMock(
            return_value=_payload("0", NEW_MS, code=1)
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, 1)
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["result_stale"])

    async def test_fallback_keeps_error_from_terminal_reply(self):
        no_coords = _payload("0", NEW_MS)
        no_coords["locateInfo"] = "{}"
        self.client.async_query = AsyncMock(
            side_effect=[_payload("-1", OLD_MS), no_coords]
        )

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(self.client.async_query.await_count, 2)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["result_stale"])
        self.assertIsNone(result["located_at"])
        self.assertIn("no coordinates", result["last_error"])

    async def test_fallback_keeps_error_when_device_goes_offline(self):
        self.client.async_query = AsyncMock(
            side_effect=[
                _payload("-1", OLD_MS),
                {"_code": 990, "info": "device inactive"},
            ]
        )
        self.client._session_is_valid = AsyncMock(return_value=True)

        result = await self.client.async_locate_and_wait(DEVICE)

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["result_stale"])
        self.assertIn("Device is offline", result["last_error"])
