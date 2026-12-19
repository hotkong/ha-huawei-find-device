"""Config flow defaults, the merged account login and re-authorization."""

import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.huawei_find import auth
from custom_components.huawei_find.config_flow import (
    ADVANCED_OPTIONS,
    HuaweiFindConfigFlow,
    HuaweiFindOptionsFlow,
    _browser_error_note,
    _scan_interval_value,
)
from custom_components.huawei_find.helpers import reauth_notice_text
from custom_components.huawei_find.const import (
    CONF_ACCOUNT,
    CONF_AMAP_KEY,
    CONF_BROWSER_TOKEN,
    CONF_BROWSER_URL,
    CONF_DEVICES,
    CONF_DEVICE_ID,
    CONF_DEVICE_ID_BRIDGE,
    CONF_GEOCODE_PROVIDER,
    CONF_HW_PASSWORD,
    CONF_LOGIN_ID,
    CONF_SCAN_INTERVAL,
    CONF_STORE_CREDENTIALS,
    DEFAULT_SCAN_INTERVAL,
    MAX_SCAN_INTERVAL,
)

DEVICE_ID = "0123456789abcdef" * 5 + "0123"
BRIDGE_ID = "b" * 84
COOKIE = "JSESSIONID=x; CSRFToken=t; USER_ID=42; loginID=login-1; token=x"


class ScanIntervalValueTests(unittest.TestCase):
    def test_missing_value_uses_default(self):
        self.assertEqual(_scan_interval_value(None), DEFAULT_SCAN_INTERVAL)
        self.assertEqual(_scan_interval_value(""), DEFAULT_SCAN_INTERVAL)

    def test_explicit_zero_stays_disabled(self):
        self.assertEqual(_scan_interval_value(0), 0)
        self.assertEqual(_scan_interval_value("0"), 0)

    def test_values_are_clamped(self):
        self.assertEqual(_scan_interval_value(30), 30)
        self.assertEqual(_scan_interval_value(-10), 0)
        self.assertEqual(_scan_interval_value(10_000), MAX_SCAN_INTERVAL)

    def test_unparsable_value_falls_back_to_default(self):
        self.assertEqual(_scan_interval_value("bad"), DEFAULT_SCAN_INTERVAL)


