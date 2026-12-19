"""Sensor: state shows the address, falling back to "lat, lon"."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, PERCENTAGE
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import (
    HuaweiFindRuntime,
    build_account_device_info,
    build_device_info,
    signal_account,
    signal_update,
)
from .const import (
    GEOCODE_NONE,
    ATTR_ACCURACY,
    ATTR_ADDRESS,
    ATTR_COORD_SYS,
    ATTR_DEVICE_ID,
    ATTR_DEVICE_TIME,
    ATTR_ERROR,
    ATTR_LATITUDE,
    ATTR_LONGITUDE,
    ATTR_SCREEN_LOCKED,
    ATTR_STATUS,
    DOMAIN,
)
from .helpers import battery_components


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime: HuaweiFindRuntime = hass.data[DOMAIN][entry.entry_id]
    entities: list[SensorEntity] = [HuaweiLastAutoLoginSensor(runtime)]
    for device in runtime.devices.values():
        entities.append(HuaweiLocationSensor(runtime, device))
        entities.append(HuaweiBatterySensor(runtime, device))
        entities.append(HuaweiPositionStatusSensor(runtime, device))
        for component in battery_components(device):
            entities.append(HuaweiComponentBatterySensor(runtime, device, component))
        if (
            not device.get("is_shared")
            and str(device.get("per_device_type") or "") == "0"
        ):
            entities.extend(
                (
                    HuaweiNetworkSensor(runtime, device),
                    HuaweiNetworkTypeSensor(runtime, device),
                    HuaweiNetworkSignalSensor(runtime, device),
                )
            )
    async_add_entities(entities)


class HuaweiLastAutoLoginSensor(SensorEntity):
    """Timestamp of the last successful automatic re-login."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "last_auto_login"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_native_value: datetime | None = None

    def __init__(self, runtime: HuaweiFindRuntime) -> None:
        self._runtime = runtime
        self._attr_unique_id = f"{DOMAIN}_{runtime.entry.entry_id}_last_auto_login"
        self._attr_native_value = runtime.last_auto_login_success

    @property
    def device_info(self) -> DeviceInfo:
        return build_account_device_info(self._runtime.entry.entry_id)

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "method": self._runtime.last_auto_login_method,
            "last_login_error": self._runtime.login_error,
            "reauth_requested": self._runtime.reauth_requested,
        }

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_account(self._runtime.entry.entry_id),
                self._handle_account_update,
            )
        )

    @callback
    def _handle_account_update(self) -> None:
        self._attr_native_value = self._runtime.last_auto_login_success
        self.async_write_ha_state()


