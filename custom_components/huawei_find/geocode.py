"""Optional reverse geocoding of WGS-84 coordinates.

The Huawei Cloud find-device API only returns coordinates, so a readable
address has to come from a third-party service. Three providers are supported
and can be selected in the integration options:

    - huawei (Huawei map service embedded in the portal, no key)
    - amap   (AMap / Gaode web service, requires a key, best CN coverage)
    - osm    (OpenStreetMap Nominatim, no key, coarser CN coverage)

Huawei and AMap return their address text big-region first without separators,
so both are rebuilt from their structured components into the same
small-region-first, comma-separated form Nominatim uses.

Results are cached by rounded coordinates and OSM requests are serialised to
respect the Nominatim usage policy (max 1 request per second).
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import wgs84_to_gcj02
from .const import (
    GEOCODE_AMAP,
    GEOCODE_AUTO,
    GEOCODE_CACHE_TTL,
    GEOCODE_HUAWEI,
    GEOCODE_OSM,
    HUAWEI_GEOCODE_KEY,
    HUAWEI_GEOCODE_URL,
    OSM_MIN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

AMAP_URL = "https://restapi.amap.com/v3/geocode/regeo"
OSM_URL = "https://nominatim.openstreetmap.org/reverse"
_TIMEOUT = aiohttp.ClientTimeout(total=15)

_OSM_LOCK = asyncio.Lock()
_osm_last_request = 0.0
_CACHE: dict[tuple[str, str], tuple[str, float]] = {}
_CACHE_MAX_ENTRIES = 256


async def async_reverse_geocode(
    hass: HomeAssistant,
    provider: str,
    api_key: str,
    latitude: float,
    longitude: float,
) -> str | None:
    """Return a readable address, or None on failure (never blocks locating)."""
    if provider == GEOCODE_AMAP and not api_key:
        return None
    if provider not in (
        GEOCODE_AMAP,
        GEOCODE_AUTO,
        GEOCODE_HUAWEI,
        GEOCODE_OSM,
    ):
        return None

    # ~110 m precision is enough for an address and dramatically reduces calls
    cache_key = (provider, f"{latitude:.3f},{longitude:.3f}")
    cached = _CACHE.get(cache_key)
    if cached is not None and time.monotonic() - cached[1] < GEOCODE_CACHE_TTL:
        return cached[0]

    # AUTO walks the chain once per provider; explicit providers retry once.
    attempts = 1 if provider == GEOCODE_AUTO else 2
    for candidate in _provider_chain(provider, api_key):
        address = await _query_with_retry(
            hass, candidate, api_key, latitude, longitude, attempts
        )
        if address:
            _prune_cache()
            _CACHE[cache_key] = (address, time.monotonic())
            return address
    return None


def _provider_chain(provider: str, api_key: str) -> list[str]:
    """Providers to try, in priority order."""
    if provider != GEOCODE_AUTO:
        return [provider]
    chain = [GEOCODE_HUAWEI]
    if api_key:
        chain.append(GEOCODE_AMAP)
    chain.append(GEOCODE_OSM)
    return chain


async def _query_with_retry(
    hass: HomeAssistant,
    provider: str,
    api_key: str,
    latitude: float,
    longitude: float,
    attempts: int,
) -> str | None:
    for attempt in range(attempts):
        if provider == GEOCODE_HUAWEI:
            address = await _huawei(hass, latitude, longitude)
        elif provider == GEOCODE_AMAP:
            address = await _amap(hass, api_key, latitude, longitude)
        else:
            address = await _osm(hass, latitude, longitude)
        if address:
            return address
        if attempt < attempts - 1:
            await asyncio.sleep(1.5)
    return None


def _trim_cache() -> None:
    """Drop the oldest entries once the cache exceeds its bound."""
    while len(_CACHE) > _CACHE_MAX_ENTRIES:
        oldest = min(_CACHE, key=lambda key: _CACHE[key][1])
        _CACHE.pop(oldest, None)


def _prune_cache() -> None:
    if len(_CACHE) < _CACHE_MAX_ENTRIES:
        return
    now = time.monotonic()
    for key in [k for k, (_, ts) in _CACHE.items() if now - ts >= GEOCODE_CACHE_TTL]:
        _CACHE.pop(key, None)


_ADDRESS_PLACEHOLDER = "直辖村级区划"


def _clean_part(value: Any) -> str:
    """Normalise one address component (AMap reports absent fields as [])."""
    if isinstance(value, list):
        value = value[0] if value else ""
    if value is None:
        return ""
    return str(value).strip().strip(" ,，、")


def _join_address(parts: list[str]) -> str | None:
    """Join address parts small-to-large, dropping empties and exact duplicates."""
    ordered: list[str] = []
    for part in parts:
        if part and part not in ordered:
            ordered.append(part)
    return ", ".join(ordered) or None


def _strip_admin_prefix(text: str, levels: list[str]) -> str:
    """Remove the big-to-small administrative prefix, leaving the finest part."""
    remainder = text
    for level in levels:
        if level and remainder.startswith(level):
            remainder = remainder[len(level) :]
    return remainder.strip(" ,，、")


def _reverse_comma_segments(text: str) -> str | None:
    """Reverse an already comma-separated big-to-small description."""
    segments = [segment.strip() for segment in re.split(r"[,，、]", text)]
    segments = [segment for segment in segments if segment]
    if len(segments) < 2:
        return None
    return ", ".join(reversed(segments))


def _compose_huawei_address(description: Any, component: Any) -> str | None:
    """Rebuild Huawei's one-line address as small-region-first, comma separated.

    ``addressDescription`` is built as country + province + city + district +
    township + detail without separators. The structured ``addressComponent``
    lets us strip that prefix and put the detail first instead of parsing the
    free-form text. Overseas descriptions already contain separators (for
    example ``日本, 东京都, 东京``), so for those only the order is reversed.
    """
    text = _clean_part(description)
    if not text:
        return None
    component = component if isinstance(component, dict) else {}

    country_code = _clean_part(component.get("countryCode")).upper()
    if country_code and country_code != "CN":
        return _reverse_comma_segments(text) or text

    levels = [
        _clean_part(component.get("countryName")),
        _clean_part(component.get("adminLevel1")),
        _clean_part(component.get("adminLevel2")),
        _clean_part(component.get("adminLevel3")),
        _clean_part(component.get("adminLevel4")),
    ]
    detail = _strip_admin_prefix(text, levels)
    township = levels[4]
    if _ADDRESS_PLACEHOLDER in township:
        township = ""
    return _join_address(
        [detail, township, levels[3], levels[2], levels[1], levels[0]]
    )


def _compose_amap_address(formatted: Any, component: Any) -> str | None:
    """Rebuild AMap's formatted_address as small-region-first, comma separated."""
    text = _clean_part(formatted)
    if not text:
        return None
    component = component if isinstance(component, dict) else {}

    levels = [
        _clean_part(component.get("country")),
        _clean_part(component.get("province")),
        _clean_part(component.get("city")),
        _clean_part(component.get("district")),
        _clean_part(component.get("township")),
    ]
    detail = _strip_admin_prefix(text, levels)
    township = levels[4]
    if _ADDRESS_PLACEHOLDER in township:
        township = ""
    return _join_address(
        [detail, township, levels[3], levels[2], levels[1], levels[0]]
    )