class AccountFlowTests(unittest.IsolatedAsyncioTestCase):
    def _flow(self) -> HuaweiFindConfigFlow:
        flow = HuaweiFindConfigFlow()
        flow.hass = MagicMock()
        flow.hass.config_entries.async_get_entry.return_value = None
        return flow

    def _prepare_success(self, flow: HuaweiFindConfigFlow) -> None:
        async def validate(cookie):
            flow._cookie = cookie
            return ([], None)

        flow._validate_cookie = AsyncMock(side_effect=validate)
        flow._async_set_unique_id = AsyncMock()
        flow.async_step_devices = AsyncMock(
            return_value={"type": "form", "step_id": "devices"}
        )

    def _account_input(
        self,
        *,
        store: bool = False,
        browser_url: str = "",
        browser_token: str = "",
        login_id: str = "",
    ) -> dict:
        return {
            CONF_ACCOUNT: "13800138000",
            CONF_HW_PASSWORD: "pw",
            ADVANCED_OPTIONS: {
                CONF_STORE_CREDENTIALS: store,
                CONF_BROWSER_URL: browser_url,
                CONF_BROWSER_TOKEN: browser_token,
                CONF_LOGIN_ID: login_id,
            },
        }

    async def test_user_menu_offers_the_merged_account_path(self):
        result = await self._flow().async_step_user()

        self.assertEqual(result["type"], "menu")
        self.assertEqual(result["menu_options"], ["account", "qr", "paste"])

    async def test_reauth_menu_offers_the_merged_account_path(self):
        flow = self._flow()
        entry = MagicMock()
        entry.data = {CONF_DEVICE_ID: DEVICE_ID, CONF_DEVICE_ID_BRIDGE: BRIDGE_ID}
        entry.unique_id = "huawei_42"
        flow.hass.config_entries.async_get_entry.return_value = entry

        result = await flow.async_step_reauth(entry.data)

        self.assertEqual(
            result["menu_options"], ["reauth_account", "reauth_qr", "reauth_paste"]
        )
        self.assertEqual(flow._device_id, DEVICE_ID)
        self.assertEqual(flow._bridge_device_id, BRIDGE_ID)

    async def test_reauth_remembers_the_login_id_for_the_account_form(self):
        flow = self._flow()
        entry = MagicMock()
        entry.data = {
            CONF_DEVICE_ID: DEVICE_ID,
            CONF_LOGIN_ID: "login-1",
            "cookie": "JSESSIONID=x; USER_ID=42; loginID=login-cookie",
        }
        entry.options = {}
        flow.hass.config_entries.async_get_entry.return_value = entry

        await flow.async_step_reauth(entry.data)

        self.assertEqual(flow._pending_login_id, "login-cookie")
        result = await flow.async_step_reauth_account(None)
        self.assertEqual(result["step_id"], "reauth_account")

    async def test_switching_reauth_path_drops_the_abandoned_account_state(self):
        flow = self._flow()
        flow._credentials_submitted = True
        flow._login_store = True
        flow._login_account = "13800138000"
        flow._login_password = "secret"
        flow._pending_account = "13800138000"
        flow._pending_password = "secret"
        flow._pending_login_id = "login-1"

        result = await flow.async_step_reauth_paste(None)

        self.assertEqual(result["step_id"], "reauth_paste")
        self.assertFalse(flow._credentials_submitted)
        self.assertFalse(flow._login_store)
        self.assertEqual(flow._login_account, "")
        self.assertEqual(flow._login_password, "")
        self.assertEqual(flow._pending_account, "")
        self.assertEqual(flow._pending_password, "")
        self.assertEqual(flow._pending_login_id, "")

    async def test_account_form_has_collapsed_advanced_section_with_defaults(self):
        flow = self._flow()
        result = await flow.async_step_account(None)

        self.assertEqual(result["step_id"], "account")
        validated = result["data_schema"](
            {CONF_ACCOUNT: "a", CONF_HW_PASSWORD: "p", ADVANCED_OPTIONS: {}}
        )
        advanced = validated[ADVANCED_OPTIONS]
        self.assertIs(advanced[CONF_STORE_CREDENTIALS], False)
        self.assertEqual(advanced[CONF_BROWSER_URL], "")
        self.assertEqual(advanced[CONF_BROWSER_TOKEN], "")
        self.assertEqual(advanced[CONF_LOGIN_ID], "")

    async def test_native_login_stores_identity_but_not_an_unsaved_password(self):
        flow = self._flow()
        self._prepare_success(flow)
        result_obj = auth.HuaweiLoginResult(
            cookie="USER_ID=42; token=x",
            device_id=DEVICE_ID,
            bridge_device_id=BRIDGE_ID,
            login_id="login-1",
        )
        with patch.object(auth, "async_login", AsyncMock(return_value=result_obj)):
            result = await flow.async_step_account(self._account_input(store=False))

        self.assertEqual(result["step_id"], "devices")
        self.assertEqual(flow._pending_device_id, DEVICE_ID)
        self.assertEqual(flow._pending_bridge_device_id, BRIDGE_ID)
        self.assertEqual(flow._pending_password, "")
        self.assertEqual(flow._credential_options(), {CONF_STORE_CREDENTIALS: False})

    async def test_saving_credentials_is_explicitly_opt_in(self):
        flow = self._flow()
        self._prepare_success(flow)
        with patch.object(
            auth,
            "async_login",
            AsyncMock(return_value=auth.HuaweiLoginResult(cookie="USER_ID=42; token=x")),
        ):
            await flow.async_step_account(self._account_input(store=True))

        options = flow._credential_options()
        self.assertIs(options[CONF_STORE_CREDENTIALS], True)
        self.assertEqual(options[CONF_ACCOUNT], "13800138000")
        self.assertEqual(options[CONF_HW_PASSWORD], "pw")
        self.assertEqual(options[CONF_BROWSER_URL], "")

    async def test_validate_failure_keeps_the_new_device_id_for_the_retry(self):
        flow = self._flow()
        flow._validate_cookie = AsyncMock(return_value=([], "cannot_connect"))
        flow._async_set_unique_id = AsyncMock()
        flow.async_step_devices = AsyncMock()
        result_obj = auth.HuaweiLoginResult(
            cookie="USER_ID=42; token=x",
            device_id=DEVICE_ID,
            bridge_device_id=BRIDGE_ID,
        )
        with patch.object(auth, "async_login", AsyncMock(return_value=result_obj)):
            result = await flow.async_step_account(self._account_input(store=False))

        self.assertEqual(result["errors"]["base"], "cannot_connect")
        self.assertEqual(flow._device_id, DEVICE_ID)
        self.assertEqual(flow._bridge_device_id, BRIDGE_ID)
        self.assertEqual(flow._pending_device_id, DEVICE_ID)
        flow.async_step_devices.assert_not_awaited()

    async def test_browserless_is_tried_before_native_when_configured(self):
        flow = self._flow()
        self._prepare_success(flow)
        flow.hass.async_create_task = lambda coro: asyncio.create_task(coro)
        browser = AsyncMock(return_value=COOKIE)
        native = AsyncMock()
        with patch(
            "custom_components.huawei_find.config_flow.async_browser_login", browser
        ), patch.object(auth, "async_login", native):
            result = await flow.async_step_account(
                self._account_input(browser_url="http://browser:3000")
            )
            self.assertEqual(result["type"], "progress")
            await flow._login_task
            next_result = await flow.async_step_account(None)
            self.assertEqual(next_result["step_id"], "login_finish")
            final = await flow.async_step_login_finish()

        self.assertEqual(final["step_id"], "devices")
        browser.assert_awaited_once()
        native.assert_not_awaited()

    async def test_unavailable_browserless_falls_back_to_native(self):
        flow = self._flow()
        self._prepare_success(flow)
        flow.hass.async_create_task = lambda coro: asyncio.create_task(coro)
        from custom_components.huawei_find.browser_login import BrowserLoginError

        browser = AsyncMock(side_effect=BrowserLoginError("down", fallback=True))
        native = AsyncMock(
            return_value=auth.HuaweiLoginResult(cookie=COOKIE, login_id="login-1")
        )
        with patch(
            "custom_components.huawei_find.config_flow.async_browser_login", browser
        ), patch.object(auth, "async_login", native):
            await flow.async_step_account(
                self._account_input(browser_url="http://browser:3000")
            )
            await flow._login_task
            result = await flow.async_step_account(None)

        self.assertEqual(result["step_id"], "login_finish")
        browser.assert_awaited_once()
        native.assert_awaited_once()

    async def test_verification_failure_does_not_fall_back_to_native(self):
        flow = self._flow()
        self._prepare_success(flow)
        flow.hass.async_create_task = lambda coro: asyncio.create_task(coro)
        from custom_components.huawei_find.browser_login import BrowserLoginError

        with patch(
            "custom_components.huawei_find.config_flow.async_browser_login",
            AsyncMock(side_effect=BrowserLoginError("verification required")),
        ), patch.object(auth, "async_login", AsyncMock()) as native:
            await flow.async_step_account(
                self._account_input(browser_url="http://browser:3000")
            )
            await flow._login_task
            result = await flow.async_step_account(None)

        self.assertEqual(result["errors"]["base"], "browser_login_failed")
        native.assert_not_awaited()

    async def test_account_choice_reuses_the_first_registered_device(self):
        flow = self._flow()
        self._prepare_success(flow)
        first = auth.HuaweiLoginAccountChoice(
            ["111", "222"], device_id=DEVICE_ID, bridge_device_id=BRIDGE_ID
        )
        second = auth.HuaweiLoginResult(
            cookie="USER_ID=42; token=x",
            device_id=DEVICE_ID,
            bridge_device_id=BRIDGE_ID,
            login_id="111",
        )
        login = AsyncMock(side_effect=[first, second])
        with patch.object(auth, "async_login", login):
            choice = await flow.async_step_account(self._account_input(store=False))
            result = await flow.async_step_account_choice({"login_id": "111"})

        self.assertEqual(choice["step_id"], "account_choice")
        self.assertEqual(flow._device_id, DEVICE_ID)
        self.assertEqual(result["step_id"], "devices")
        self.assertEqual(login.await_args_list[1].kwargs["device_id"], DEVICE_ID)
        self.assertEqual(
            login.await_args_list[1].kwargs["bridge_device_id"], BRIDGE_ID
        )
        self.assertEqual(flow._pending_password, "")

    async def test_device_identity_error_has_its_own_message(self):
        flow = self._flow()
        with patch.object(
            auth,
            "async_login",
            AsyncMock(side_effect=auth.HuaweiLoginDeviceError("rejected")),
        ):
            result = await flow.async_step_account(self._account_input(store=False))

        self.assertEqual(result["errors"]["base"], "device_identity_error")

    async def test_blank_login_session_has_its_own_message(self):
        flow = self._flow()
        with patch.object(
            auth,
            "async_login",
            AsyncMock(side_effect=auth.HuaweiLoginSessionError("blank")),
        ):
            result = await flow.async_step_account(self._account_input(store=False))

        self.assertEqual(result["errors"]["base"], "login_session_failed")

    async def test_wrong_password_is_not_reported_as_a_bad_cookie(self):
        flow = self._flow()
        with patch.object(
            auth,
            "async_login",
            AsyncMock(side_effect=auth.HuaweiLoginAuthError("wrong password")),
        ):
            result = await flow.async_step_account(
                self._account_input(store=False)
            )

        self.assertEqual(result["errors"]["base"], "invalid_credentials")
        self.assertEqual(result["step_id"], "account")

    async def test_reauth_account_finishes_the_reauth_flow(self):
        flow = self._flow()
        self._prepare_success(flow)
        flow._finish_reauth = MagicMock(
            return_value={"type": "abort", "reason": "reauth_successful"}
        )
        with patch.object(
            auth,
            "async_login",
            AsyncMock(return_value=auth.HuaweiLoginResult(cookie="USER_ID=42; token=x")),
        ):
            result = await flow.async_step_reauth_account(
                self._account_input(store=False)
            )

        self.assertEqual(result["reason"], "reauth_successful")
        flow._finish_reauth.assert_called_once()
        flow.async_step_devices.assert_not_awaited()

    async def test_empty_device_selection_is_rejected(self):
        flow = self._flow()
        flow._devices = [{"id": "d1", "name": "Phone", "is_shared": False}]

        result = await flow.async_step_devices(
            {CONF_DEVICES: [], CONF_SCAN_INTERVAL: 15}
        )

        self.assertEqual(result["errors"]["base"], "select_devices")

    async def test_new_entry_title_uses_huayun_and_user_id_tail(self):
        flow = self._flow()
        flow._user_id = "200300081234"
        flow._cookie = "cookie"

        result = await flow.async_step_devices(
            {CONF_DEVICES: ["d1"], CONF_SCAN_INTERVAL: 15}
        )

        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(result["title"], "华为云 (1234)")

    async def test_cookie_without_user_id_is_rejected(self):
        from custom_components.huawei_find import config_flow

        class Client:
            user_id = None

            async def async_get_devices(self):
                return [{"id": "d1"}]

            async def async_close(self):
                return None

        flow = self._flow()
        with patch.object(config_flow, "HuaweiFindClient", return_value=Client()):
            devices, error = await flow._validate_cookie("cookie")

        self.assertIsNone(devices)
        self.assertEqual(error, "invalid_auth")


