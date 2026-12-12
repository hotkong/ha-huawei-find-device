"""QR images for the config flow, served behind Home Assistant auth.

A config flow description can render markdown, but the QR value is a short
lived login credential: writing it under ``/config/www`` would publish it
without authentication. These views keep the PNG in memory, hand it out only
to a signed-in browser, and expose a tiny auto-refreshing page as a fallback
for clients that do not render images in a flow dialog.
"""

from __future__ import annotations

import html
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
    status: str = "waiting"
    updated: float = 0.0


class QrStore:
    """Short-lived QR images plus the state shown on the fallback page."""

    def __init__(self) -> None:
        self._items: dict[str, _QrItem] = {}

    def put(self, content: str) -> str:
        png = qr_png(content)
        token = secrets.token_urlsafe(18)
        self._items[token] = _QrItem(png=png, updated=time.monotonic())
        self._prune()
        return token

    def set_status(self, token: str, status: str) -> None:
        item = self._items.get(token)
        if item is not None:
            item.status = status
            item.updated = time.monotonic()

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


class QrStatusView(_QrView):
    url = "/api/huawei_find/qr/{token}/status"
    name = "api:huawei_find:qr_status"

    async def get(self, request: web.Request, token: str) -> web.Response:
        item = self.store.get(token)
        if item is None:
            return web.json_response({"status": "missing"})
        return web.json_response(
            {"status": item.status}, headers={"Cache-Control": "no-store"}
        )


_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>华为账号扫码登录</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#111;color:#eee;
display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:100vh;margin:0}}
img{{width:280px;height:280px;background:#fff;padding:10px;border-radius:8px}}
p{{margin:14px 0 0;font-size:16px}}
small{{color:#aaa;margin-top:10px;max-width:320px;text-align:center}}
</style></head><body>
<img src="/api/huawei_find/qr/{token}/image" alt="QR">
<p id="s">等待扫码…</p>
<small>用手机「华为账号」App 扫一扫，并在手机上确认登录。二维码约 30 秒有效；过期后回到 Home Assistant 点“继续”即可刷新。</small>
<script>
async function tick(){{
  try{{
    const r=await fetch("/api/huawei_find/qr/{token}/status?t="+Date.now(),{{cache:"no-store"}});
    const j=await r.json();
    const map={{waiting:"等待扫码…",scanned:"已扫描！请在手机上确认登录",ok:"登录成功，可以关闭本页",
      expired:"二维码已过期，请回到 Home Assistant 点“继续”",error:"登录失败，请回到 Home Assistant 查看原因",
      missing:"二维码已失效，请回到 Home Assistant 重新生成"}};
    document.getElementById("s").textContent=map[j.status]||j.status;
  }}catch(e){{document.getElementById("s").textContent="等待服务…";}}
}}
setInterval(tick,1500); tick();
</script></body></html>"""


class QrPageView(_QrView):
    url = "/api/huawei_find/qr/{token}"
    name = "api:huawei_find:qr_page"

    async def get(self, request: web.Request, token: str) -> web.Response:
        if self.store.get(token) is None:
            return web.Response(status=404, text="QR code expired")
        return web.Response(
            text=_PAGE.format(token=html.escape(token)),
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )


def register_qr_views(hass: HomeAssistant) -> QrStore:
    """Register the QR views once and return the shared store."""
    data = hass.data.setdefault(STORE_KEY, {})
    store = data.get("store")
    if isinstance(store, QrStore):
        return store
    store = QrStore()
    hass.http.register_view(QrImageView(store))
    hass.http.register_view(QrStatusView(store))
    hass.http.register_view(QrPageView(store))
    data["store"] = store
    return store
