"""Device tracker built from the coordinates returned by Huawei Cloud."""

from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import HuaweiFindRuntime, build_device_info, signal_update
from .const import DOMAIN


def _fix_time(result: dict) -> datetime | None:
    """Absolute time of the fix; the tracker only publishes forward moves."""
    raw = result.get("fix_time") or result.get("result_time")
    if not raw:
        return None
    parsed = dt_util.parse_datetime(str(raw))
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime: HuaweiFindRuntime = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        HuaweiLocationTracker(runtime, device) for device in runtime.devices.values()
    )


class HuaweiLocationTracker(TrackerEntity):
    """One GPS tracker per device; HA derives home/not_home from zones."""

    _attr_has_entity_name = True
    _attr_name = None  # use the device name, e.g. device_tracker.huawei_mate_40_pro
    _attr_source_type = SourceType.GPS
    _attr_entity_category = None  # trackers are diagnostic by default; keep them visible
    _attr_latitude: float | None = None
    _attr_longitude: float | None = None
    _attr_location_accuracy: float = 0

    def __init__(self, runtime: HuaweiFindRuntime, device: dict) -> None:
        self._runtime = runtime
        self._device = device
        self._attr_unique_id = f"{DOMAIN}_{runtime.entry.entry_id}_{device['id']}_tracker"
        # Monotonic publish marker: a replayed/failed/start-of-refresh result
        # carries the same fix time, so it must not touch the tracker (a
        # person entity would otherwise switch back to the old position).
        self._published_fix_time: datetime | None = None
        self._published_coords: tuple[float, float] | None = None
        self._apply_result(runtime.results.get(device["id"], {}), initial=True)

    @property
    def device_info(self) -> DeviceInfo:
        return build_device_info(self._runtime.entry.entry_id, self._device)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_update(self._runtime.entry.entry_id, self._device["id"]),
                self._handle_update,
            )
        )

    def _apply_result(self, result: dict, *, initial: bool = False) -> bool:
        """Apply the result only when it carries a newer fix.

        Returns True when the entity state should be written; refresh
        start/failure/replay updates all keep the previous fix time and are
        ignored, so the tracker stays a pure position source.
        """
        if result.get("latitude") is None:
            return False
        fix_time = _fix_time(result)
        coords = (result["latitude"], result["longitude"])
        if fix_time is not None:
            if (
                not initial
                and self._published_fix_time is not None
                and fix_time <= self._published_fix_time
            ):
                return False
            self._published_fix_time = fix_time
        elif not initial and coords == self._published_coords:
            # Devices without a usable timestamp: only react to real moves.
            return False
        self._published_coords = coords

        self._attr_latitude = result["latitude"]
        self._attr_longitude = result["longitude"]
        accuracy = result.get("accuracy")
        self._attr_location_accuracy = float(accuracy) if accuracy else 0.0

        located_at = result.get("located_at")
        attrs = {
            "device_id": self._device["id"],
            "is_shared": self._device.get("is_shared", False),
            "status": result.get("status") or "pending",
        }
        attrs["coordinate_system"] = result.get("coordinate_system")
        attrs["located_at"] = (
            located_at.isoformat() if isinstance(located_at, datetime) else located_at
        )
        last_attempt = result.get("last_attempt")
        attrs["last_attempt"] = (
            last_attempt.isoformat()
            if isinstance(last_attempt, datetime)
            else last_attempt
        )
        # When the fix was produced by the device/cloud, and whether the
        # cloud replayed a cached result (kept in sync with the location
        # sensor so the tracker does not look fresher than it is).
        attrs["fix_time"] = result.get("fix_time")
        attrs["result_time"] = result.get("result_time")
        attrs["result_age"] = result.get("result_age")
        attrs["device_time"] = result.get("device_time")
        attrs["result_stale"] = bool(result.get("result_stale"))
        if result.get("address"):
            attrs["address"] = result["address"]
        if result.get("last_error"):
            attrs["last_error"] = result["last_error"]
        self._attr_extra_state_attributes = attrs
        return True

    @callback
    def _handle_update(self) -> None:
        if self._apply_result(self._runtime.results.get(self._device["id"], {})):
            self.async_write_ha_state()
