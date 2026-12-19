"""Automatic re-login: browserless first, native fallback, no retry timer."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from custom_components.huawei_find import auto_login as al
from custom_components.huawei_find import auth

COOKIE = (
    "JSESSIONID=session; CSRFToken=t; USER_ID=42; loginID=login-1; token=x"
)


class _Hass:
    def __init__(self):
        self.config_entries = SimpleNamespace(
            async_update_entry=Mock(), flow=None
        )


def _runtime():
    return SimpleNamespace(
        entry=SimpleNamespace(
            entry_id="e1",
            title="T",
            unique_id="huawei_42",
            data={"cookie": "old", "device_id": "dev", "device_id_bridge": "bridge"},
        ),
        client=SimpleNamespace(set_cookie=Mock()),
        browser_url="",
        browser_token="",
        account="13800138000",
        password="pass",
        store_credentials=True,
        login_lock=asyncio.Lock(),
        reauth_requested=False,
        login_error=None,
        expiry_warned=False,
        last_auto_login_success=None,
        last_auto_login_method=None,
    )


def _native_result():
    return auth.HuaweiLoginResult(
        cookie=COOKIE,
        login_id="login-1",
        device_id="dev",
        bridge_device_id="bridge",
    )


class AutoLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_not_configured_fails_fast(self):
        runtime = _runtime()
        runtime.store_credentials = False
        with patch.object(al, "_notify_reauth") as notify:
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="test")
        self.assertEqual(outcome, al.FAILED)
        notify.assert_called_once()

    async def test_browserless_configured_is_tried_before_native(self):
        runtime = _runtime()
        runtime.browser_url = "http://browser:3000"
        with patch.object(
            al, "async_browser_login", AsyncMock(return_value=COOKIE)
        ) as browser, patch.object(auth, "async_login", AsyncMock()) as native, \
             patch.object(
                 al, "_persist_login", AsyncMock(return_value=None)
             ) as persist:
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="test")

        self.assertEqual(outcome, al.RECOVERED)
        browser.assert_awaited_once()
        native.assert_not_awaited()
        self.assertEqual(persist.await_args.kwargs["method"], "browserless")

    async def test_unavailable_browserless_falls_back_to_native(self):
        runtime = _runtime()
        runtime.browser_url = "http://browser:3000"
        error = al.BrowserLoginError("cannot reach browserless", fallback=True)
        with patch.object(
            al, "async_browser_login", AsyncMock(side_effect=error)
        ) as browser, patch.object(
            auth, "async_login", AsyncMock(return_value=_native_result())
        ) as native, patch.object(
            al, "_persist_login", AsyncMock(return_value=None)
        ):
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="test")

        self.assertEqual(outcome, al.RECOVERED)
        browser.assert_awaited_once()
        native.assert_awaited_once()
        self.assertEqual(native.await_args.args[:2], ("13800138000", "pass"))

    async def test_verification_failure_is_not_retried_natively(self):
        runtime = _runtime()
        runtime.browser_url = "http://browser:3000"
        error = al.BrowserLoginError("verification required")
        with patch.object(
            al, "async_browser_login", AsyncMock(side_effect=error)
        ), patch.object(auth, "async_login", AsyncMock()) as native, patch.object(
            al, "_notify_reauth"
        ):
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="test")

        self.assertEqual(outcome, al.FAILED)
        native.assert_not_awaited()
        self.assertIn("verification required", runtime.login_error or "")

    async def test_account_choice_falls_back_to_native_with_the_saved_login_id(self):
        runtime = _runtime()
        runtime.browser_url = "http://browser:3000"
        runtime.entry.data["login_id"] = "login-1"
        error = al.BrowserLoginError(
            "account choice required", fallback=True, kind="account_choice"
        )
        with patch.object(
            al, "async_browser_login", AsyncMock(side_effect=error)
        ), patch.object(
            auth, "async_login", AsyncMock(return_value=_native_result())
        ) as native, patch.object(al, "_persist_login", AsyncMock(return_value=None)):
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="test")

        self.assertEqual(outcome, al.RECOVERED)
        native.assert_awaited_once()
        self.assertEqual(native.await_args.kwargs["login_id"], "login-1")

    async def test_account_choice_without_a_saved_login_id_does_not_fall_back(self):
        runtime = _runtime()
        runtime.browser_url = "http://browser:3000"
        runtime.entry.data.pop("login_id", None)
        error = al.BrowserLoginError(
            "account choice required", fallback=True, kind="account_choice"
        )
        with patch.object(
            al, "async_browser_login", AsyncMock(side_effect=error)
        ), patch.object(auth, "async_login", AsyncMock()) as native, patch.object(
            al, "_notify_reauth"
        ):
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="test")

        self.assertEqual(outcome, al.FAILED)
        native.assert_not_awaited()
        self.assertIn("no saved Huawei ID", runtime.login_error or "")

    async def test_login_incomplete_falls_back_only_when_a_login_id_is_known(self):
        runtime = _runtime()
        runtime.browser_url = "http://browser:3000"
        runtime.entry.data["login_id"] = "login-1"
        error = al.BrowserLoginError(
            "login_incomplete", fallback=True, kind="login_incomplete"
        )
        with patch.object(
            al, "async_browser_login", AsyncMock(side_effect=error)
        ), patch.object(
            auth, "async_login", AsyncMock(return_value=_native_result())
        ) as native, patch.object(al, "_persist_login", AsyncMock(return_value=None)):
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="test")
        self.assertEqual(outcome, al.RECOVERED)
        native.assert_awaited_once()

    async def test_missing_credentials_do_not_call_any_engine(self):
        runtime = _runtime()
        runtime.password = ""
        runtime.browser_url = "http://browser:3000"
        with patch.object(al, "async_browser_login", AsyncMock()) as browser, \
             patch.object(auth, "async_login", AsyncMock()) as native, \
             patch.object(al, "_notify_reauth"):
            outcome = await al.async_try_auto_login(_Hass(), runtime)
        self.assertEqual(outcome, al.FAILED)
        browser.assert_not_awaited()
        native.assert_not_awaited()

    async def test_native_is_used_when_browserless_is_not_configured(self):
        runtime = _runtime()
        with patch.object(
            al, "async_browser_login", AsyncMock()
        ) as browser, patch.object(
            auth, "async_login", AsyncMock(return_value=_native_result())
        ), patch.object(al, "_persist_login", AsyncMock(return_value=None)):
            outcome = await al.async_try_auto_login(_Hass(), runtime)
        self.assertEqual(outcome, al.RECOVERED)
        browser.assert_not_awaited()

    async def test_a_failed_round_is_latched_by_the_caller_state(self):
        runtime = _runtime()
        runtime.reauth_requested = True
        with patch.object(auth, "async_login", AsyncMock()) as native:
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="expired")
        self.assertEqual(outcome, al.SKIPPED)
        native.assert_not_awaited()

    async def test_a_concurrent_recovery_does_not_start_a_second_round(self):
        runtime = _runtime()
        runtime.auth_generation = 2
        with patch.object(al, "async_browser_login", AsyncMock()) as browser, \
             patch.object(auth, "async_login", AsyncMock()) as native:
            outcome = await al.async_try_auto_login(
                _Hass(), runtime, reason="test", generation=1
            )
        self.assertEqual(outcome, al.RECOVERED)
        browser.assert_not_awaited()
        native.assert_not_awaited()

    async def test_account_choice_does_not_leak_huawei_ids_into_the_error(self):
        runtime = _runtime()
        with patch.object(
            auth,
            "async_login",
            AsyncMock(side_effect=auth.HuaweiLoginAccountChoice(["111", "222"])),
        ), patch.object(al, "_notify_reauth"):
            outcome = await al.async_try_auto_login(_Hass(), runtime)
        self.assertEqual(outcome, al.FAILED)
        self.assertNotIn("111", runtime.login_error or "")
        self.assertIn("Huawei IDs", runtime.login_error or "")

    async def test_busy_login_is_skipped(self):
        runtime = _runtime()
        await runtime.login_lock.acquire()
        try:
            outcome = await al.async_try_auto_login(_Hass(), runtime, reason="test")
        finally:
            runtime.login_lock.release()
        self.assertEqual(outcome, al.SKIPPED)

    async def test_native_failure_keeps_the_error_for_the_user(self):
        runtime = _runtime()
        with patch.object(
            auth,
            "async_login",
            AsyncMock(side_effect=auth.HuaweiLoginCodeRequired("verify")),
        ), patch.object(al, "_notify_reauth"):
            outcome = await al.async_try_auto_login(_Hass(), runtime)
        self.assertEqual(outcome, al.FAILED)
        self.assertIn("verify", runtime.login_error or "")


class PersistLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_success_updates_cookie_identity_and_clears_state(self):
        runtime = _runtime()
        runtime.reauth_requested = True
        hass = _Hass()
        with patch.object(al.persistent_notification, "async_dismiss"), \
             patch.object(al, "abort_reauth_flows"):
            problem = await al._persist_login(
                hass,
                runtime,
                COOKIE,
                device_id="new-dev",
                bridge_device_id="new-bridge",
                login_id="login-1",
            )
        self.assertIsNone(problem)
        runtime.client.set_cookie.assert_called_once_with(COOKIE)
        data = hass.config_entries.async_update_entry.call_args.kwargs["data"]
        self.assertEqual(data["cookie"], COOKIE)
        self.assertEqual(data["device_id"], "new-dev")
        self.assertEqual(data["device_id_bridge"], "new-bridge")
        self.assertEqual(data["login_id"], "login-1")
        self.assertFalse(runtime.reauth_requested)
        self.assertIsNone(runtime.login_error)
        self.assertIsNotNone(runtime.last_auto_login_success)
        self.assertEqual(runtime.last_auto_login_method, "native")
        self.assertEqual(runtime.auth_generation, 1)

    async def test_cookie_for_another_account_is_rejected(self):
        runtime = _runtime()
        other = "JSESSIONID=x; CSRFToken=t; USER_ID=999; loginID=login-1; token=x"
        hass = _Hass()
        problem = await al._persist_login(hass, runtime, other)
        self.assertIsNotNone(problem)
        runtime.client.set_cookie.assert_not_called()
        hass.config_entries.async_update_entry.assert_not_called()

    async def test_cookie_login_id_is_used_when_native_does_not_return_one(self):
        runtime = _runtime()
        runtime.entry.data.pop("login_id", None)
        runtime.entry.data["cookie"] = "old"
        hass = _Hass()
        cookie = "JSESSIONID=x; CSRFToken=t; USER_ID=42; loginID=login-9; token=x"
        with patch.object(al.persistent_notification, "async_dismiss"), \
             patch.object(al, "abort_reauth_flows"):
            problem = await al._persist_login(
                hass, runtime, cookie, login_id="stale-login-id"
            )
        self.assertIsNone(problem)
        data = hass.config_entries.async_update_entry.call_args.kwargs["data"]
        self.assertEqual(data["login_id"], "login-9")


if __name__ == "__main__":
    unittest.main()
