"""Config flow: sign in with an account, a pasted cookie or a browser, then devices."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import (
    BooleanSelector,
    BooleanSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from . import auth
from .api import (
    HuaweiFindAuthError,
    HuaweiFindClient,
    HuaweiFindError,
    cookie_login_id,
    cookie_matches_entry,
)
from .browser_login import BrowserLoginError, async_browser_login
from .const import (
    CONF_ACCOUNT,
    CONF_AMAP_KEY,
    CONF_AUTH_TIME,
    CONF_BROWSER_TOKEN,
    CONF_BROWSER_URL,
    CONF_DEVICE_ID,
    CONF_DEVICE_ID_BRIDGE,
    CONF_LOGIN_ID,
    CONF_HW_PASSWORD,
    CONF_COOKIE,
    CONF_DEVICES,
    CONF_GEOCODE_PROVIDER,
    CONF_SCAN_INTERVAL,
    CONF_STORE_CREDENTIALS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    ENTRY_TITLE,
    GEOCODE_AMAP,
    GEOCODE_AUTO,
    GEOCODE_HUAWEI,
    GEOCODE_NONE,
    GEOCODE_OSM,
    MAX_SCAN_INTERVAL,
)
from .qr_view import register_qr_views

_LOGGER = logging.getLogger(__name__)

ADVANCED_OPTIONS = "advanced_options"


def _scan_interval_value(value: Any) -> int:
    """Clamp a scan_interval form value into [0, MAX_SCAN_INTERVAL]."""
    if value is None or value == "":
        return DEFAULT_SCAN_INTERVAL
    try:
        return max(0, min(MAX_SCAN_INTERVAL, int(value)))
    except (TypeError, ValueError):
        return DEFAULT_SCAN_INTERVAL


COOKIE_SELECTOR = TextSelector(
    TextSelectorConfig(type=TextSelectorType.TEXT, multiline=True)
)
STEP_USER_SCHEMA = vol.Schema({vol.Required(CONF_COOKIE): COOKIE_SELECTOR})


def _is_chinese(hass: HomeAssistant) -> bool:
    return str(getattr(hass.config, "language", "") or "").lower().startswith("zh")


def _browser_error_note(hass: HomeAssistant, error: str) -> str:
    """Lead-in for the browser form; empty when the last attempt did not fail."""
    if not error:
        return ""
    prefix = "最近一次错误：" if _is_chinese(hass) else "Last error: "
    return f"{prefix}{error}\n\n"


def _account_tail(entry: ConfigEntry | None) -> str:
    """The last four digits of the account id, for the reauth menu copy."""
    unique_id = str(getattr(entry, "unique_id", "") or "")
    tail = unique_id.rsplit("_", 1)[-1]
    return tail[-4:] if len(tail) > 4 else tail


class HuaweiFindConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a Huawei Cloud Find Device entry or re-authorize it."""

    VERSION = 2

    def __init__(self) -> None:
        self._cookie = ""
        self._devices: list[dict[str, Any]] = []
        self._user_id = ""
        self._device_id: str | None = None
        self._bridge_device_id: str | None = None
        self._accounts: list[str] = []
        self._pending_account = ""
        self._pending_password = ""
        self._pending_login_id = ""
        self._pending_device_id: str | None = None
        self._pending_bridge_device_id: str | None = None
        self._login_account = ""
        self._login_password = ""
        self._login_store = False
        self._login_browser_url = ""
        self._login_browser_token = ""
        self._login_error_key: str | None = None
        self._login_error_detail = ""
        self._login_task: Any = None
        self._login_choice_required = False
        self._credentials_submitted = False
        self._account_step_id = "account"
        self._qr_challenge: auth.HuaweiQrChallenge | None = None
        self._qr_task: Any = None
        self._qr_result: auth.HuaweiLoginResult | None = None
        self._qr_error: str | None = None
        self._qr_token = ""
        self._reauth_pending = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> HuaweiFindOptionsFlow:
        return HuaweiFindOptionsFlow()

    # -- helpers ------------------------------------------------------------
    async def _validate_cookie(
        self, cookie: str
    ) -> tuple[list[dict[str, Any]] | None, str | None]:
        try:
            client = HuaweiFindClient(cookie)
        except HuaweiFindError:
            return None, "invalid_auth"
        try:
            devices = await client.async_get_devices()
        except HuaweiFindAuthError:
            return None, "invalid_auth"
        except HuaweiFindError as err:
            _LOGGER.warning("Cannot connect to Huawei Cloud: %s", err)
            return None, "cannot_connect"
        finally:
            self._user_id = client.user_id
            await client.async_close()
        if not self._user_id:
            _LOGGER.warning("Huawei Cloud cookie does not carry a user id")
            return None, "invalid_auth"
        if not devices:
            return None, "no_devices"
        self._cookie = cookie
        self._devices = devices
        login_id = cookie_login_id(cookie)
        if login_id:
            self._pending_login_id = login_id
        return devices, None

    async def _async_set_unique_id(self) -> None:
        if self._user_id:
            await self.async_set_unique_id(f"huawei_{self._user_id}")
            self._abort_if_unique_id_configured()

    def _clear_pending_identity(self) -> None:
        """Drop identity fields that belonged to an abandoned login attempt."""
        self._pending_device_id = None
        self._pending_bridge_device_id = None
        self._pending_login_id = ""

    def _clear_account_login_options(self) -> None:
        """The account flow's options must not follow a QR/paste sign-in."""
        self._credentials_submitted = False
        self._login_store = False
        self._login_browser_url = ""
        self._login_browser_token = ""
        self._login_account = ""
        self._login_password = ""
        self._pending_account = ""
        self._pending_password = ""
        self._login_task = None
        self._login_error_key = None
        self._login_error_detail = ""
        self._login_choice_required = False

    @staticmethod
    def _native_error_key(err: Exception) -> str:
        if isinstance(err, auth.HuaweiLoginThrottled):
            return "rate_limited"
        if isinstance(err, auth.HuaweiLoginCodeRequired):
            return "verification_required"
        if isinstance(err, auth.HuaweiLoginSessionError):
            return "login_session_failed"
        if isinstance(err, (auth.HuaweiLoginDeviceError, ValueError)):
            return "device_identity_error"
        if isinstance(err, auth.HuaweiLoginAuthError):
            return "invalid_credentials"
        return "cannot_connect"

    async def _async_accept_native_result(
        self, result: auth.HuaweiLoginResult
    ) -> str | None:
        """Validate a native login result and keep its identity for later."""
        self._pending_device_id = result.device_id
        self._pending_bridge_device_id = result.bridge_device_id
        # Reuse a repaired/new device identity if the cookie check below fails
        # and the user tries again; otherwise Huawei would register yet another
        # device for the same installation.
        if result.device_id:
            self._device_id = result.device_id
        if result.bridge_device_id:
            self._bridge_device_id = result.bridge_device_id
        if result.login_id:
            self._pending_login_id = result.login_id
        _, error = await self._validate_cookie(result.cookie)
        return error

    async def _async_account_form(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Collect the account credentials and optional login enhancements."""
        self._account_step_id = step_id
        if user_input is None:
            return self._account_form({})
        account = (user_input.get(CONF_ACCOUNT) or "").strip()
        password = user_input.get(CONF_HW_PASSWORD) or ""
        advanced = user_input.get(ADVANCED_OPTIONS)
        if not isinstance(advanced, dict):
            advanced = {}
        defaults = self._login_options_defaults()
        store_credentials = bool(
            advanced.get(
                CONF_STORE_CREDENTIALS, defaults[CONF_STORE_CREDENTIALS]
            )
        )
        browser_url = (
            advanced.get(CONF_BROWSER_URL, defaults[CONF_BROWSER_URL]) or ""
        ).strip()
        browser_token = (
            advanced.get(CONF_BROWSER_TOKEN, defaults[CONF_BROWSER_TOKEN]) or ""
        ).strip()
        login_id = advanced.get(CONF_LOGIN_ID, self._pending_login_id)
        login_id = str(login_id or "").strip()
        self._clear_pending_identity()
        self._pending_account = account
        self._pending_password = password
        self._pending_login_id = login_id
        self._login_account = account
        self._login_password = password
        self._login_store = store_credentials
        self._login_browser_url = browser_url
        self._login_browser_token = browser_token
        self._credentials_submitted = True
        self._login_task = None
        self._login_error_key = None
        self._login_error_detail = ""
        self._login_choice_required = False
        if self._login_browser_url:
            self._login_task = self.hass.async_create_task(
                self._async_login_attempt()
            )
            return self.async_show_progress(
                step_id=step_id,
                progress_action="login",
                progress_task=self._login_task,
            )
        await self._async_login_attempt()
        if self._login_choice_required:
            return await self.async_step_account_choice()
        if self._login_error_key:
            return self._account_form({"base": self._login_error_key})
        return await self._async_complete_login()

    def _account_schema(self) -> vol.Schema:
        defaults = self._login_options_defaults()
        return vol.Schema(
            {
                vol.Required(
                    CONF_ACCOUNT, default=self._pending_account
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT)),
                vol.Required(
                    CONF_HW_PASSWORD, default=self._login_password
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                vol.Optional(ADVANCED_OPTIONS): section(
                    vol.Schema(
                        {
                            vol.Optional(
                                CONF_STORE_CREDENTIALS,
                                default=defaults[CONF_STORE_CREDENTIALS],
                            ): BooleanSelector(BooleanSelectorConfig()),
                            vol.Optional(
                                CONF_BROWSER_URL,
                                default=defaults[CONF_BROWSER_URL],
                            ): TextSelector(
                                TextSelectorConfig(type=TextSelectorType.TEXT)
                            ),
                            vol.Optional(
                                CONF_BROWSER_TOKEN,
                                default=defaults[CONF_BROWSER_TOKEN],
                            ): TextSelector(
                                TextSelectorConfig(type=TextSelectorType.PASSWORD)
                            ),
                            vol.Optional(
                                CONF_LOGIN_ID, default=self._pending_login_id
                            ): TextSelector(
                                TextSelectorConfig(type=TextSelectorType.TEXT)
                            ),
                        }
                    ),
                    {"collapsed": True},
                ),
            }
        )

    def _account_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        detail = self._login_error_detail.strip()
        return self.async_show_form(
            step_id=self._account_step_id,
            data_schema=self._account_schema(),
            errors=errors,
            description_placeholders={
                "error": _browser_error_note(self.hass, detail[:250]) if detail else ""
            },
        )

    def _login_options_defaults(self) -> dict[str, Any]:
        if self._credentials_submitted:
            return {
                CONF_STORE_CREDENTIALS: self._login_store,
                CONF_BROWSER_URL: self._login_browser_url,
                CONF_BROWSER_TOKEN: self._login_browser_token,
            }
        entry = self._reauth_entry()
        options = entry.options if entry else {}
        return {
            CONF_STORE_CREDENTIALS: bool(options.get(CONF_STORE_CREDENTIALS, False)),
            CONF_BROWSER_URL: str(options.get(CONF_BROWSER_URL) or ""),
            CONF_BROWSER_TOKEN: str(options.get(CONF_BROWSER_TOKEN) or ""),
        }

    async def _async_login_attempt(self) -> None:
        """Try browserless first when configured, then the native sign-in."""
        self._login_error_key = None
        self._login_error_detail = ""
        self._login_choice_required = False
        browser_error = ""
        if self._login_browser_url:
            try:
                cookie = await async_browser_login(
                    self._login_browser_url,
                    self._login_account,
                    self._login_password,
                    self._login_browser_token,
                )
            except BrowserLoginError as err:
                browser_error = str(err)
                if not err.fallback:
                    self._login_error_key = "browser_login_failed"
                    self._login_error_detail = browser_error
                    return
            except Exception as err:  # noqa: BLE001 - show any failure in the form
                self._login_error_key = "browser_login_failed"
                self._login_error_detail = f"unexpected error: {err}"
                return
            else:
                _, error = await self._validate_cookie(cookie)
                if error:
                    self._login_error_key = error
                return

        try:
            result = await auth.async_login(
                self._login_account,
                self._login_password,
                login_id=self._pending_login_id or None,
                device_id=self._device_id,
                bridge_device_id=self._bridge_device_id,
            )
        except auth.HuaweiLoginAccountChoice as err:
            self._accounts = list(err.accounts)
            if err.device_id:
                self._device_id = err.device_id
            if err.bridge_device_id:
                self._bridge_device_id = err.bridge_device_id
            self._login_choice_required = True
            return
        except (auth.HuaweiLoginError, ValueError) as err:
            self._login_error_key = self._native_error_key(err)
            detail = str(err)
            if browser_error:
                detail = f"browserless: {browser_error}; native: {detail}"
            self._login_error_detail = detail
            if not isinstance(err, auth.HuaweiLoginThrottled):
                _LOGGER.warning("Huawei account sign-in failed: %s", err)
            return

        error = await self._async_accept_native_result(result)
        if error:
            self._login_error_key = error
            if browser_error:
                self._login_error_detail = f"browserless: {browser_error}"

    async def _async_complete_login(self) -> ConfigFlowResult:
        """Route a validated sign-in to setup or to the reauth finish."""
        self._pending_password = ""
        if self._reauth_pending:
            return self._finish_reauth()
        await self._async_set_unique_id()
        return await self.async_step_devices()

    def _credential_options(self) -> dict[str, Any]:
        """Options to persist for the account login page.

        A one-off browserless sign-in stays out of the entry: only the save
        switch makes the account, password and browserless endpoint durable.
        Turning the switch off explicitly removes the stored password.
        """
        if not self._credentials_submitted:
            return {}
        if not self._login_store:
            return {CONF_STORE_CREDENTIALS: False}
        return {
            CONF_STORE_CREDENTIALS: True,
            CONF_ACCOUNT: self._login_account,
            CONF_HW_PASSWORD: self._login_password,
            CONF_BROWSER_URL: self._login_browser_url,
            CONF_BROWSER_TOKEN: self._login_browser_token,
        }

    def _handle_login_progress(self, step_id: str) -> ConfigFlowResult | None:
        """Keep showing the browserless progress screen until its task ends."""
        if self._login_task is None:
            return None
        if not self._login_task.done():
            return self.async_show_progress(
                step_id=step_id,
                progress_action="login",
                progress_task=self._login_task,
            )
        self._login_task = None
        if self._login_choice_required:
            return self.async_show_progress_done(next_step_id="account_choice")
        if self._login_error_key:
            return self._account_form({"base": self._login_error_key})
        return self.async_show_progress_done(next_step_id="login_finish")

    async def async_step_login_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if not self._cookie:
            return await self._back_to_menu()
        return await self._async_complete_login()

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        progress = self._handle_login_progress("account")
        if progress is not None:
            return progress
        if user_input is None and self._is_redraw("account"):
            return await self._back_to_menu()
        self._reauth_pending = False
        return await self._async_account_form("account", user_input)

    async def async_step_account_choice(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick which of the Huawei IDs bound to the number to sign in as."""
        if user_input is None and self._is_redraw("account_choice"):
            return await self._back_to_menu()
        errors: dict[str, str] = {}
        if user_input is not None:
            self._login_choice_required = False
            try:
                result = await auth.async_login(
                    self._pending_account,
                    self._pending_password,
                    login_id=user_input.get(CONF_LOGIN_ID),
                    device_id=self._device_id,
                    bridge_device_id=self._bridge_device_id,
                )
            except auth.HuaweiLoginThrottled:
                errors["base"] = "rate_limited"
            except auth.HuaweiLoginAccountChoice as err:
                # The bound-account list changed between the two steps; show the
                # updated choices instead of crashing the flow.
                self._accounts = list(err.accounts)
                if err.device_id:
                    self._device_id = err.device_id
                if err.bridge_device_id:
                    self._bridge_device_id = err.bridge_device_id
            except auth.HuaweiLoginCodeRequired:
                errors["base"] = "verification_required"
            except auth.HuaweiLoginSessionError:
                errors["base"] = "login_session_failed"
            except (auth.HuaweiLoginDeviceError, ValueError):
                errors["base"] = "device_identity_error"
            except auth.HuaweiLoginAuthError:
                errors["base"] = "invalid_credentials"
            except auth.HuaweiLoginError as err:
                _LOGGER.warning("Huawei account sign-in failed: %s", err)
                errors["base"] = "cannot_connect"
            else:
                error = await self._async_accept_native_result(result)
                if error:
                    errors["base"] = error
                else:
                    return await self._async_complete_login()

        return self.async_show_form(
            step_id="account_choice",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LOGIN_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=name, label=name)
                                for name in self._accounts
                            ]
                        )
                    )
                }
            ),
            errors=errors,
        )

    # -- QR sign-in ---------------------------------------------------------
    async def _async_qr_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Show a QR code, wait for the phone to confirm it, then sign in."""
        errors: dict[str, str] = {}
        self._reauth_pending = step_id.startswith("reauth")

        if user_input is not None:
            result = self._qr_result
            if result is not None:
                outcome = await self._finish_qr_sign_in(result)
                if isinstance(outcome, str):
                    errors["base"] = outcome
                    self._qr_challenge = None
                    self._qr_token = ""
                else:
                    return outcome
            elif self._qr_error == "expired":
                # The code died before the phone was scanned; hand out a new
                # one right away instead of asking the user to reopen the flow.
                return await self._async_qr_begin(step_id, {"base": "qr_expired"})
            elif self._qr_error:
                errors["base"] = self._qr_error
                self._qr_challenge = None
                self._qr_token = ""
            elif self._qr_task is None:
                # No poller is running for the code on screen; start fresh.
                self._qr_challenge = None
                self._qr_token = ""
            elif not self._qr_task.done():
                errors["base"] = "qr_waiting"

        if self._qr_challenge is None or self._qr_token == "":
            return await self._async_qr_begin(step_id, errors)
        return self._qr_form(step_id, errors)

    async def _async_qr_begin(
        self, step_id: str, errors: dict[str, str]
    ) -> ConfigFlowResult:
        try:
            challenge = await auth.async_qr_login_start(device_id=self._device_id)
        except auth.HuaweiLoginQrExpired:
            errors["base"] = "qr_expired"
            return self._qr_form(step_id, errors)
        except auth.HuaweiLoginError as err:
            _LOGGER.warning("Huawei QR sign-in could not start: %s", err)
            errors["base"] = "cannot_connect"
            return self._qr_form(step_id, errors)

        self._qr_token = ""
        try:
            store = register_qr_views(self.hass)
        except Exception as err:  # noqa: BLE001 - never leave the flow broken
            _LOGGER.warning("Cannot serve the Huawei QR image: %s", err)
            errors["base"] = "cannot_connect"
            return self._qr_form(step_id, errors)

        try:
            token = store.put(challenge.content)
        except Exception as err:  # noqa: BLE001 - never leave the flow broken
            _LOGGER.warning("Cannot render the Huawei QR image: %s", err)
            errors["base"] = "cannot_connect"
            return self._qr_form(step_id, errors)

        self._qr_challenge = challenge
        self._qr_token = token
        self._qr_result = None
        self._qr_error = None
        self._qr_task = self.hass.async_create_task(
            self._async_qr_wait(challenge, token)
        )
        if challenge.device_id:
            self._device_id = challenge.device_id
        return self._qr_form(step_id, errors)

    async def _async_qr_wait(
        self,
        challenge: auth.HuaweiQrChallenge,
        token: str,
    ) -> None:
        """Poll in the background while the flow dialog shows the code."""
        try:
            result = await auth.async_qr_login_wait(
                challenge, timeout=70
            )
        except auth.HuaweiLoginQrExpired:
            if self._qr_token == token:
                self._qr_error = "expired"
            return
        except Exception as err:  # noqa: BLE001 - report, never hang the dialog
            _LOGGER.warning("Huawei QR sign-in failed: %s", err)
            if self._qr_token == token:
                self._qr_error = "cannot_connect"
            return
        # A newer code may have replaced this one while the download ran.
        if self._qr_token != token:
            return
        self._qr_result = result
        self._qr_error = None

    def _qr_form(
        self, step_id: str, errors: dict[str, str]
    ) -> ConfigFlowResult:
        token = self._qr_token
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "qr_image": f"![华为账号扫码](/api/huawei_find/qr/{token}/image)",
            },
        )

    async def _finish_qr_sign_in(
        self, result: auth.HuaweiLoginResult
    ) -> "ConfigFlowResult | str":
        self._qr_challenge = None
        self._qr_task = None
        self._qr_result = None
        self._qr_token = ""
        self._pending_device_id = result.device_id
        self._pending_bridge_device_id = result.bridge_device_id
        if result.device_id:
            self._device_id = result.device_id
        if result.bridge_device_id:
            self._bridge_device_id = result.bridge_device_id
        _, error = await self._validate_cookie(result.cookie)
        if error:
            return error
        if self._reauth_pending:
            return self._finish_reauth()
        await self._async_set_unique_id()
        return await self.async_step_devices()

    async def async_step_qr(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None and self._qr_challenge is None and self._is_redraw(
            "qr"
        ):
            return await self._back_to_menu()
        if user_input is None and not self._is_redraw("qr"):
            self._clear_pending_identity()
            self._clear_account_login_options()
        return await self._async_qr_step("qr", user_input)

    async def async_step_reauth_qr(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if (
            user_input is None
            and self._qr_challenge is None
            and self._is_redraw("reauth_qr")
        ):
            return await self._back_to_menu()
        if user_input is None and not self._is_redraw("reauth_qr"):
            self._clear_pending_identity()
            self._clear_account_login_options()
        return await self._async_qr_step("reauth_qr", user_input)

    # -- initial setup ------------------------------------------------------
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="user", menu_options=["account", "qr", "paste"]
        )

    async def async_step_paste(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None and self._is_redraw("paste"):
            return await self._back_to_menu()
        self._clear_pending_identity()
        self._clear_account_login_options()
        errors: dict[str, str] = {}
        if user_input is not None:
            cookie = (user_input.get(CONF_COOKIE) or "").strip()
            _, error = await self._validate_cookie(cookie)
            if error:
                errors["base"] = error
            else:
                if self._user_id:
                    await self.async_set_unique_id(f"huawei_{self._user_id}")
                    self._abort_if_unique_id_configured()
                return await self.async_step_devices()

        return self.async_show_form(
            step_id="paste", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_devices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            selected = user_input.get(CONF_DEVICES) or []
            if not selected:
                errors["base"] = "select_devices"
            else:
                data: dict[str, Any] = {
                    CONF_COOKIE: self._cookie,
                    CONF_DEVICES: selected,
                    CONF_AUTH_TIME: dt_util.utcnow().isoformat(),
                }
                if self._pending_device_id:
                    data[CONF_DEVICE_ID] = self._pending_device_id
                if self._pending_bridge_device_id:
                    data[CONF_DEVICE_ID_BRIDGE] = self._pending_bridge_device_id
                if self._pending_login_id:
                    data[CONF_LOGIN_ID] = self._pending_login_id
                return self.async_create_entry(
                    title=(
                        f"{ENTRY_TITLE} ({self._user_id[-4:]})"
                        if self._user_id
                        else ENTRY_TITLE
                    ),
                    data=data,
                    options={
                        CONF_SCAN_INTERVAL: _scan_interval_value(
                            user_input.get(CONF_SCAN_INTERVAL)
                        ),
                        **self._credential_options(),
                    },
                )

        options = [
            SelectOptionDict(
                value=device["id"],
                label=(
                    f"{device['name']} "
                    f"({'shared' if device.get('is_shared') else 'own'})"
                ),
            )
            for device in self._devices
        ]
        return self.async_show_form(
            step_id="devices",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DEVICES, default=[d["id"] for d in self._devices]
                    ): SelectSelector(
                        SelectSelectorConfig(options=options, multiple=True)
                    ),
                    vol.Required(
                        CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=MAX_SCAN_INTERVAL,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="min",
                        )
                    ),
                }
            ),
            errors=errors,
        )

    # -- re-authorization ---------------------------------------------------
    def _reauth_entry(self) -> ConfigEntry | None:
        """The entry being re-authorised, when the flow context still has it."""
        context = getattr(self, "context", None) or {}
        return self.hass.config_entries.async_get_entry(context.get("entry_id", ""))

    def _is_redraw(self, step_id: str) -> bool:
        """Whether this call is HA redrawing the step, not a menu selection.

        Both arrive as user_input=None; the difference is cur_step: it
        still points at the menu when the user picked an option, and it
        already points at the step itself when the flow is redrawn.
        """
        current = getattr(self, "cur_step", None) or {}
        return current.get("step_id") == step_id

    async def _back_to_menu(self) -> ConfigFlowResult:
        """Return to the first menu when a sub-step is redrawn without input.

        Home Assistant reopens a flow at its current step and closing the
        dialog does not abort it, so without this the user stays stuck on the
        sub-step they opened last instead of seeing the menu again.
        """
        if self._reauth_pending or (
            getattr(self, "context", None) or {}
        ).get("source") == SOURCE_REAUTH:
            return await self.async_step_reauth_confirm()
        return await self.async_step_user()

    async def async_step_reauth(
        self, entry_data: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._reauth_entry()
        data = entry_data or (entry.data if entry else {})
        self._device_id = str(data.get(CONF_DEVICE_ID) or "").strip() or None
        self._bridge_device_id = (
            str(data.get(CONF_DEVICE_ID_BRIDGE) or "").strip() or None
        )
        self._pending_login_id = str(
            cookie_login_id(data.get(CONF_COOKIE, "") or "")
            or data.get(CONF_LOGIN_ID)
            or ""
        ).strip()
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Render the reauthorization menu.

        Home Assistant redraws a flow by re-invoking the current step with no
        user input, so this method stays side-effect free and always returns
        the menu; it must not do any work that only the first call needs.
        """
        return self.async_show_menu(
            step_id="reauth_confirm",
            menu_options=["reauth_account", "reauth_qr", "reauth_paste"],
            description_placeholders={"account": _account_tail(self._reauth_entry())},
        )

    def _finish_reauth(self) -> ConfigFlowResult:
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if entry is None:
            return self.async_abort(reason="reauth_failed")
        # With an account chooser in the flow a different Huawei ID can be
        # selected; writing that cookie into this entry would silently switch
        # accounts, so the cookie has to belong to it first.
        if not cookie_matches_entry(self._cookie, entry.unique_id):
            return self.async_abort(reason="wrong_account")
        data = {
            **entry.data,
            CONF_COOKIE: self._cookie,
            CONF_AUTH_TIME: dt_util.utcnow().isoformat(),
        }
        if self._pending_device_id:
            data[CONF_DEVICE_ID] = self._pending_device_id
        if self._pending_bridge_device_id:
            data[CONF_DEVICE_ID_BRIDGE] = self._pending_bridge_device_id
        if self._pending_login_id:
            data[CONF_LOGIN_ID] = self._pending_login_id
        options = dict(entry.options)
        if self._credentials_submitted:
            if self._login_store:
                options.update(self._credential_options())
            else:
                options[CONF_STORE_CREDENTIALS] = False
                options.pop(CONF_HW_PASSWORD, None)
        self.hass.config_entries.async_update_entry(
            entry,
            data=data,
            options=options,
        )
        self.hass.async_create_task(
            self.hass.config_entries.async_reload(entry.entry_id)
        )
        return self.async_abort(reason="reauth_successful")

    async def async_step_reauth_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        progress = self._handle_login_progress("reauth_account")
        if progress is not None:
            return progress
        if user_input is None and self._is_redraw("reauth_account"):
            return await self._back_to_menu()
        self._reauth_pending = True
        return await self._async_account_form("reauth_account", user_input)

    async def async_step_reauth_paste(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None and self._is_redraw("reauth_paste"):
            return await self._back_to_menu()
        self._clear_pending_identity()
        self._clear_account_login_options()
        errors: dict[str, str] = {}
        if user_input is not None:
            cookie = (user_input.get(CONF_COOKIE) or "").strip()
            _, error = await self._validate_cookie(cookie)
            if error:
                errors["base"] = error
            else:
                return self._finish_reauth()

        return self.async_show_form(
            step_id="reauth_paste", data_schema=STEP_USER_SCHEMA, errors=errors
        )

class HuaweiFindOptionsFlow(OptionsFlow):
    """Single page: address source, refresh interval and tracked devices."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self.config_entry
        errors: dict[str, str] = {}
        current = dict(entry.options)

        devices = getattr(self, "_available_devices", None)
        if devices is None and not getattr(self, "_devices_failed", False):
            client = HuaweiFindClient(entry.data.get(CONF_COOKIE, ""))
            try:
                devices = await client.async_get_devices()
            except (HuaweiFindAuthError, HuaweiFindError):
                devices = None
                self._devices_failed = True
            finally:
                await client.async_close()
            self._available_devices = devices
        if getattr(self, "_devices_failed", False):
            errors["base"] = "devices_unavailable"

        if user_input is not None:
            selected = user_input.get(CONF_DEVICES)
            auto = user_input.get("auto_login")
            if auto is None:
                # Section omitted (collapsed/untouched): keep existing values
                auto = entry.options
            store_credentials = bool(auto.get(CONF_STORE_CREDENTIALS, False))
            account = (auto.get(CONF_ACCOUNT) or "").strip()
            password = auto.get(CONF_HW_PASSWORD) or ""
            browser_url = (auto.get(CONF_BROWSER_URL) or "").strip()
            browser_token = (auto.get(CONF_BROWSER_TOKEN) or "").strip()
            current = {
                **entry.options,
                CONF_STORE_CREDENTIALS: store_credentials,
                CONF_ACCOUNT: account,
                CONF_HW_PASSWORD: password,
                CONF_BROWSER_URL: browser_url,
                CONF_BROWSER_TOKEN: browser_token,
            }
            if selected is not None and not selected:
                errors["base"] = "no_devices"
            elif store_credentials and not (account and password):
                errors["base"] = "auto_login_incomplete"
            else:
                options = {
                    CONF_GEOCODE_PROVIDER: user_input.get(
                        CONF_GEOCODE_PROVIDER, GEOCODE_AUTO
                    ),
                    CONF_AMAP_KEY: (user_input.get(CONF_AMAP_KEY) or "").strip(),
                    CONF_SCAN_INTERVAL: _scan_interval_value(
                        user_input.get(CONF_SCAN_INTERVAL)
                    ),
                }
                if store_credentials:
                    options.update(
                        {
                            CONF_STORE_CREDENTIALS: True,
                            CONF_ACCOUNT: account,
                            CONF_HW_PASSWORD: password,
                            CONF_BROWSER_URL: browser_url,
                            CONF_BROWSER_TOKEN: browser_token,
                        }
                    )
                else:
                    options[CONF_STORE_CREDENTIALS] = False
                    options.pop(CONF_HW_PASSWORD, None)
                    # The save switch only governs the password/automatic
                    # re-login. Account and browserless fields can still be
                    # edited (or cleared) for prefilling later.
                    for key, value in (
                        (CONF_ACCOUNT, account),
                        (CONF_BROWSER_URL, browser_url),
                        (CONF_BROWSER_TOKEN, browser_token),
                    ):
                        if value:
                            options[key] = value
                self.hass.config_entries.async_update_entry(entry, options=options)

                from . import apply_options, prune_removed_devices

                if selected is not None:
                    prune_removed_devices(self.hass, entry, set(selected))
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_DEVICES: selected}
                    )
                    self.hass.async_create_task(
                        self.hass.config_entries.async_reload(entry.entry_id)
                    )
                elif not apply_options(self.hass, entry, options):
                    self.hass.async_create_task(
                        self.hass.config_entries.async_reload(entry.entry_id)
                    )
                return self.async_create_entry(title="", data=options)

        schema: dict[Any, Any] = {
            vol.Required(
                CONF_GEOCODE_PROVIDER,
                default=current.get(CONF_GEOCODE_PROVIDER, GEOCODE_AUTO),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(
                            value=GEOCODE_AUTO,
                            label="Auto — Huawei → AMap → OSM (recommended)",
                        ),
                        SelectOptionDict(
                            value=GEOCODE_HUAWEI,
                            label="Huawei Map (no key needed)",
                        ),
                        SelectOptionDict(
                            value=GEOCODE_AMAP,
                            label="AMap / Gaode (requires a key)",
                        ),
                        SelectOptionDict(
                            value=GEOCODE_OSM,
                            label="OpenStreetMap (no key)",
                        ),
                        SelectOptionDict(
                            value=GEOCODE_NONE,
                            label="Disabled — coordinates only",
                        ),
                    ]
                )
            ),
            vol.Optional(
                CONF_AMAP_KEY, default=current.get(CONF_AMAP_KEY, "")
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Optional("auto_login"): section(
                vol.Schema(
                    {
                        vol.Optional(
                            CONF_STORE_CREDENTIALS,
                            default=current.get(CONF_STORE_CREDENTIALS, False),
                        ): BooleanSelector(BooleanSelectorConfig()),
                        vol.Optional(
                            CONF_ACCOUNT, default=current.get(CONF_ACCOUNT, "")
                        ): TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT)),
                        vol.Optional(
                            CONF_HW_PASSWORD,
                            default=current.get(CONF_HW_PASSWORD, ""),
                        ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                        vol.Optional(
                            CONF_BROWSER_URL, default=current.get(CONF_BROWSER_URL, "")
                        ): TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT)),
                        vol.Optional(
                            CONF_BROWSER_TOKEN,
                            default=current.get(CONF_BROWSER_TOKEN, ""),
                        ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                    }
                ),
                {
                    "collapsed": not any(
                        current.get(key)
                        for key in (
                            CONF_STORE_CREDENTIALS,
                            CONF_ACCOUNT,
                            CONF_BROWSER_URL,
                        )
                    )
                },
            ),
            vol.Optional(
                CONF_SCAN_INTERVAL,
                default=current.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_SCAN_INTERVAL,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement="min",
                )
            ),
        }

        if devices is not None:
            current_devices = list(
                entry.data.get(CONF_DEVICES) or [d["id"] for d in devices]
            )
            schema[vol.Required(CONF_DEVICES, default=current_devices)] = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(
                            value=device["id"],
                            label=(
                                f"{device['name']} "
                                f"({'shared' if device.get('is_shared') else 'own'})"
                            ),
                        )
                        for device in devices
                    ],
                    multiple=True,
                )
            )

        return self.async_show_form(
            step_id="init", data_schema=vol.Schema(schema), errors=errors
        )
