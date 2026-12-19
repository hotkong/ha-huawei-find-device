"""Initial refresh after adding an entry (or a newly selected device)."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from custom_components.huawei_find import _schedule_initial_refreshes


class InitialRefreshTests(unittest.IsolatedAsyncioTestCase):
    async def test_schedules_only_devices_without_cached_results(self):
        runtime = SimpleNamespace(
            devices={"d1": {"id": "d1"}, "d2": {"id": "d2"}},
            results={"d1": {"status": "ok"}},
            tasks=set(),
        )
        hass = SimpleNamespace(async_create_task=asyncio.create_task)
        with patch(
            "custom_components.huawei_find.async_refresh_device",
            AsyncMock(return_value={"status": "ok"}),
        ) as refresh:
            _schedule_initial_refreshes(hass, runtime)
            await asyncio.gather(*runtime.tasks)

        self.assertEqual(refresh.await_count, 1)
        self.assertEqual(refresh.await_args.args[2], "d2")

    async def test_does_nothing_when_every_device_has_a_cached_result(self):
        runtime = SimpleNamespace(
            devices={"d1": {"id": "d1"}},
            results={"d1": {"status": "ok"}},
            tasks=set(),
        )
        hass = SimpleNamespace(async_create_task=Mock())
        with patch(
            "custom_components.huawei_find.async_refresh_device", AsyncMock()
        ) as refresh:
            _schedule_initial_refreshes(hass, runtime)

        hass.async_create_task.assert_not_called()
        refresh.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
