"""QR-code sign-in: the code, the poll, and the flow around them.

The QR flow was reverse engineered from the portal's own login page:
``DimensionalCode/getqrInfo`` returns the string to render plus a ``qrToken``;
``DimensionalCode/async`` is polled with that token (``103000202`` means
scanned, ``103000201`` expired, ``0`` confirmed); the confirmation is exchanged
through ``codeRemoteLogin`` for the same ticket the password path gets.
"""

import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.huawei_find import auth, config_flow
from custom_components.huawei_find.config_flow import HuaweiFindConfigFlow
from custom_components.huawei_find.qr_view import QrStore, _PAGE, qr_png

DEVICE_ID = "0123456789abcdef" * 5 + "0123"
BRIDGE_ID = "b" * 84
QR_CONTENT = "https://id1.cloud.huawei.com/DimensionalCode/scan?qRCode=abc123&appID=1"


class _Response:
    def __init__(self, text: str = "", status: int = 200) -> None:
        self._text = text
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def read(self):
        return self._text.encode()

    async def text(self):
        return self._text


class _FakeSession:
    """Session whose form posts return whatever the test queued."""

    payloads: list = []

    def __init__(self, *args, **kwargs):
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        text = self.payloads.pop(0) if self.payloads else "{}"
        return _Response(text)


class _FakeClient:
    replies: dict = {}

    def __init__(self, session):
        self.calls = []
        self.cversion = ""
        self.trace = []

    async def get(self, url, **kwargs):
        self.calls.append(("get", url, kwargs))
        return _Response("")

    async def ajax(self, action, values, **kwargs):
        self.calls.append((action, values, kwargs))
        return self.replies.get(action, {"isSuccess": 1})

    def body(self, action):
        for call in self.calls:
            if call[0] == action:
                return call[1]
        raise AssertionError(f"{action} was not called")


QR_LOCAL = {
    "getqrContent": (
        "https://id1.cloud.huawei.com/DimensionalCode/getqrInfo"
        "?appID=4805300&confirmFlag=1&version=40200&reqClientType=1"
        "&loginChannel=1000002&appBrand=HUAWEI"
    ),
    "asyncURL": "https://id1.cloud.huawei.com/DimensionalCode/async?version=40200",
    "qrcodeRequestInterval": 2000,
    "loginUrl": "https://cloud.huawei.com",
    "service": auth.PORTAL_LOGIN,
    "reqClientType": "1",
    "loginChannel": "1000002",
}


class QrStartTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clients = []
        _FakeClient.replies = {
            "login/getPageInfo": {
                "isSuccess": 1,
                "pageToken": "pt",
                "pageTokenKey": "pk",
                "localInfo": QR_LOCAL,
            },
            "codeRemoteLogin": {"isSuccess": 1},
        }
        _FakeSession.payloads = [json.dumps({"qrToken": "tok-1", "content": QR_CONTENT})]

        self.sessions = []

        def factory(session):
            self.sessions.append(session)
            client = _FakeClient(session)
            self.clients.append(client)
            return client

        self._factory = factory

    async def _run(self):
        with (
            patch.object(auth.aiohttp, "ClientSession", _FakeSession),
            patch.object(auth, "_Session", self._factory),
            patch.object(
                auth,
                "_register_portal_device",
                AsyncMock(return_value=(DEVICE_ID, False)),
            ),
        ):
            return await auth.async_qr_login_start()

    async def test_requests_the_portal_qr_endpoints(self):
        challenge = await self._run()

        self.assertEqual(challenge.qr_token, "tok-1")
        self.assertEqual(challenge.content, QR_CONTENT)
        self.assertEqual(challenge.device_id, DEVICE_ID)
        self.assertEqual(challenge.interval, 2.0)
        self.assertEqual(challenge.app_id, "4805300")
        self.assertEqual(challenge.async_url, QR_LOCAL["asyncURL"])

        page = self.clients[-1].body("login/getPageInfo")
        self.assertEqual(page["service"], auth.PORTAL_LOGIN)
        self.assertIn("service=", page["urlParam"])

        url, kwargs = self.sessions[-1].calls[-1]
        self.assertIn("/DimensionalCode/getqrInfo", url)
        self.assertEqual(kwargs["data"]["deviceID"], DEVICE_ID)
        self.assertEqual(kwargs["data"]["appID"], "4805300")

    async def test_a_portal_without_qr_is_reported(self):
        _FakeClient.replies = {"login/getPageInfo": {"isSuccess": 1, "localInfo": {}}}
        # The page info comes from the ajax fake, not the POST payload.
        with (
            patch.object(auth.aiohttp, "ClientSession", _FakeSession),
            patch.object(
                auth,
                "_Session",
                lambda session: _PageClient({"isSuccess": 1, "localInfo": {}}),
            ),
            patch.object(
                auth,
                "_register_portal_device",
                AsyncMock(return_value=(DEVICE_ID, False)),
            ),
        ):
            with self.assertRaises(auth.HuaweiLoginError):
                await auth.async_qr_login_start()