class ReauthOwnershipTests(unittest.IsolatedAsyncioTestCase):
    def _flow_with_entry(self, cookie_user: str) -> tuple[HuaweiFindConfigFlow, MagicMock]:
        flow = HuaweiFindConfigFlow()
        flow.hass = MagicMock()
        entry = MagicMock()
        entry.unique_id = "huawei_42"
        entry.data = {}
        entry.options = {}
        flow.hass.config_entries.async_get_entry.return_value = entry
        flow.hass.config_entries.async_reload = AsyncMock()
        flow.hass.async_create_task = lambda coro: coro.close()
        flow.context = {"entry_id": "entry-1"}
        flow._cookie = f"USER_ID={cookie_user}; token=x"
        return flow, entry

    def test_reauth_refuses_a_cookie_for_another_account(self):
        flow, entry = self._flow_with_entry("41")

        result = flow._finish_reauth()

        self.assertEqual(result["type"], "abort")
        self.assertEqual(result["reason"], "wrong_account")
        flow.hass.config_entries.async_update_entry.assert_not_called()

    def test_reauth_writes_identity_and_never_the_password_in_data(self):
        flow, entry = self._flow_with_entry("42")
        flow._pending_device_id = DEVICE_ID
        flow._pending_bridge_device_id = BRIDGE_ID
        flow._pending_login_id = "login-1"
        flow._pending_password = "secret"

        result = flow._finish_reauth()

        self.assertEqual(result["reason"], "reauth_successful")
        data = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
        self.assertEqual(data[CONF_DEVICE_ID], DEVICE_ID)
        self.assertEqual(data[CONF_DEVICE_ID_BRIDGE], BRIDGE_ID)
        self.assertEqual(data[CONF_LOGIN_ID], "login-1")
        self.assertNotIn(CONF_HW_PASSWORD, data)

    def test_reauth_keeps_existing_options_when_no_credentials_were_submitted(self):
        flow, entry = self._flow_with_entry("42")
        entry.options = {
            CONF_STORE_CREDENTIALS: True,
            CONF_ACCOUNT: "user",
            CONF_HW_PASSWORD: "pass",
            CONF_BROWSER_URL: "http://browser:3000",
            CONF_BROWSER_TOKEN: "token",
        }

        result = flow._finish_reauth()

        self.assertEqual(result["reason"], "reauth_successful")
        options = flow.hass.config_entries.async_update_entry.call_args.kwargs["options"]
        self.assertEqual(options, entry.options)

    def test_reauth_removes_the_password_when_saving_is_turned_off(self):
        flow, entry = self._flow_with_entry("42")
        entry.options = {
            CONF_STORE_CREDENTIALS: True,
            CONF_ACCOUNT: "user",
            CONF_HW_PASSWORD: "pass",
            CONF_BROWSER_URL: "http://browser:3000",
            CONF_BROWSER_TOKEN: "token",
        }
        flow._credentials_submitted = True
        flow._login_store = False

        result = flow._finish_reauth()

        self.assertEqual(result["reason"], "reauth_successful")
        options = flow.hass.config_entries.async_update_entry.call_args.kwargs["options"]
        self.assertIs(options[CONF_STORE_CREDENTIALS], False)
        self.assertNotIn(CONF_HW_PASSWORD, options)
        self.assertEqual(options[CONF_ACCOUNT], "user")
        self.assertEqual(options[CONF_BROWSER_URL], "http://browser:3000")

    def test_reauth_saves_new_credentials_when_enabled(self):
        flow, entry = self._flow_with_entry("42")
        flow._credentials_submitted = True
        flow._login_store = True
        flow._login_account = "13800138000"
        flow._login_password = "new-pass"
        flow._login_browser_url = "http://browser:3000"
        flow._login_browser_token = "new-token"

        result = flow._finish_reauth()

        self.assertEqual(result["reason"], "reauth_successful")
        options = flow.hass.config_entries.async_update_entry.call_args.kwargs["options"]
        self.assertEqual(options[CONF_ACCOUNT], "13800138000")
        self.assertEqual(options[CONF_HW_PASSWORD], "new-pass")
        self.assertEqual(options[CONF_BROWSER_URL], "http://browser:3000")


class OptionsFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_enabling_auto_login_requires_account_and_password(self):
        flow = HuaweiFindOptionsFlow()
        flow.hass = MagicMock()
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {CONF_DEVICES: ["d1"]}
        entry.options = {
            CONF_STORE_CREDENTIALS: False,
            CONF_GEOCODE_PROVIDER: "auto",
            CONF_SCAN_INTERVAL: 15,
        }
        flow.hass.config_entries.async_get_known_entry.return_value = entry
        flow.handler = "e1"
        flow._available_devices = [{"id": "d1", "name": "Phone", "is_shared": False}]

        result = await flow.async_step_init(
            {
                CONF_GEOCODE_PROVIDER: "auto",
                CONF_AMAP_KEY: "",
                CONF_SCAN_INTERVAL: 15,
                CONF_DEVICES: ["d1"],
                "auto_login": {
                    CONF_STORE_CREDENTIALS: True,
                    CONF_ACCOUNT: "",
                    CONF_HW_PASSWORD: "",
                    CONF_BROWSER_URL: "",
                    CONF_BROWSER_TOKEN: "",
                },
            }
        )

        self.assertEqual(result["type"], "form")
        self.assertEqual(result["errors"]["base"], "auto_login_incomplete")
        flow.hass.config_entries.async_update_entry.assert_not_called()

    async def test_turning_saving_off_removes_the_stored_password(self):
        flow = HuaweiFindOptionsFlow()
        flow.hass = MagicMock()
        entry = MagicMock()
        entry.entry_id = "e1"
        entry.data = {CONF_DEVICES: ["d1"]}
        entry.options = {
            CONF_STORE_CREDENTIALS: True,
            CONF_ACCOUNT: "user",
            CONF_HW_PASSWORD: "pass",
            CONF_BROWSER_URL: "http://browser:3000",
            CONF_BROWSER_TOKEN: "token",
            CONF_GEOCODE_PROVIDER: "auto",
            CONF_SCAN_INTERVAL: 15,
        }
        flow.hass.config_entries.async_get_known_entry.return_value = entry
        flow.hass.config_entries.async_reload = AsyncMock()
        flow.hass.async_create_task = lambda coro: coro.close()
        flow.handler = "e1"
        flow._available_devices = [{"id": "d1", "name": "Phone", "is_shared": False}]

        with patch("custom_components.huawei_find.prune_removed_devices"):
            result = await flow.async_step_init(
                {
                    CONF_GEOCODE_PROVIDER: "auto",
                    CONF_AMAP_KEY: "",
                    CONF_SCAN_INTERVAL: 15,
                    CONF_DEVICES: ["d1"],
                    "auto_login": {
                        CONF_STORE_CREDENTIALS: False,
                        CONF_ACCOUNT: "new-user",
                        CONF_HW_PASSWORD: "new-pass",
                        CONF_BROWSER_URL: "http://new-browser:3000",
                        CONF_BROWSER_TOKEN: "new-token",
                    },
                }
            )

        self.assertEqual(result["type"], "create_entry")
        options = flow.hass.config_entries.async_update_entry.call_args_list[0].kwargs[
            "options"
        ]
        self.assertIs(options[CONF_STORE_CREDENTIALS], False)
        self.assertNotIn(CONF_HW_PASSWORD, options)
        # Without the save switch only the password is withheld; edits to the
        # account and browserless endpoint are still kept for later.
        self.assertEqual(options[CONF_ACCOUNT], "new-user")
        self.assertEqual(options[CONF_BROWSER_URL], "http://new-browser:3000")


