"""Service helpers: manual cookie updates and login-id/generation bookkeeping."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from custom_components.huawei_find.const import DOMAIN
from custom_components.huawei_find.services import async_handle_set_cookie

COOKIE = "JSESSIONID=x; CSRFToken=t; USER_ID=42; loginID=login-1; token=x"


class SetCookieServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_updates_cookie_login_id_and_clears_the_failure_state(self):
        runtime = SimpleNamespace(
            entry=SimpleNamespace(
                entry_id="e1", title="T", data={"cookie": "old"}
            ),
            client=SimpleNamespace(set_cookie=Mock()),
            reauth_requested=True,
            expiry_warned=True,
            login_error="old failure",
            auth_generation=0,
        )
        hass = SimpleNamespace(
            data={DOMAIN: {"e1": runtime}},
            config_entries=SimpleNamespace(async_update_entry=Mock()),
        )
        call = SimpleNamespace(data={"cookie": COOKIE})

        with patch(
            "custom_components.huawei_find.services.persistent_notification.async_dismiss"
        ), patch("custom_components.huawei_find.services.abort_reauth_flows"):
            await async_handle_set_cookie(hass, call)

        data = hass.config_entries.async_update_entry.call_args.kwargs["data"]
        self.assertEqual(data["cookie"], COOKIE)
        self.assertEqual(data["login_id"], "login-1")
        self.assertFalse(runtime.reauth_requested)
        self.assertIsNone(runtime.login_error)
        self.assertEqual(runtime.auth_generation, 1)
        runtime.client.set_cookie.assert_called_once_with(COOKIE)


if __name__ == "__main__":
    unittest.main()