class HuaweiLocationSensor(SensorEntity):
    """State = address (or "lat, lon" when geocoding is disabled)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_icon = "mdi:map-marker"
    _attr_translation_key = "location"
    _attr_native_value: str | None = None

    def __init__(self, runtime: HuaweiFindRuntime, device: dict) -> None:
        self._runtime = runtime
        self._device = device
        self._attr_unique_id = f"{DOMAIN}_{runtime.entry.entry_id}_{device['id']}_location"
        cached = runtime.results.get(device["id"], {})
        self._attr_extra_state_attributes = self._build_attributes(cached)
        self._attr_native_value = self._format_state(cached)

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

    def _format_state(self, result: dict) -> str | None:
        """Address first; coordinates only when no provider is configured."""
        address = result.get("address")
        if address:
            return str(address)[:250]

        latitude = result.get("latitude")
        longitude = result.get("longitude")
        if latitude is None or longitude is None:
            return None

        if self._runtime.geocode_provider != GEOCODE_NONE:
            return self._address_unavailable_text()
        return f"{latitude:.6f}, {longitude:.6f}"

    def _address_unavailable_text(self) -> str:
        hass = getattr(self, "hass", None)
        language = ""
        if hass is not None:
            language = (hass.config.language or "").lower()
        return "\u5730\u5740\u89e3\u6790\u5931\u8d25" if language.startswith("zh") else "Address unavailable"

    @callback
    def _handle_update(self) -> None:
        result = self._runtime.results.get(self._device["id"], {})
        value = self._format_state(result)
        if value is not None:
            self._attr_native_value = value
        self._attr_extra_state_attributes = self._build_attributes(result)
        self.async_write_ha_state()

    def _build_attributes(self, result: dict) -> dict:
        attrs = {
            ATTR_DEVICE_ID: self._device["id"],
            ATTR_STATUS: result.get("status") or "pending",
            "is_shared": self._device.get("is_shared", False),
            "refreshing": self._device["id"] in self._runtime.refreshing,
        }
        if result.get("latitude") is not None:
            located_at = result.get("located_at")
            attrs.update(
                {
                    ATTR_LATITUDE: result.get("latitude"),
                    ATTR_LONGITUDE: result.get("longitude"),
                    ATTR_ACCURACY: result.get("accuracy"),
                    ATTR_SCREEN_LOCKED: result.get("screen_locked"),
                    ATTR_COORD_SYS: result.get("coordinate_system"),
                    ATTR_DEVICE_TIME: result.get("device_time"),
                    "located_at": located_at.isoformat()
                    if isinstance(located_at, datetime)
                    else located_at,
                    "last_attempt": (
                        result["last_attempt"].isoformat()
                        if isinstance(result.get("last_attempt"), datetime)
                        else result.get("last_attempt")
                    ),
                }
            )
        if result.get("address"):
            attrs[ATTR_ADDRESS] = result["address"]
            attrs["address_stale"] = result.get("address_stale", False)
        if result.get("result_stale") is not None:
            attrs["result_stale"] = bool(result.get("result_stale"))
        if result.get("result_time"):
            attrs["result_time"] = result["result_time"]
            attrs["result_age"] = result.get("result_age")
        if result.get("last_error"):
            attrs[ATTR_ERROR] = result["last_error"]
        return attrs


class HuaweiBatterySensor(SensorEntity):
    """Battery level reported by the Huawei Cloud locate result."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_value: int | None = None

    def __init__(self, runtime: HuaweiFindRuntime, device: dict) -> None:
        self._runtime = runtime
        self._device = device
        self._attr_unique_id = f"{DOMAIN}_{runtime.entry.entry_id}_{device['id']}_battery"
        cached = runtime.results.get(device["id"], {})
        self._attr_native_value = self._value_from(cached)
        if len(battery_components(device)) > 1:
            # Multi-part device: this is the lowest per-part value (see 05 docs).
            self._attr_translation_key = "battery_lowest"
        self._attr_extra_state_attributes = self._build_attributes(cached)

    @staticmethod
    def _build_attributes(result: dict) -> dict:
        batteries = result.get("batteries") or {}
        attrs: dict = {
            "components": {
                name: item.get("percentage")
                for name, item in batteries.items()
                if isinstance(item, dict)
            }
        }
        if len(attrs["components"]) > 1:
            attrs["aggregate"] = "min"
        reported = [
            item.get("reported_at")
            for item in batteries.values()
            if isinstance(item, dict) and item.get("reported_at")
        ]
        if reported:
            attrs["reported_at"] = max(reported)
        if result.get("battery_stale") is not None:
            attrs["stale"] = bool(result.get("battery_stale"))
        return attrs

    @property
    def device_info(self) -> DeviceInfo:
        return build_device_info(self._runtime.entry.entry_id, self._device)

    @staticmethod
    def _value_from(result: dict) -> int | None:
        value = result.get("battery")
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_update(self._runtime.entry.entry_id, self._device["id"]),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        result = self._runtime.results.get(self._device["id"], {})
        value = self._value_from(result)
        if value is not None:
            self._attr_native_value = value
        self._attr_extra_state_attributes = self._build_attributes(result)
        self.async_write_ha_state()