class CopyConsistencyTests(unittest.TestCase):
    """Keep the translation files honest about the merged account path."""

    def _load(self, relative: str) -> dict:
        root = Path(__file__).resolve().parents[1]
        return json.loads((root / relative).read_text(encoding="utf-8"))

    def test_account_copy_is_consistent_and_explains_errors(self):
        files = (
            "custom_components/huawei_find/strings.json",
            "custom_components/huawei_find/translations/en.json",
            "custom_components/huawei_find/translations/zh-Hans.json",
        )
        for relative in files:
            with self.subTest(file=relative):
                data = self._load(relative)["config"]
                for step in ("account", "reauth_account"):
                    self.assertNotIn("reset_device", data["step"][step]["data"])
                    self.assertNotIn("device_fp", data["step"][step]["data"])
                self.assertIn("login_session_failed", data["error"])
                self.assertIn("device_identity_error", data["error"])
                identity_error = data["error"]["device_identity_error"].lower()
                self.assertNotIn("reset device", identity_error)
                self.assertNotIn("重置", identity_error)
                reauth = data["step"]["reauth_confirm"]["description"].lower()
                self.assertNotIn("both methods", reauth)
                self.assertNotIn("同一页", reauth)

    def test_the_old_standalone_browser_steps_are_gone(self):
        files = (
            "custom_components/huawei_find/strings.json",
            "custom_components/huawei_find/translations/en.json",
            "custom_components/huawei_find/translations/zh-Hans.json",
        )
        for relative in files:
            with self.subTest(file=relative):
                steps = self._load(relative)["config"]["step"]
                for dead in ("browser", "reauth_browser", "cookie_preview", "reauth_preview"):
                    self.assertNotIn(dead, steps)
                self.assertNotIn("login_options", steps)
                for step in ("account", "reauth_account"):
                    self.assertIn("advanced_options", steps[step]["sections"])
                for key in (
                    "devices_unavailable",
                    "no_devices",
                    "auto_login_incomplete",
                ):
                    self.assertIn(
                        key, self._load(relative)["options"]["error"]
                    )

    def test_reauth_menu_has_no_legacy_form_copy(self):
        files = (
            "custom_components/huawei_find/strings.json",
            "custom_components/huawei_find/translations/en.json",
            "custom_components/huawei_find/translations/zh-Hans.json",
        )
        for relative in files:
            with self.subTest(file=relative):
                step = self._load(relative)["config"]["step"]["reauth_confirm"]
                self.assertIn("menu_options", step)
                self.assertNotIn("data", step)
                self.assertNotIn("data_description", step)