class _PageClient(_FakeClient):
    def __init__(self, page):
        super().__init__(None)
        self.page = page

    async def ajax(self, action, values, **kwargs):
        if action == "login/getPageInfo":
            return self.page
        return {"isSuccess": 1}


class QrWaitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        auth._attempts.clear()
        self.challenge = auth.HuaweiQrChallenge(
            qr_token="tok-1",
            content=QR_CONTENT,
            cookies={"JSESSIONID": "x"},
            page_token="pt",
            page_token_key="pk",
            device_id=DEVICE_ID,
            app_id="4805300",
            login_url="https://cloud.huawei.com",
            service=auth.PORTAL_LOGIN,
            req_client_type="1",
            login_channel="1000002",
            async_url="https://id1.cloud.huawei.com/DimensionalCode/async?version=40200",
            interval=0.01,
        )
        self.clients = []

    def tearDown(self):
        auth._attempts.clear()

    async def _run(self, statuses, *, oauth=None, settle=None, on_status=None):
        _FakeSession.payloads = [
            json.dumps(
                {"resultCode": s, "userAccount": "13800138000",
                 "userID": "u-1", "siteID": "1", "accountType": "1",
                 "code": "c-1", "opType": "1"}
                if s == "0" else {"resultCode": s}
            )
            for s in statuses
        ]

        def factory(session):
            client = _FakeClient(session)
            self.clients.append(client)
            return client

        with (
            patch.object(auth.aiohttp, "ClientSession", _FakeSession),
            patch.object(auth, "_Session", factory),
            patch.object(
                auth,
                "_complete_oauth_authorization",
                oauth or AsyncMock(return_value=BRIDGE_ID),
            ),
            patch.object(
                auth,
                "_settle_portal_login",
                settle
                or AsyncMock(return_value=auth.HuaweiLoginResult(cookie="a=b")),
            ),
        ):
            return await auth.async_qr_login_wait(
                self.challenge, timeout=2, on_status=on_status
            )

    async def test_waits_for_the_scan_and_finishes(self):
        _FakeClient.replies = {
            "codeRemoteLogin": {
                "isSuccess": 1,
                "callbackURL": "https://cloud.huawei.com/cb?ticket=T",
            }
        }
        scanned = []
        result = await self._run(
            ["103000200", "103000202", "0"], on_status=scanned.append
        )

        self.assertEqual(result.cookie, "a=b")
        self.assertEqual(scanned, ["scanned"])
        body = self.clients[-1].body("codeRemoteLogin")
        self.assertEqual(body["userAccount"], "13800138000")
        self.assertEqual(body["qrCode"], "abc123")
        self.assertEqual(body["appID"], "4805300")

    async def test_an_expired_code_is_its_own_error(self):
        with self.assertRaises(auth.HuaweiLoginQrExpired):
            await self._run(["103000200", "103000201"])

    async def test_a_timeout_is_its_own_error(self):
        with self.assertRaises(auth.HuaweiLoginQrExpired):
            await self._run(["103000200"] * 200)

    async def test_a_refused_confirmation_is_a_login_error(self):
        _FakeClient.replies = {
            "codeRemoteLogin": {"isSuccess": 0, "errorCode": "70001203"}
        }
        with self.assertRaises(auth.HuaweiLoginError):
            await self._run(["0"])


class QrStoreTests(unittest.TestCase):
    def test_the_page_template_renders(self):
        page = _PAGE.format(token="abc-123")
        self.assertIn("/api/huawei_find/qr/abc-123/image", page)
        self.assertIn("/api/huawei_find/qr/abc-123/status", page)

    def test_images_are_short_lived_and_addressable(self):
        store = QrStore()
        token = store.put(QR_CONTENT)

        item = store.get(token)
        self.assertIsNotNone(item)
        self.assertEqual(item.status, "waiting")
        self.assertTrue(item.png.startswith(b"\x89PNG"))

        store.set_status(token, "scanned")
        self.assertEqual(store.get(token).status, "scanned")
        self.assertIsNone(store.get("missing"))

    def test_the_png_is_a_real_png(self):
        png = qr_png(QR_CONTENT)
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertGreater(len(png), 100)