class HuaweiComponentBatterySensor(SensorEntity):
    """Battery of one earbud part (charging case / left bud / right bud)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_value: int | None = None

    def __init__(
        self, runtime: HuaweiFindRuntime, device: dict, component: str
    ) -> None:
        self._runtime = runtime
        self._device = device
        self._component = component
        self._attr_translation_key = f"battery_{component}"
        self._attr_unique_id = (
            f"{DOMAIN}_{runtime.entry.entry_id}_{device['id']}_battery_{component}"
        )
        cached = runtime.results.get(device["id"], {})
        self._attr_native_value = self._value_from(cached)
        self._attr_extra_state_attributes = self._build_attributes(cached)

    @property
    def device_info(self) -> DeviceInfo:
        return build_device_info(self._runtime.entry.entry_id, self._device)

    def _component_result(self, result: dict) -> dict:
        batteries = result.get("batteries") or {}
        item = batteries.get(self._component)
        return item if isinstance(item, dict) else {}

    def _value_from(self, result: dict) -> int | None:
        value = self._component_result(result).get("percentage")
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def _build_attributes(self, result: dict) -> dict:
        item = self._component_result(result)
        attrs: dict = {}
        if item.get("reported_at"):
            attrs["reported_at"] = item["reported_at"]
        if item.get("stale") is not None:
            attrs["stale"] = bool(item.get("stale"))
        if item.get("connect_type") is not None:
            attrs["connect_type"] = item.get("connect_type")
        return attrs

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_update(self._runtime.entry.entry_id, self._device["id"]),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        result = self._runtime.results.get(self._device["id"], {})
        self._attr_native_value = self._value_from(result)
        self._attr_extra_state_attributes = self._build_attributes(result)
        self.async_write_ha_state()


class _HuaweiNetworkSensorBase(SensorEntity):
    """Common plumbing for the owner-phone network sensors."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _suffix = "network"

    def __init__(self, runtime: HuaweiFindRuntime, device: dict) -> None:
        self._runtime = runtime
        self._device = device
        self._attr_unique_id = (
            f"{DOMAIN}_{runtime.entry.entry_id}_{device['id']}_{self._suffix}"
        )
        result = runtime.results.get(device["id"], {})
        self._attr_native_value = self._value_from(result)
        self._attr_extra_state_attributes = self._build_attributes(result)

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

    def _result(self) -> dict:
        return self._runtime.results.get(self._device["id"], {})

    def _value_from(self, result: dict):
        raise NotImplementedError

    @staticmethod
    def _signal_icon(network_type: str | None, signal: int | None) -> str:
        if signal is None:
            return "mdi:network-outline"
        bars = max(0, min(4, int(signal)))
        if network_type == "wifi":
            return "mdi:wifi-strength-outline" if bars == 0 else f"mdi:wifi-strength-{bars}"
        if network_type == "mobile":
            return "mdi:signal-cellular-outline" if bars == 0 else "mdi:signal"
        return "mdi:network-outline"

    @property
    def icon(self) -> str:
        result = self._result()
        return self._signal_icon(result.get("network_type"), result.get("network_signal"))

    @callback
    def _handle_update(self) -> None:
        result = self._result()
        self._attr_native_value = self._value_from(result)
        self._attr_extra_state_attributes = self._build_attributes(result)
        self.async_write_ha_state()

    def _build_attributes(self, result: dict) -> dict:
        return {
            "device_id": self._device["id"],
            "network_type": result.get("network_type"),
            "network_signal": result.get("network_signal"),
            "network_signal_max": result.get("network_signal_max"),
            "network_stale": result.get("network_stale"),
            "status": result.get("status") or "pending",
        }


class HuaweiNetworkSensor(_HuaweiNetworkSensorBase):
    """SSID (Wi-Fi) or network/carrier name."""

    _attr_translation_key = "network"
    _suffix = "network"

    def _value_from(self, result: dict):
        return result.get("network_name")


class HuaweiNetworkTypeSensor(_HuaweiNetworkSensorBase):
    """Wi-Fi vs mobile network, as an enum sensor."""

    _attr_translation_key = "network_type"
    _suffix = "network_type"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["wifi", "mobile"]

    def _value_from(self, result: dict):
        value = result.get("network_type")
        return value if value in self._attr_options else None


class HuaweiNetworkSignalSensor(_HuaweiNetworkSensorBase):
    """Signal bars (0-4) reported by the phone."""

    _attr_translation_key = "network_signal"
    _suffix = "network_signal"

    def _value_from(self, result: dict):
        value = result.get("network_signal")
        return value if isinstance(value, int) else None


class HuaweiPositionStatusSensor(SensorEntity):
    """Status of the last locate attempt (ok / stale / unknown)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "position_status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["ok", "stale", "unknown"]
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:map-marker-check"
    _attr_native_value: str | None = None

    def __init__(self, runtime: HuaweiFindRuntime, device: dict) -> None:
        self._runtime = runtime
        self._device = device
        self._attr_unique_id = (
            f"{DOMAIN}_{runtime.entry.entry_id}_{device['id']}_position_status"
        )
        self._attr_native_value = self._value_from(
            runtime.results.get(device["id"], {})
        )

    @property
    def device_info(self) -> DeviceInfo:
        return build_device_info(self._runtime.entry.entry_id, self._device)

    @staticmethod
    def _value_from(result: dict) -> str:
        if not result:
            return "unknown"
        if result.get("status") != "ok" or result.get("stale") or result.get("result_stale"):
            return "stale"
        return "ok"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_update(self._runtime.entry.entry_id, self._device["id"]),
                self._handle_update,
            )
        )

    @callback
    def _handle_update(self) -> None:
        self._attr_native_value = self._value_from(
            self._runtime.results.get(self._device["id"], {})
        )
        self.async_write_ha_state()