class ReauthMenuOrderTests(unittest.IsolatedAsyncioTestCase):
    """The cheapest path comes first and the legacy form step stays gone."""

    def _flow(self) -> HuaweiFindConfigFlow:
        flow = HuaweiFindConfigFlow()
        flow.hass = MagicMock()
        flow.hass.config_entries.async_get_entry.return_value = None
        return flow

    async def test_reauth_menu_puts_the_account_path_first(self):
        flow = self._flow()
        entry = MagicMock()
        entry.unique_id = "huawei_30086000615961234"
        entry.data = {}
        entry.options = {}
        flow.hass.config_entries.async_get_entry.return_value = entry

        result = await flow.async_step_reauth({CONF_DEVICE_ID: DEVICE_ID})

        self.assertEqual(result["type"], "menu")
        self.assertEqual(result["step_id"], "reauth_confirm")
        self.assertEqual(
            result["menu_options"], ["reauth_account", "reauth_qr", "reauth_paste"]
        )
        self.assertEqual(result["description_placeholders"]["account"], "1234")

    async def test_user_menu_puts_the_account_path_first(self):
        flow = self._flow()

        result = await flow.async_step_user()

        self.assertEqual(result["menu_options"], ["account", "qr", "paste"])

    async def test_reauth_menu_survives_a_redraw_without_entry_data(self):
        flow = self._flow()

        first = await flow.async_step_reauth(None)
        redraw = await flow.async_step_reauth_confirm(None)

        for result in (first, redraw):
            with self.subTest(result=result["step_id"]):
                self.assertEqual(result["type"], "menu")
                self.assertEqual(result["step_id"], "reauth_confirm")

    async def test_every_menu_step_id_has_a_handler_method(self):
        flow = self._flow()
        entry = MagicMock()
        entry.unique_id = "huawei_30086000615961234"
        entry.data = {}
        entry.options = {}
        flow.hass.config_entries.async_get_entry.return_value = entry

        for result in (
            await flow.async_step_user(),
            await flow.async_step_reauth({CONF_DEVICE_ID: DEVICE_ID}),
        ):
            with self.subTest(step_id=result["step_id"]):
                for option in result["menu_options"]:
                    self.assertTrue(
                        hasattr(flow, f"async_step_{option}"),
                        f"no async_step_{option} for the menu",
                    )


