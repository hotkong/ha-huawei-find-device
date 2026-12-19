"""Optional browserless login engine.

The browserless service is one way to turn a Huawei account and password into a
fresh portal cookie. The account flow uses it when a browserless endpoint is
configured; a normal sign-in uses the pure-Python account login. This module
only performs one browserless call -- attempt policy and persistence belong to
``auto_login``. It never logs the password or the cookie value.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import quote

import aiohttp

from .api import HuaweiFindError, cookie_is_usable
from .const import BROWSER_LOGIN_TIMEOUT

LOGIN_CODE = r"""
export default async ({ page }) => {
  const USER = __USERNAME__;
  const PASSWORD = __PASSWORD__;
  const out = { ok: false, url: "", title: "", error: "", needsVerify: false, accountChoice: false, cookieHeader: "" };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  try {
    await page.setViewport({ width: 1280, height: 900 });
    await page.goto("https://cloud.huawei.com/", { waitUntil: "domcontentloaded", timeout: 25000 });

    let frame = null;
    for (let i = 0; i < 10 && !frame; i++) {
      await sleep(1000);
      frame = page.frames().find((f) => f.url().includes("id1.cloud.huawei.com"));
    }
    if (!frame) {
      out.error = "no_login_frame";
      out.url = page.url();
      return out;
    }

    const userInput = await frame.waitForSelector(
      'input[placeholder="Phone/Email/Login ID"], input[placeholder*="Phone"], input[name="username"]',
      { visible: true, timeout: 9000 }
    );
    await userInput.click({ clickCount: 3 });
    await userInput.type(USER, { delay: 30 });

    const pwdInput = await frame.waitForSelector(
      'input[placeholder="Password"], input[placeholder*="密码"], input[type="password"]',
      { visible: true, timeout: 6000 }
    );
    await pwdInput.click({ clickCount: 3 });
    await pwdInput.type(PASSWORD, { delay: 30 });

    try {
      const boxes = await frame.$$("input[type=checkbox]");
      for (const box of boxes) {
        const checked = await box.evaluate((el) => el.checked);
        if (!checked) await box.click().catch(() => {});
      }
    } catch (e) {}

    let clicked = false;
    for (const sel of ["div.hwid-login-btn", ".hwid-btn.hwid-login-btn", "[ht=click_pwdlogin_submitLogin]"]) {
      const btn = await frame.$(sel);
      if (btn) { await btn.click(); clicked = true; break; }
    }
    if (!clicked) await pwdInput.press("Enter");

    const deadline = Date.now() + 35000;
    while (Date.now() < deadline) {
      const cookies = await page.cookies();
      if (cookies.some((c) => c.name === "USER_ID" || c.name === "userId")) break;
      await sleep(700);
    }
    await sleep(2000);

    out.url = page.url();
    out.title = await page.title();
    try {
      const frameText = (await frame.evaluate(() => document.body && document.body.innerText)) || "";
      out.needsVerify = /验证码|安全验证|身份验证|请完成验证|verify code/i.test(String(frameText));
      out.accountChoice = /选择华为账号|选择账号|选择华为 ?ID|choose.*account|select.*account/i.test(String(frameText));
    } catch (e) {}

    const cookies = await page.cookies();
    if (cookies.some((c) => c.name === "USER_ID" || c.name === "userId")) {
      const header = cookies.map((c) => c.name + "=" + c.value).join("; ");
      if (header.length > 20) {
        out.ok = true;
        out.cookieHeader = header;
      }
    }
    if (!out.ok && !out.error) {
      out.error = out.needsVerify
        ? "verification_required"
        : out.accountChoice
          ? "account_choice_required"
          : "login_incomplete";
    }
    return out;
  } catch (e) {
    out.error = String(e).slice(0, 300);
    return out;
  }
};
"""


class BrowserLoginError(HuaweiFindError):
    """Browser login failed (configuration, network, verification, ...)."""

    def __init__(
        self, message: str, *, fallback: bool = False, kind: str = "login_failed"
    ) -> None:
        super().__init__(message)
        # True when the native login may safely be tried: the service could
        # not answer, or browserless could not finish an account-choice /
        # incomplete login. Verification or a rejected credential is not
        # fallback-safe -- retrying would just spend another sign-in attempt.
        self.fallback = fallback
        self.kind = kind


def build_login_code(username: str, password: str) -> str:
    """Render the browserless function with safely quoted credentials."""
    return LOGIN_CODE.replace("__USERNAME__", json.dumps(username)).replace(
        "__PASSWORD__", json.dumps(password)
    )


async def async_browser_login(
    browser_url: str, username: str, password: str, token: str = ""
) -> str:
    """Run one browserless /function login and return the cookie header."""
    url = browser_url.rstrip("/") + f"/function?timeout={BROWSER_LOGIN_TIMEOUT * 1000}"
    if token:
        url += f"&token={quote(token)}"

    timeout = aiohttp.ClientTimeout(total=BROWSER_LOGIN_TIMEOUT + 20)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                url, json={"code": build_login_code(username, password)}
            ) as response:
                if response.status != 200:
                    # Only transport/availability failures may fall through to
                    # the native login. A 4xx is an answer from the service
                    # (bad token, wrong path, bad request), not an outage.
                    fallback = response.status >= 500 or response.status in (408, 429)
                    raise BrowserLoginError(
                        f"browserless returned HTTP {response.status}",
                        fallback=fallback,
                    )
                data: dict[str, Any] = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
        raise BrowserLoginError(
            f"cannot reach browserless: {err}", fallback=True
        ) from err

    if not isinstance(data, dict):
        raise BrowserLoginError(
            "browserless returned an unexpected response", fallback=True
        )

    cookie = str(data.get("cookieHeader") or "")
    if not data.get("ok") or not cookie_is_usable(cookie):
        reason = data.get("error") or "no usable cookie"
        kind = "login_failed"
        fallback = False
        if data.get("needsVerify"):
            reason = f"verification required ({reason})"
            kind = "verification"
        elif data.get("accountChoice") or reason == "account_choice_required":
            kind = "account_choice"
            fallback = True
        elif reason == "login_incomplete":
            kind = "login_incomplete"
            fallback = True
        raise BrowserLoginError(str(reason), fallback=fallback, kind=kind)
    return cookie
