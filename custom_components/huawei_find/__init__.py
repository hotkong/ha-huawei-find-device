"""Huawei Cloud Find Device integration."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from functools import partial
from typing import Any

import voluptuous as vol

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import (
    HuaweiFindAuthError,
    HuaweiFindClient,
    HuaweiFindError,
    cookie_login_id,
)
from .const import (
    CONF_ACCOUNT,
    CONF_AMAP_KEY,
    CONF_BROWSER_TOKEN,
    CONF_BROWSER_URL,
    CONF_COOKIE,
    CONF_DEVICES,
    CONF_GEOCODE_PROVIDER,
    CONF_HW_PASSWORD,
    CONF_HW_USERNAME,
    CONF_LOGIN_ID,
    CONF_SCAN_INTERVAL,
    CONF_STORE_CREDENTIALS,
    DOMAIN,
    ENTRY_TITLE,
    GEOCODE_AUTO,
    SERVICE_REFRESH_COOKIE,
    SERVICE_REFRESH,
    SERVICE_SET_COOKIE,
)
from .coordinator import (  # noqa: F401  (re-exported for platforms and tests)
    _async_auto_refresh,
    _async_locate_with_retry,
    _async_refresh_addresses,
    _async_save_results,
    _distance_m,
    _merge_result,
    _start_auto_refresh,
    async_refresh_device,
    async_ring_device,
    async_stop_ring_device,
    enabled_device_ids,
)
from .helpers import (  # noqa: F401  (re-exported for platforms and tests)
    HuaweiFindRuntime,
    _interval_minutes,
    _make_cookie_listener,
    _notify_reauth,
    build_account_device_info,
    build_device_info,
    device_identifiers,
    prune_removed_devices,
    reauth_notice_text,
    serialize_cookies,
    signal_account,
    signal_update,
    supports_ring,
    supports_stop_ring,
)
from .options import (  # noqa: F401  (re-exported for config flow and tests)
    _async_heartbeat,
    apply_options,
    auth_age_days,
)
from .services import (
    async_handle_refresh_cookie,  # noqa: F401  (registered below)
    async_handle_refresh_service,
    async_handle_set_cookie,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.DEVICE_TRACKER,
]

SERVICE_SCHEMA = vol.Schema(
    {vol.Optional("entry_id"): str, vol.Optional("device_id"): str}
)
SET_COOKIE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_COOKIE): str,
        vol.Optional("entry_id"): str,
    }
)
REFRESH_COOKIE_SCHEMA = vol.Schema(
    {vol.Optional("entry_id"): str, vol.Optional("update", default=True): bool}
)

# The portal pings heartbeatCheck while a browser tab is open; doing the same
# keeps the server-side session alive and rotates CSRFToken.
HEARTBEAT_INTERVAL = timedelta(minutes=5)


def _schedule_initial_refreshes(
    hass: HomeAssistant, runtime: HuaweiFindRuntime
) -> None:
    """Fetch devices that have no cached result yet (first add / newly added)."""
    missing = [
        device_id for device_id in runtime.devices if device_id not in runtime.results
    ]
    if not missing:
        return
    _LOGGER.info(
        "Scheduling initial refresh for %d device(s) without cached results",
        len(missing),
    )
    for device_id in missing:
        task = hass.async_create_task(
            async_refresh_device(hass, runtime, device_id)
        )
        runtime.tasks.add(task)
        task.add_done_callback(runtime.tasks.discard)


def _entry_title_for_migration(title: str) -> str:
    """Replace the old integration-name prefix while keeping any suffix."""
    legacy_title = "Huawei Cloud Find Device"
    if title.startswith(legacy_title):
        return f"{ENTRY_TITLE}{title[len(legacy_title):]}"
    return title


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Upgrade entries created before the unified account login."""
    if entry.version > 2:
        _LOGGER.error(
            "Cannot downgrade Huawei Cloud Find Device entry from version %s",
            entry.version,
        )
        return False

    if entry.version == 1:
        options = dict(entry.options)
        legacy_username = options.pop(CONF_HW_USERNAME, None)
        if legacy_username and not options.get(CONF_ACCOUNT):
            options[CONF_ACCOUNT] = str(legacy_username).strip()
        had_browser_login = bool(
            options.get(CONF_BROWSER_URL)
            and options.get(CONF_ACCOUNT)
            and options.get(CONF_HW_PASSWORD)
        )
        options[CONF_STORE_CREDENTIALS] = had_browser_login
        if not had_browser_login:
            # A v1 options flow could save a password without a browserless
            # endpoint. Auto-login was not possible then, so do not keep the
            # plain-text password after migrating.
            options.pop(CONF_HW_PASSWORD, None)

        data = dict(entry.data)
        if not data.get(CONF_LOGIN_ID):
            login_id = cookie_login_id(data.get(CONF_COOKIE, "") or "")
            if login_id:
                data[CONF_LOGIN_ID] = login_id

        hass.config_entries.async_update_entry(
            entry,
            data=data,
            options=options,
            title=_entry_title_for_migration(entry.title),
            version=2,
        )
        _LOGGER.info(
            "Migrated Huawei Cloud Find Device entry %s to version 2",
            entry.entry_id,
        )

    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Drop the per-entry result cache when the account entry is deleted."""
    store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.results")
    await store.async_remove()
    persistent_notification.async_dismiss(
        hass, f"{DOMAIN}_reauth_{entry.entry_id}"
    )
    persistent_notification.async_dismiss(
        hass, f"{DOMAIN}_expiry_{entry.entry_id}"
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the config entry."""
    # Older versions raised an age-based reminder that could outlive the
    # session it warned about; remove any notification they left behind.
    persistent_notification.async_dismiss(
        hass, f"{DOMAIN}_expiry_{entry.entry_id}"
    )
    client = HuaweiFindClient(
        entry.data.get(CONF_COOKIE, ""),
        cookie_listener=_make_cookie_listener(hass, entry),
    )

    try:
        all_devices = await client.async_get_devices()
    except HuaweiFindAuthError as err:
        await client.async_close()
        has_fallback = bool(
            entry.options.get(CONF_STORE_CREDENTIALS)
            and entry.options.get(CONF_ACCOUNT)
            and entry.options.get(CONF_HW_PASSWORD)
        )
        title, message = reauth_notice_text(hass, str(err), "", has_fallback)
        persistent_notification.async_create(
            hass,
            message,
            title=title,
            notification_id=f"{DOMAIN}_reauth_{entry.entry_id}",
        )
        try:
            entry.async_start_reauth(hass)
        except Exception:  # noqa: BLE001 - never hide the original auth failure
            _LOGGER.warning("Could not start reauth flow for %s", entry.title, exc_info=True)
        raise ConfigEntryAuthFailed(f"Huawei Cloud session expired: {err}") from err
    except HuaweiFindError as err:
        await client.async_close()
        raise ConfigEntryNotReady(f"Cannot connect to Huawei Cloud: {err}") from err

    selected = set(entry.data.get(CONF_DEVICES) or [])
    devices = {
        device["id"]: device
        for device in all_devices
        if not selected or device["id"] in selected
    }
    if not devices:
        await client.async_close()
        raise ConfigEntryNotReady("Huawei Cloud returned no locatable devices")

    store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.results")
    stored = await store.async_load() or {}
    results: dict[str, dict[str, Any]] = {}
    for device_id, item in stored.items():
        if device_id not in devices:
            continue
        if not isinstance(item, dict):
            continue
        saved = dict(item)
        for key in ("located_at", "last_attempt"):
            if saved.get(key):
                parsed = dt_util.parse_datetime(saved[key])
                if parsed is not None:
                    saved[key] = parsed
        results[device_id] = saved

    options = entry.options
    runtime = HuaweiFindRuntime(
        entry=entry,
        client=client,
        devices=devices,
        results=results,
        store=store,
        geocode_provider=options.get(CONF_GEOCODE_PROVIDER, GEOCODE_AUTO),
        amap_key=options.get(CONF_AMAP_KEY, ""),
        browser_url=(options.get(CONF_BROWSER_URL) or "").strip(),
        browser_token=(options.get(CONF_BROWSER_TOKEN) or "").strip(),
        account=(options.get(CONF_ACCOUNT) or "").strip(),
        password=(options.get(CONF_HW_PASSWORD) or "").strip(),
        store_credentials=bool(options.get(CONF_STORE_CREDENTIALS, False)),
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = runtime

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not hass.services.has_service(DOMAIN, SERVICE_REFRESH):
        hass.services.async_register(
            DOMAIN,
            SERVICE_REFRESH,
            partial(async_handle_refresh_service, hass),
            schema=SERVICE_SCHEMA,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_SET_COOKIE,
            partial(async_handle_set_cookie, hass),
            schema=SET_COOKIE_SCHEMA,
        )
        hass.services.async_register(
            DOMAIN,
            SERVICE_REFRESH_COOKIE,
            partial(async_handle_refresh_cookie, hass),
            schema=REFRESH_COOKIE_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )

    async def _heartbeat(_now) -> None:
        await _async_heartbeat(hass, runtime)

    runtime.unsub_heartbeat = async_track_time_interval(
        hass, _heartbeat, HEARTBEAT_INTERVAL
    )

    _start_auto_refresh(
        hass, runtime, _interval_minutes(options.get(CONF_SCAN_INTERVAL))
    )
    _schedule_initial_refreshes(hass, runtime)

    _LOGGER.info(
        "Huawei Cloud Find Device ready with %d device(s): %s",
        len(devices),
        ", ".join(d.get("name", "?") for d in devices.values()),
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        runtime: HuaweiFindRuntime | None = hass.data.get(DOMAIN, {}).pop(
            entry.entry_id, None
        )
        if runtime is not None:
            runtime.unloading = True
            if runtime.unsub_heartbeat is not None:
                runtime.unsub_heartbeat()
            if runtime.auto_refresh_unsub is not None:
                runtime.auto_refresh_unsub()
            pending = [task for task in runtime.tasks if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            await runtime.client.async_close()
    return unloaded
