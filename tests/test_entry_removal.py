"""Cleaning up per-entry data after the user deletes an account entry."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from custom_components.huawei_find import async_remove_entry
from custom_components.huawei_find.const import DOMAIN


class EntryRemovalTests(unittest.IsolatedAsyncioTestCase):
    async def test_results_store_and_notifications_are_removed(self):
        hass = SimpleNamespace()
        entry = SimpleNamespace(entry_id="e1")
        store = Mock()
        store.async_remove = AsyncMock()
        with patch(
            "custom_components.huawei_find.Store", return_value=store
        ) as store_cls, patch(
            "custom_components.huawei_find.persistent_notification.async_dismiss"
        ) as dismiss:
            await async_remove_entry(hass, entry)

        store_cls.assert_called_once_with(hass, 1, f"{DOMAIN}.e1.results")
        store.async_remove.assert_awaited_once()
        dismissed = {call.args[1] for call in dismiss.call_args_list}
        self.assertEqual(
            dismissed,
            {
                f"{DOMAIN}_reauth_e1",
                f"{DOMAIN}_expiry_e1",
            },
        )


if __name__ == "__main__":
    unittest.main()