async def _amap(
    hass: HomeAssistant, api_key: str, latitude: float, longitude: float
) -> str | None:
    # AMap expects GCJ-02, the integration stores WGS-84
    gcj_lng, gcj_lat = wgs84_to_gcj02(longitude, latitude)
    session = async_get_clientsession(hass)
    params = {
        "key": api_key,
        "location": f"{gcj_lng:.6f},{gcj_lat:.6f}",  # AMap expects lng,lat
        "extensions": "base",
        "radius": 200,
    }
    try:
        async with session.get(AMAP_URL, params=params, timeout=_TIMEOUT) as response:
            data = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        _LOGGER.debug("AMap reverse geocode request failed: %s", err)
        return None

    if not isinstance(data, dict):
        _LOGGER.debug("AMap reverse geocode returned an unexpected payload")
        return None
    if str(data.get("status")) != "1":
        _LOGGER.debug("AMap reverse geocode error: %s", data.get("info"))
        return None

    regeocode = data.get("regeocode") or {}
    if not isinstance(regeocode, dict):
        return None
    return _compose_amap_address(
        regeocode.get("formatted_address"), regeocode.get("addressComponent")
    )


async def _osm(hass: HomeAssistant, latitude: float, longitude: float) -> str | None:
    """Query Nominatim, never faster than one request per OSM_MIN_INTERVAL."""
    global _osm_last_request

    session = async_get_clientsession(hass)
    params = {
        "format": "jsonv2",
        "lat": f"{latitude:.6f}",
        "lon": f"{longitude:.6f}",
        "zoom": 18,
        "accept-language": "zh-CN,zh,en",
    }
    headers = {"User-Agent": "HomeAssistant-huawei_find/0.10.1"}

    async with _OSM_LOCK:
        wait = OSM_MIN_INTERVAL - (time.monotonic() - _osm_last_request)
        if wait > 0:
            await asyncio.sleep(wait)
        _osm_last_request = time.monotonic()
        try:
            async with session.get(
                OSM_URL, params=params, headers=headers, timeout=_TIMEOUT
            ) as response:
                data = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.debug("OSM reverse geocode request failed: %s", err)
            return None

    if not isinstance(data, dict):
        _LOGGER.debug("OSM reverse geocode returned an unexpected payload")
        return None
    if "error" in data:
        _LOGGER.debug("OSM reverse geocode error: %s", data["error"])
        return None
    return data.get("display_name") or None


async def _huawei(
    hass: HomeAssistant, latitude: float, longitude: float
) -> str | None:
    """Reverse geocode with Huawei's own map service (used by the portal)."""
    # Huawei map service expects GCJ-02, the integration stores WGS-84
    gcj_lng, gcj_lat = wgs84_to_gcj02(longitude, latitude)
    session = async_get_clientsession(hass)
    payload = {
        "location": {"latitude": gcj_lat, "longitude": gcj_lng},
        "language": "zh-CN",
        "isExtension": True,
        "isExtendedAoi": True,
        "sortBy": 0,
        "requestId": f"01100_02_{int(time.time())}_{random.randint(0, 99999999):08d}",
    }
    try:
        async with session.post(
            HUAWEI_GEOCODE_URL,
            params={"key": HUAWEI_GEOCODE_KEY},
            json=payload,
            timeout=_TIMEOUT,
        ) as response:
            data = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        _LOGGER.debug("Huawei reverse geocode request failed: %s", err)
        return None

    if not isinstance(data, dict):
        _LOGGER.debug("Huawei reverse geocode returned an unexpected payload")
        return None
    if str(data.get("returnCode")) != "0":
        _LOGGER.debug("Huawei reverse geocode error: %s", data.get("returnCode"))
        return None
    return _compose_huawei_address(
        data.get("addressDescription"), data.get("addressComponent")
    )
