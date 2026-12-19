"""QR images for the config flow, served behind Home Assistant auth.

The QR value is a short-lived login credential. Writing it under
``/config/www`` would publish it without authentication; this view keeps the
PNG in memory and hands it out only through an unguessable, short-lived token.
"""

from __future__ import annotations

import io
import secrets
import time
from dataclasses import dataclass

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

try:  # pragma: no cover - the dependency is declared in manifest.json
    import segno
except ImportError:  # pragma: no cover
    segno = None

STORE_KEY = "huawei_find_qr"
_TTL = 300
_MAX_ITEMS = 8


@dataclass(slots=True)
class _QrItem:
    png: bytes
    updated: float = 0.0


class QrStore:
    """Short-lived QR images."""

    def __init__(self) -> None:
        self._items: dict[str, _QrItem] = {}

    def put(self, content: str) -> str:
        png = qr_png(content)
        token = secrets.token_urlsafe(18)
        self._items[token] = _QrItem(png=png, updated=time.monotonic())
        self._prune()
        return token

    def get(self, token: str) -> _QrItem | None:
        self._prune()
        return self._items.get(token)

    def _prune(self) -> None:
        cutoff = time.monotonic() - _TTL
        for token, item in list(self._items.items()):
            if item.updated < cutoff:
                self._items.pop(token, None)
        while len(self._items) > _MAX_ITEMS:
            oldest = min(self._items, key=lambda key: self._items[key].updated)
            self._items.pop(oldest, None)


def qr_png(content: str) -> bytes:
    """Render the QR value the portal handed out as a PNG."""
    if segno is None:  # pragma: no cover - declared dependency
        raise RuntimeError("segno is required for QR sign-in")
    buffer = io.BytesIO()
    segno.make(content, error="m").save(buffer, kind="png", scale=6, border=2)
    return buffer.getvalue()


class _QrView(HomeAssistantView):
    # The unguessable token is the capability: it is handed only to the signed-in
    # user who opened the flow, never listed, and pruned after a few minutes.
    # HA's auth header is not sent for <img> requests, so requiring it here would
    # make the QR unloadable in the config dialog.
    requires_auth = False

    def __init__(self, store: QrStore) -> None:
        self.store = store


class QrImageView(_QrView):
    url = "/api/huawei_find/qr/{token}/image"
    name = "api:huawei_find:qr_image"

    async def get(self, request: web.Request, token: str) -> web.Response:
        item = self.store.get(token)
        if item is None:
            return web.Response(status=404)
        return web.Response(
            body=item.png,
            content_type="image/png",
            headers={"Cache-Control": "no-store"},
        )


def register_qr_views(hass: HomeAssistant) -> QrStore:
    """Register the QR image view once and return the shared store."""
    data = hass.data.setdefault(STORE_KEY, {})
    store = data.get("store")
    if isinstance(store, QrStore):
        return store
    store = QrStore()
    hass.http.register_view(QrImageView(store))
    data["store"] = store
    return store