class ReauthNoticeTests(unittest.TestCase):
    def _hass(self, language: str):
        hass = MagicMock()
        hass.config.language = language
        return hass

    def test_chinese_notice_lists_the_available_paths(self):
        title, message = reauth_notice_text(
            self._hass("zh-Hans"), "expired", "", False
        )

        self.assertIn("重新授权", title)
        self.assertIn("华为账号密码", message)
        self.assertIn("扫码登录", message)
        self.assertIn("粘贴新 Cookie", message)
        self.assertNotIn("browserless", message)
        self.assertIn("未配置自动重登", message)

    def test_english_notice_follows_the_language_and_reports_the_error(self):
        title, message = reauth_notice_text(self._hass("en"), "expired", "boom", True)

        self.assertIn("re-authentication", title.lower())
        self.assertIn("Automatic re-login failed: boom", message)
        self.assertIn("cloud.huawei.com", message)


class RedrawReturnsToMenuTests(unittest.IsolatedAsyncioTestCase):
    """Reopening a half-filled flow must show the menu again.

    Home Assistant reopens the flow at its current step and closing the dialog
    does not abort it, so every sub-step has to fall back to the menu when it is
    redrawn with no user input.
    """

    def _flow(self, source: str) -> HuaweiFindConfigFlow:
        flow = HuaweiFindConfigFlow()
        flow.hass = MagicMock()
        flow.hass.config_entries.async_get_entry.return_value = None
        flow.context = {"source": source, "entry_id": "abc"}
        return flow

    async def test_reauth_sub_steps_return_to_the_menu(self):
        steps = (
            "async_step_reauth_paste",
            "async_step_reauth_account",
            "async_step_login_finish",
        )
        for step in steps:
            with self.subTest(step=step):
                flow = self._flow("reauth")
                flow.cur_step = {"step_id": step.replace("async_step_", "")}
                result = await getattr(flow, step)(None)
                self.assertEqual(result["type"], "menu")
                self.assertEqual(result["step_id"], "reauth_confirm")

    async def test_add_flow_sub_steps_return_to_the_user_menu(self):
        steps = (
            "async_step_paste",
            "async_step_account",
            "async_step_login_finish",
        )
        for step in steps:
            with self.subTest(step=step):
                flow = self._flow("user")
                flow.cur_step = {"step_id": step.replace("async_step_", "")}
                result = await getattr(flow, step)(None)
                self.assertEqual(result["type"], "menu")
                self.assertEqual(result["step_id"], "user")

    async def test_menu_selection_still_opens_the_sub_step(self):
        """Choosing a menu option also arrives as None; it must not bounce back."""
        flow = self._flow("reauth")
        flow.cur_step = {"step_id": "reauth_confirm"}

        paste = await flow.async_step_reauth_paste(None)
        account = await flow.async_step_reauth_account(None)

        self.assertEqual(paste["step_id"], "reauth_paste")
        self.assertEqual(account["step_id"], "reauth_account")


