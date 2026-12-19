"""Automatic re-login orchestration.

A real API request that reports an expired session is the only trigger. This
module tries the configured engines once each, in order: browserless when it is
configured, then the native account login. A replacement cookie is persisted
only after it is proven to belong to this entry. Once the attempt fails this
module asks the user to re-authenticate and sets the runtime latch
(``reauth_requested``), which prevents the next failure from starting another
sign-in attempt.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import auth
from .api import (
    HuaweiFindError,
    cookie_is_usable,
    cookie_login_id,
    cookie_matches_entry,
)
from .browser_login import BrowserLoginError, async_browser_login
from .const import (
    CONF_AUTH_TIME,
    CONF_COOKIE,
    CONF_DEVICE_ID,
    CONF_DEVICE_ID_BRIDGE,
    CONF_LOGIN_ID,
    DOMAIN,
)
from .helpers import _notify_reauth, abort_reauth_flows

_LOGGER = logging.getLogger(__name__)

RECOVERED = "recovered"
FAILED = "failed"
SKIPPED = "skipped"


async def _persist_login(
    hass: HomeAssistant,
    runtime: Any,
    cookie: str,
    *,
    device_id: str | None = None,
    bridge_device_id: str | None = None,
    login_id: str | None = None,
    method: str = "native",
) -> str | None:
    """Apply one fresh session to the running entry.

    Returns ``None`` on success or a short reason the caller can report. The
    entry is only written after the account ownership check, so a wrong
    account can never replace a working cookie.
    """
    if not cookie or not cookie_is_usable(cookie):
        return "the login did not return a usable cookie"
    if not cookie_matches_entry(cookie, runtime.entry.unique_id):
        return "the login returned a different Huawei account"

    try:
        runtime.client.set_cookie(cookie)
    except HuaweiFindError as err:
        return f"the new cookie was rejected: {err}"

    now = dt_util.utcnow()
    data = {
        **runtime.entry.data,
        CONF_COOKIE: cookie,
        CONF_AUTH_TIME: now.isoformat(),
    }
    if device_id:
        data[CONF_DEVICE_ID] = device_id
    if bridge_device_id:
        data[CONF_DEVICE_ID_BRIDGE] = bridge_device_id
    resolved_login_id = (cookie_login_id(cookie) or login_id or "").strip()
    if resolved_login_id:
        data[CONF_LOGIN_ID] = resolved_login_id

    hass.config_entries.async_update_entry(runtime.entry, data=data)
    runtime.reauth_requested = False
    runtime.expiry_warned = False
    runtime.login_error = None
    runtime.last_auto_login_success = now
    runtime.last_auto_login_method = method
    runtime.auth_generation = getattr(runtime, "auth_generation", 0) + 1
    persistent_notification.async_dismiss(
        hass, f"{DOMAIN}_reauth_{runtime.entry.entry_id}"
    )
    persistent_notification.async_dismiss(
        hass, f"{DOMAIN}_expiry_{runtime.entry.entry_id}"
    )
    abort_reauth_flows(hass, runtime.entry)
    return None


def _login_id(runtime: Any) -> str | None:
    """The Huawei ID to select, from the entry or its current cookie."""
    data = runtime.entry.data
    value = cookie_login_id(data.get(CONF_COOKIE, "") or "") or data.get(CONF_LOGIN_ID)
    value = str(value or "").strip()
    return value or None


async def _async_native_login(hass: HomeAssistant, runtime: Any) -> str:
    """Try the pure-Python account login once and persist its result."""
    data = runtime.entry.data
    device_id = str(data.get(CONF_DEVICE_ID) or "").strip() or None
    bridge_id = str(data.get(CONF_DEVICE_ID_BRIDGE) or "").strip() or None
    try:
        result = await auth.async_login(
            runtime.account,
            runtime.password,
            login_id=_login_id(runtime),
            device_id=device_id,
            bridge_device_id=bridge_id,
        )
    except auth.HuaweiLoginAccountChoice:
        runtime.login_error = (
            "the account has several Huawei IDs; re-authenticate to choose one"
        )
        _LOGGER.warning(
            "Automatic account login met an account-choice prompt for %s",
            runtime.entry.title,
        )
        return FAILED
    except (auth.HuaweiLoginError, ValueError) as err:
        runtime.login_error = str(err)
        _LOGGER.warning("Automatic account login failed for %s: %s", runtime.entry.title, err)
        return FAILED

    problem = await _persist_login(
        hass,
        runtime,
        result.cookie,
        device_id=result.device_id,
        bridge_device_id=result.bridge_device_id,
        login_id=result.login_id,
    )
    if problem:
        runtime.login_error = f"native login rejected: {problem}"
        _LOGGER.warning(
            "Automatic account login produced no usable session for %s: %s",
            runtime.entry.title,
            problem,
        )
        return FAILED
    _LOGGER.info("Automatic account login succeeded for %s", runtime.entry.title)
    return RECOVERED


async def async_try_auto_login(
    hass: HomeAssistant,
    runtime: Any,
    reason: str = "",
    generation: int | None = None,
) -> str:
    """Try the configured engines once each and classify the outcome.

    Returns RECOVERED, FAILED (the caller may now ask for re-authentication) or
    SKIPPED (another attempt is already running or the entry is already
    waiting for the user).
    """
    if generation is not None and generation != getattr(runtime, "auth_generation", 0):
        # Another request already recovered the session while this request was
        # in flight. Let the caller retry with the new cookie instead of
        # signing in a second time.
        return RECOVERED
    if runtime.reauth_requested:
        return SKIPPED
    if not (runtime.store_credentials and runtime.account and runtime.password):
        runtime.login_error = None
        _notify_reauth(hass, runtime, reason or "authentication failed")
        return FAILED
    if runtime.login_lock.locked():
        return SKIPPED

    async with runtime.login_lock:
        # A concurrent failure may have completed the previous attempt.
        if generation is not None and generation != getattr(runtime, "auth_generation", 0):
            return RECOVERED
        if runtime.reauth_requested:
            return SKIPPED

        browser_error: str | None = None
        if runtime.browser_url:
            _LOGGER.info(
                "Automatic browserless login attempt for %s (reason=%s)",
                runtime.entry.title,
                reason or "authentication failed",
            )
            try:
                cookie = await async_browser_login(
                    runtime.browser_url,
                    runtime.account,
                    runtime.password,
                    runtime.browser_token,
                )
            except BrowserLoginError as err:
                browser_error = str(err)
                runtime.login_error = f"browserless: {browser_error}"
                kind = getattr(err, "kind", "login_failed")
                _LOGGER.warning(
                    "Automatic browserless login failed for %s: %s",
                    runtime.entry.title,
                    err,
                )
                if kind in {"account_choice", "login_incomplete"} and not _login_id(
                    runtime
                ):
                    runtime.login_error = (
                        f"browserless: {browser_error}; "
                        "no saved Huawei ID is available for the native fallback"
                    )
                    _LOGGER.warning(
                        "Browserless needs a Huawei ID selection for %s, but the "
                        "entry has no saved login_id",
                        runtime.entry.title,
                    )
                    _notify_reauth(hass, runtime, reason or "authentication failed")
                    return FAILED
                if not err.fallback:
                    _notify_reauth(hass, runtime, reason or "authentication failed")
                    return FAILED
                if kind in {"account_choice", "login_incomplete"}:
                    _LOGGER.info(
                        "Browserless needs a Huawei ID selection for %s; trying "
                        "the native login with the saved login_id",
                        runtime.entry.title,
                    )
                else:
                    _LOGGER.info(
                        "Browserless is unavailable for %s; trying the native login",
                        runtime.entry.title,
                    )
            else:
                problem = await _persist_login(
                    hass, runtime, cookie, method="browserless"
                )
                if not problem:
                    _LOGGER.info(
                        "Automatic browserless login succeeded for %s",
                        runtime.entry.title,
                    )
                    return RECOVERED
                runtime.login_error = f"browserless login rejected: {problem}"
                _LOGGER.warning(
                    "Automatic browserless login produced no usable session for %s: %s",
                    runtime.entry.title,
                    problem,
                )
                _notify_reauth(hass, runtime, reason or "authentication failed")
                return FAILED

        outcome = await _async_native_login(hass, runtime)
        if outcome == FAILED and browser_error:
            runtime.login_error = f"browserless: {browser_error}; native: {runtime.login_error}"
        if outcome == FAILED:
            _notify_reauth(hass, runtime, reason or "authentication failed")
        return outcome
