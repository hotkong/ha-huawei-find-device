"""Upgrade of entries created by the old standalone browserless flow."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from custom_components.huawei_find import async_migrate_entry
from custom_components.huawei_find.const import (
    CONF_ACCOUNT,
    CONF_BROWSER_URL,
    CONF_HW_PASSWORD,
    CONF_HW_USERNAME,
    CONF_LOGIN_ID,
    CONF_STORE_CREDENTIALS,
)

COOKIE = "JSESSIONID=x; CSRFToken=t; USER_ID=42; loginID=login-1; token=x"


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    def _hass(self):
        hass = SimpleNamespace(
            config_entries=SimpleNamespace(async_update_entry=Mock())
        )
        return hass

    async def test_browserless_entry_keeps_working_and_gains_login_id(self):
        hass = self._hass()
        entry = SimpleNamespace(
            version=1,
            entry_id="e1",
            title="Huawei Cloud Find Device (1234)",
            data={"cookie": COOKIE},
            options={
                CONF_BROWSER_URL: "http://browser:3000",
                CONF_HW_USERNAME: "user",
                CONF_HW_PASSWORD: "pass",
                "browser_token": "token",
            },
        )

        self.assertTrue(await async_migrate_entry(hass, entry))

        kwargs = hass.config_entries.async_update_entry.call_args.kwargs
        options = kwargs["options"]
        self.assertEqual(options[CONF_ACCOUNT], "user")
        self.assertNotIn(CONF_HW_USERNAME, options)
        self.assertIs(options[CONF_STORE_CREDENTIALS], True)
        self.assertIs(kwargs["version"], 2)
        self.assertEqual(kwargs["title"], "华为云 (1234)")
        self.assertEqual(kwargs["data"][CONF_LOGIN_ID], "login-1")

    async def test_cookie_only_entry_does_not_enable_auto_login(self):
        hass = self._hass()
        entry = SimpleNamespace(
            version=1,
            entry_id="e2",
            title="Huawei Cloud Find Device (5678)",
            data={"cookie": COOKIE},
            options={},
        )

        self.assertTrue(await async_migrate_entry(hass, entry))

        kwargs = hass.config_entries.async_update_entry.call_args.kwargs
        self.assertIs(kwargs["options"][CONF_STORE_CREDENTIALS], False)
        self.assertEqual(kwargs["data"][CONF_LOGIN_ID], "login-1")

    async def test_v1_password_without_a_browserless_endpoint_is_removed(self):
        hass = self._hass()
        entry = SimpleNamespace(
            version=1,
            entry_id="e2b",
            title="Huawei Cloud Find Device (9012)",
            data={"cookie": COOKIE},
            options={
                CONF_HW_USERNAME: "user",
                CONF_HW_PASSWORD: "pass",
            },
        )

        self.assertTrue(await async_migrate_entry(hass, entry))

        options = hass.config_entries.async_update_entry.call_args.kwargs["options"]
        self.assertIs(options[CONF_STORE_CREDENTIALS], False)
        self.assertNotIn(CONF_HW_PASSWORD, options)
        self.assertEqual(options[CONF_ACCOUNT], "user")

    async def test_entry_without_login_id_cookie_is_still_migrated(self):
        hass = self._hass()
        entry = SimpleNamespace(
            version=1,
            entry_id="e3",
            title="Huawei Cloud Find Device",
            data={"cookie": "JSESSIONID=x; CSRFToken=t; USER_ID=42"},
            options={},
        )

        self.assertTrue(await async_migrate_entry(hass, entry))

        data = hass.config_entries.async_update_entry.call_args.kwargs["data"]
        self.assertNotIn(CONF_LOGIN_ID, data)

    async def test_current_version_is_left_alone(self):
        hass = self._hass()
        entry = SimpleNamespace(
            version=2,
            entry_id="e4",
            title="华为云 (1234)",
            data={},
            options={},
        )

        self.assertTrue(await async_migrate_entry(hass, entry))
        hass.config_entries.async_update_entry.assert_not_called()

    async def test_future_version_refuses_to_downgrade(self):
        hass = self._hass()
        entry = SimpleNamespace(
            version=3,
            entry_id="e5",
            title="华为云 (1234)",
            data={},
            options={},
        )

        self.assertFalse(await async_migrate_entry(hass, entry))
        hass.config_entries.async_update_entry.assert_not_called()


if __name__ == "__main__":
    unittest.main()
