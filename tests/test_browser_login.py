"""Tests for the browserless login engine."""

import unittest
from unittest.mock import patch

import aiohttp

from custom_components.huawei_find import browser_login as bl
from custom_components.huawei_find.api import cookie_is_usable, cookie_matches_entry
from custom_components.huawei_find.browser_login import build_login_code


class LoginCodeTests(unittest.TestCase):
    def test_credentials_are_json_quoted(self):
        code = build_login_code('139"0000', "p@ss\\word")
        self.assertIn('const USER = "139\\"0000";', code)
        self.assertIn('const PASSWORD = "p@ss\\\\word";', code)
        self.assertNotIn("__USERNAME__", code)
        self.assertNotIn("__PASSWORD__", code)

    def test_code_targets_huawei_login_frame(self):
        code = build_login_code("u", "p")
        self.assertIn("cloud.huawei.com", code)
        self.assertIn("id1.cloud.huawei.com", code)
        self.assertIn("USER_ID", code)


class CookieUsabilityTests(unittest.TestCase):
    def test_complete_cookie_is_usable(self):
        self.assertTrue(
            cookie_is_usable("JSESSIONID=x; CSRFToken=t; USER_ID=123; other=1")
        )

    def test_csrf_alias_is_usable(self):
        self.assertTrue(
            cookie_is_usable("HWWAFSESID=x; hicloud_csrf=t; userId=123")
        )

    def test_missing_parts_are_rejected(self):
        self.assertFalse(cookie_is_usable("JSESSIONID=x; USER_ID=123"))
        self.assertFalse(cookie_is_usable("CSRFToken=t; USER_ID=123"))
        self.assertFalse(cookie_is_usable(""))


class _Response:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        return self._payload


class _Session:
    payload = None
    status = 200
    error = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def post(self, *args, **kwargs):
        if self.error is not None:
            raise self.error
        return _Response(self.payload, self.status)


class BrowserLoginTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _Session.payload = {
            "ok": True,
            "cookieHeader": "JSESSIONID=x; CSRFToken=t; USER_ID=1",
        }
        _Session.status = 200
        _Session.error = None

    async def _run(self):
        with patch.object(bl.aiohttp, "ClientSession", _Session):
            return await bl.async_browser_login(
                "http://browser:3000", "user", "pass", "token"
            )

    async def test_success_returns_the_cookie(self):
        cookie = await self._run()
        self.assertIn("JSESSIONID=x", cookie)

    async def test_http_failure_is_marked_available_for_fallback(self):
        for status in (408, 429, 500, 503):
            with self.subTest(status=status):
                _Session.status = status
                with self.assertRaises(bl.BrowserLoginError) as caught:
                    await self._run()
                self.assertTrue(caught.exception.fallback)

    async def test_http_client_error_is_not_marked_for_fallback(self):
        for status in (400, 401, 403, 404):
            with self.subTest(status=status):
                _Session.status = status
                with self.assertRaises(bl.BrowserLoginError) as caught:
                    await self._run()
                self.assertFalse(caught.exception.fallback)

    async def test_transport_failure_is_marked_for_fallback(self):
        _Session.error = aiohttp.ClientError("dns failure")
        with self.assertRaises(bl.BrowserLoginError) as caught:
            await self._run()
        self.assertTrue(caught.exception.fallback)

    async def test_verification_failure_is_not_marked_for_fallback(self):
        _Session.payload = {"ok": False, "needsVerify": True, "error": "verify"}
        with self.assertRaises(bl.BrowserLoginError) as caught:
            await self._run()
        self.assertFalse(caught.exception.fallback)
        self.assertEqual(caught.exception.kind, "verification")
        self.assertIn("verification", str(caught.exception))

    async def test_account_choice_is_marked_for_the_native_fallback(self):
        for payload in (
            {"ok": False, "accountChoice": True, "error": "account_choice_required"},
            {"ok": False, "error": "account_choice_required"},
        ):
            with self.subTest(payload=payload):
                _Session.payload = payload
                with self.assertRaises(bl.BrowserLoginError) as caught:
                    await self._run()
                self.assertTrue(caught.exception.fallback)
                self.assertEqual(caught.exception.kind, "account_choice")

    async def test_login_incomplete_is_marked_for_the_native_fallback(self):
        _Session.payload = {"ok": False, "error": "login_incomplete"}
        with self.assertRaises(bl.BrowserLoginError) as caught:
            await self._run()
        self.assertTrue(caught.exception.fallback)
        self.assertEqual(caught.exception.kind, "login_incomplete")


class CookieOwnershipTests(unittest.TestCase):
    def test_matching_account(self):
        self.assertTrue(
            cookie_matches_entry("JSESSIONID=x; CSRFToken=t; USER_ID=42", "huawei_42")
        )

    def test_other_account(self):
        self.assertFalse(
            cookie_matches_entry("JSESSIONID=x; CSRFToken=t; USER_ID=41", "huawei_42")
        )

    def test_unknown_entry_id_is_not_blocked(self):
        self.assertTrue(cookie_matches_entry("JSESSIONID=x; CSRFTOKEN=t; USER_ID=1", None))


if __name__ == "__main__":
    unittest.main()
