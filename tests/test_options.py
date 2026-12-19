"""Hot-applying options without reloading the entry."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from custom_components.huawei_find.options import apply_options
from custom_components.huawei_find.const import (
    CONF_ACCOUNT,
    CONF_AMAP_KEY,
    CONF_BROWSER_URL,
    CONF_GEOCODE_PROVIDER,
    CONF_HW_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_STORE_CREDENTIALS,
    DOMAIN,
)


def _hass(runtime):
    hass = SimpleNamespace(data={DOMAIN: {"entry": runtime}})
    hass.async_create_task = MagicMock(return_value=MagicMock())
    return hass


class ApplyOptionsTests(unittest.TestCase):
    def test_applies_provider_key_and_interval(self):
        runtime = SimpleNamespace(
            geocode_provider="none",
            amap_key="",
            browser_url="",
            browser_token="",
            account="",
            password="",
            store_credentials=False,
            reauth_requested=True,
            login_error="old",
            auto_refresh_unsub=None,
            tasks=set(),
        )
        entry = SimpleNamespace(entry_id="entry")
        with patch(
            "custom_components.huawei_find.coordinator.async_track_time_interval",
            return_value=MagicMock(),
        ) as scheduler:
            applied = apply_options(
                _hass(runtime),
                entry,
                {
                    CONF_GEOCODE_PROVIDER: "osm",
                    CONF_AMAP_KEY: "secret",
                    CONF_SCAN_INTERVAL: 30,
                },
            )
        self.assertTrue(applied)
        self.assertEqual(runtime.geocode_provider, "osm")
        self.assertEqual(runtime.amap_key, "secret")
        scheduler.assert_called_once()

    def test_zero_interval_cancels_existing_timer(self):
        unsub = MagicMock()
        runtime = SimpleNamespace(
            geocode_provider="auto",
            amap_key="",
            browser_url="",
            browser_token="",
            account="",
            password="",
            store_credentials=False,
            reauth_requested=False,
            login_error=None,
            auto_refresh_unsub=unsub,
            tasks=set(),
        )
        with patch(
            "custom_components.huawei_find.coordinator.async_track_time_interval"
        ) as scheduler:
            apply_options(
                _hass(runtime),
                SimpleNamespace(entry_id="entry"),
                {CONF_SCAN_INTERVAL: 0},
            )
        unsub.assert_called_once()
        scheduler.assert_not_called()
        self.assertIsNone(runtime.auto_refresh_unsub)

    def test_missing_runtime_returns_false(self):
        hass = SimpleNamespace(data={DOMAIN: {}})
        applied = apply_options(hass, SimpleNamespace(entry_id="x"), {})
        self.assertFalse(applied)

    def test_credentials_are_applied_and_clear_the_failure_latch(self):
        runtime = SimpleNamespace(
            geocode_provider="auto",
            amap_key="",
            browser_url="",
            browser_token="",
            account="",
            password="",
            store_credentials=False,
            reauth_requested=True,
            login_error="old failure",
            auto_refresh_unsub=None,
            tasks=set(),
        )
        with patch(
            "custom_components.huawei_find.coordinator.async_track_time_interval",
            return_value=MagicMock(),
        ):
            apply_options(
                _hass(runtime),
                SimpleNamespace(entry_id="entry"),
                {
                    CONF_SCAN_INTERVAL: 15,
                    CONF_STORE_CREDENTIALS: True,
                    CONF_ACCOUNT: "13800138000",
                    CONF_HW_PASSWORD: "secret",
                    CONF_BROWSER_URL: "http://browser:3000",
                },
            )

        self.assertTrue(runtime.store_credentials)
        self.assertEqual(runtime.account, "13800138000")
        self.assertEqual(runtime.password, "secret")
        self.assertEqual(runtime.browser_url, "http://browser:3000")
        self.assertFalse(runtime.reauth_requested)
        self.assertIsNone(runtime.login_error)

    def test_disabling_saving_removes_the_runtime_password(self):
        runtime = SimpleNamespace(
            geocode_provider="auto",
            amap_key="",
            browser_url="http://browser:3000",
            browser_token="token",
            account="13800138000",
            password="secret",
            store_credentials=True,
            reauth_requested=True,
            login_error="old failure",
            auto_refresh_unsub=None,
            tasks=set(),
        )
        with patch(
            "custom_components.huawei_find.coordinator.async_track_time_interval",
            return_value=MagicMock(),
        ):
            apply_options(
                _hass(runtime),
                SimpleNamespace(entry_id="entry"),
                {
                    CONF_SCAN_INTERVAL: 15,
                    CONF_STORE_CREDENTIALS: False,
                    CONF_ACCOUNT: "13800138000",
                    CONF_BROWSER_URL: "http://browser:3000",
                },
            )

        self.assertFalse(runtime.store_credentials)
        self.assertEqual(runtime.password, "")
        self.assertFalse(runtime.reauth_requested)
        self.assertIsNone(runtime.login_error)


if __name__ == "__main__":
    unittest.main()