class QrConfigFlowTests(unittest.IsolatedAsyncioTestCase):
    def _flow(self):
        flow = HuaweiFindConfigFlow()
        flow.hass = MagicMock()
        return flow

    def _challenge(self):
        return auth.HuaweiQrChallenge(
            qr_token="tok-1",
            content=QR_CONTENT,
            cookies={},
            page_token="pt",
            page_token_key="pk",
            device_id=DEVICE_ID,
            app_id="4805300",
            login_url="https://cloud.huawei.com",
            service=auth.PORTAL_LOGIN,
            req_client_type="1",
            login_channel="1000002",
            async_url="https://example/async",
        )

    async def test_the_menu_offers_the_qr_path(self):
        result = await self._flow().async_step_user()
        self.assertIn("qr", result["menu_options"])

    async def test_the_reauth_menu_offers_the_qr_path(self):
        flow = self._flow()
        result = await flow.async_step_reauth({})
        self.assertIn("reauth_qr", result["menu_options"])

    async def test_starting_a_qr_shows_the_image_placeholder(self):
        flow = self._flow()
        store = QrStore()
        with (
            patch.object(
                auth, "async_qr_login_start", AsyncMock(return_value=self._challenge())
            ),
            patch(
                "custom_components.huawei_find.config_flow.register_qr_views",
                return_value=store,
            ),
        ):
            result = await flow.async_step_qr({})

        self.assertEqual(result["step_id"], "qr")
        self.assertIn(
            "/api/huawei_find/qr/", result["description_placeholders"]["qr_image"]
        )
        self.assertIsNotNone(flow._qr_task)

    async def test_a_confirmed_qr_finishes_the_sign_in(self):
        flow = self._flow()
        flow._qr_challenge = self._challenge()
        flow._qr_token = "tok-1"
        flow._qr_task = MagicMock()
        flow._qr_task.done.return_value = True
        flow._qr_result = auth.HuaweiLoginResult(
            cookie="a=b", device_id=DEVICE_ID, bridge_device_id=BRIDGE_ID
        )
        flow._validate_cookie = AsyncMock(return_value=([], None))
        flow._async_set_unique_id = AsyncMock()
        flow.async_step_devices = AsyncMock(
            return_value={"type": "form", "step_id": "devices"}
        )

        result = await flow.async_step_qr({"scanned": True})

        self.assertEqual(result["step_id"], "devices")
        self.assertEqual(flow._pending_device_id, DEVICE_ID)
        self.assertEqual(flow._pending_bridge_device_id, BRIDGE_ID)
        self.assertIsNone(flow._qr_result)

    async def test_submitting_before_the_scan_reports_it(self):
        flow = self._flow()
        flow._qr_challenge = self._challenge()
        flow._qr_token = "tok-1"
        flow._qr_task = MagicMock()
        flow._qr_task.done.return_value = False

        result = await flow.async_step_qr({"scanned": True})

        self.assertEqual(result["step_id"], "qr")
        self.assertEqual(result["errors"]["base"], "qr_waiting")


    async def test_reauth_qr_writes_the_new_session_back(self):
        flow = self._flow()
        flow._qr_challenge = self._challenge()
        flow._qr_token = "tok-1"
        flow._qr_task = MagicMock()
        flow._qr_task.done.return_value = True
        flow._qr_result = auth.HuaweiLoginResult(
            cookie="USER_ID=1132; token=x", device_id=DEVICE_ID
        )
        flow._reauth_pending = True
        flow._cookie = "USER_ID=1132; token=x"
        flow._validate_cookie = AsyncMock(return_value=([], None))
        flow.context = {"entry_id": "entry-1"}
        entry = MagicMock()
        entry.unique_id = "huawei_30086000743211132"
        entry.data = {"cookie": "old", "devices": ["d1"]}
        entry.options = {}
        flow.hass.config_entries.async_get_entry.return_value = entry

        with patch.object(config_flow, "cookie_matches_entry", return_value=True):
            result = await flow.async_step_reauth_qr({"scanned": True})

        self.assertEqual(result["type"], "abort")
        self.assertEqual(result["reason"], "reauth_successful")
        flow.hass.config_entries.async_update_entry.assert_called_once()
        flow.hass.async_create_task.assert_called_once()


if __name__ == "__main__":
    unittest.main()