class BrowserErrorNoteTests(unittest.TestCase):
    def _hass(self, language: str):
        hass = MagicMock()
        hass.config.language = language
        return hass

    def test_empty_when_the_last_attempt_did_not_fail(self):
        self.assertEqual(_browser_error_note(self._hass("zh-Hans"), ""), "")

    def test_chinese_prefix(self):
        text = _browser_error_note(self._hass("zh-Hans"), "timeout")
        self.assertTrue(text.startswith("最近一次错误：timeout"))

    def test_english_prefix(self):
        text = _browser_error_note(self._hass("en"), "timeout")
        self.assertTrue(text.startswith("Last error: timeout"))


class AccountAdvancedCopyTests(unittest.TestCase):
    """The note is prepended by code, so the account form starts with it."""

    def test_account_forms_have_the_error_placeholder_and_advanced_section(self):
        root = Path(__file__).resolve().parents[1]
        for relative in (
            "custom_components/huawei_find/strings.json",
            "custom_components/huawei_find/translations/en.json",
            "custom_components/huawei_find/translations/zh-Hans.json",
        ):
            steps = json.loads((root / relative).read_text(encoding="utf-8"))["config"]["step"]
            with self.subTest(file=relative):
                for step in ("account", "reauth_account"):
                    self.assertTrue(
                        steps[step]["description"].startswith("{error}")
                    )
                    self.assertIn("advanced_options", steps[step]["sections"])
                    for field in (
                        "store_credentials",
                        "browser_url",
                        "browser_token",
                        "login_id",
                    ):
                        self.assertIn(
                            field,
                            steps[step]["sections"]["advanced_options"]["data"],
                        )

    def test_options_section_has_field_labels(self):
        root = Path(__file__).resolve().parents[1]
        for relative in (
            "custom_components/huawei_find/strings.json",
            "custom_components/huawei_find/translations/en.json",
            "custom_components/huawei_find/translations/zh-Hans.json",
        ):
            with self.subTest(file=relative):
                section = json.loads(
                    (root / relative).read_text(encoding="utf-8")
                )["options"]["step"]["init"]["sections"]["auto_login"]
                for field in (
                    "store_credentials",
                    "account",
                    "password",
                    "browser_url",
                    "browser_token",
                ):
                    self.assertIn(field, section["data"])
                    self.assertIn(field, section["data_description"])


if __name__ == "__main__":
    unittest.main()
