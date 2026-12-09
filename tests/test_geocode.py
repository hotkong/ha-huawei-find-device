"""Reverse geocoding provider chain and routing tests."""

import unittest
from unittest.mock import AsyncMock, patch

from custom_components.huawei_find import geocode


class ProviderChainTests(unittest.TestCase):
    def test_auto_without_key(self):
        self.assertEqual(
            geocode._provider_chain("auto", ""), ["huawei", "osm"]
        )

    def test_auto_with_key(self):
        self.assertEqual(
            geocode._provider_chain("auto", "abc"),
            ["huawei", "amap", "osm"],
        )

    def test_explicit_provider(self):
        self.assertEqual(geocode._provider_chain("osm", "abc"), ["osm"])


class CacheTests(unittest.TestCase):
    def test_cache_is_trimmed_to_its_bound(self):
        geocode._CACHE.clear()
        for index in range(geocode._CACHE_MAX_ENTRIES + 20):
            geocode._CACHE[(f"k{index}",)] = ("addr", float(index))
        geocode._trim_cache()
        self.assertLessEqual(len(geocode._CACHE), geocode._CACHE_MAX_ENTRIES)


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_huawei_is_used_for_huawei_provider(self):
        with patch.object(geocode, "_huawei", AsyncMock(return_value="HW")), \
             patch.object(geocode, "_osm", AsyncMock(return_value="OSM")):
            result = await geocode.async_reverse_geocode(
                None, "huawei", "", 11.001, 21.001
            )
        self.assertEqual(result, "HW")

    async def test_auto_prefers_huawei(self):
        hw = AsyncMock(return_value="HW")
        amap = AsyncMock(return_value="AMAP")
        osm = AsyncMock(return_value="OSM")
        with patch.object(geocode, "_huawei", hw), \
             patch.object(geocode, "_amap", amap), \
             patch.object(geocode, "_osm", osm):
            result = await geocode.async_reverse_geocode(
                None, "auto", "key", 11.002, 21.002
            )
        self.assertEqual(result, "HW")
        amap.assert_not_called()
        osm.assert_not_called()

    async def test_auto_falls_back_to_amap(self):
        with patch.object(geocode, "_huawei", AsyncMock(return_value=None)), \
             patch.object(geocode, "_amap", AsyncMock(return_value="AMAP")), \
             patch.object(geocode, "_osm", AsyncMock(return_value="OSM")):
            result = await geocode.async_reverse_geocode(
                None, "auto", "key", 11.003, 21.003
            )
        self.assertEqual(result, "AMAP")

    async def test_auto_falls_back_to_osm(self):
        with patch.object(geocode, "_huawei", AsyncMock(return_value=None)), \
             patch.object(geocode, "_osm", AsyncMock(return_value="OSM")):
            result = await geocode.async_reverse_geocode(
                None, "auto", "", 11.004, 21.004
            )
        self.assertEqual(result, "OSM")

    async def test_auto_without_key_skips_amap(self):
        amap = AsyncMock(return_value="AMAP")
        with patch.object(geocode, "_huawei", AsyncMock(return_value=None)), \
             patch.object(geocode, "_amap", amap), \
             patch.object(geocode, "_osm", AsyncMock(return_value=None)):
            result = await geocode.async_reverse_geocode(
                None, "auto", "", 11.005, 21.005
            )
        self.assertIsNone(result)
        amap.assert_not_called()


class ProviderPayloadTests(unittest.IsolatedAsyncioTestCase):
    class _Response:
        def __init__(self, payload):
            self.payload = payload

        async def json(self, content_type=None):
            if isinstance(self.payload, Exception):
                raise self.payload
            return self.payload

    class _Context:
        def __init__(self, response):
            self.response = response

        async def __aenter__(self):
            return self.response

        async def __aexit__(self, *args):
            return False

    class _Session:
        def __init__(self, response):
            self.response = response

        def post(self, *args, **kwargs):
            return ProviderPayloadTests._Context(self.response)

    async def test_huawei_non_dict_payload_is_ignored(self):
        session = self._Session(self._Response(["not", "a", "dict"]))
        with patch.object(
            geocode, "async_get_clientsession", return_value=session
        ):
            self.assertIsNone(await geocode._huawei(None, 31.2, 121.4))

    async def test_huawei_bad_json_is_ignored(self):
        session = self._Session(self._Response(ValueError("html")))
        with patch.object(
            geocode, "async_get_clientsession", return_value=session
        ):
            self.assertIsNone(await geocode._huawei(None, 31.2, 121.4))


class AddressFormattingTests(unittest.TestCase):
    """Both Chinese providers must yield OSM-style small-to-large addresses."""

    def test_huawei_reorders_to_small_first(self):
        self.assertEqual(
            geocode._compose_huawei_address(
                "海南省三亚市吉阳区吉阳区直辖村级区划三亚市人民医院",
                {
                    "countryName": "中国",
                    "countryCode": "CN",
                    "adminLevel1": "海南省",
                    "adminLevel2": "三亚市",
                    "adminLevel3": "吉阳区",
                    "adminLevel4": "吉阳区直辖村级区划",
                },
            ),
            "三亚市人民医院, 吉阳区直辖村级区划, 吉阳区, 三亚市, 海南省, 中国",
        )

    def test_huawei_direct_municipality_is_not_duplicated(self):
        self.assertEqual(
            geocode._compose_huawei_address(
                "北京市东城区东华门街道皇史宬",
                {
                    "countryName": "中国",
                    "countryCode": "CN",
                    "adminLevel1": "北京市",
                    "adminLevel2": "北京市",
                    "adminLevel3": "东城区",
                    "adminLevel4": "东华门街道",
                },
            ),
            "皇史宬, 东华门街道, 东城区, 北京市, 中国",
        )

    def test_huawei_province_direct_city_without_admin2(self):
        self.assertEqual(
            geocode._compose_huawei_address(
                "湖北省仙桃市干河街道毅德园",
                {
                    "countryName": "中国",
                    "countryCode": "CN",
                    "adminLevel1": "湖北省",
                    "adminLevel3": "仙桃市",
                    "adminLevel4": "干河街道",
                },
            ),
            "毅德园, 干河街道, 仙桃市, 湖北省, 中国",
        )

    def test_huawei_hong_kong_without_township(self):
        self.assertEqual(
            geocode._compose_huawei_address(
                "香港特别行政区油尖旺区弥敦道675",
                {
                    "countryName": "中国",
                    "countryCode": "CN",
                    "adminLevel1": "香港特别行政区",
                    "adminLevel2": "香港特别行政区",
                    "adminLevel3": "油尖旺区",
                },
            ),
            "弥敦道675, 油尖旺区, 香港特别行政区, 中国",
        )

    def test_huawei_placeholder_township_is_dropped(self):
        self.assertEqual(
            geocode._compose_huawei_address(
                "海南省三亚市吉阳区吉阳区直辖村级区划阳光雅园",
                {
                    "countryName": "中国",
                    "countryCode": "CN",
                    "adminLevel1": "海南省",
                    "adminLevel2": "三亚市",
                    "adminLevel3": "吉阳区",
                    "adminLevel4": "吉阳区直辖村级区划",
                },
            ),
            "阳光雅园, 吉阳区, 三亚市, 海南省, 中国",
        )

    def test_huawei_keeps_poi_name_that_starts_with_city(self):
        self.assertEqual(
            geocode._compose_huawei_address(
                "黑龙江省哈尔滨市南岗区荣市街道哈尔滨市花园小学校",
                {
                    "countryName": "中国",
                    "countryCode": "CN",
                    "adminLevel1": "黑龙江省",
                    "adminLevel2": "哈尔滨市",
                    "adminLevel3": "南岗区",
                    "adminLevel4": "荣市街道",
                },
            ),
            "哈尔滨市花园小学校, 荣市街道, 南岗区, 哈尔滨市, 黑龙江省, 中国",
        )

    def test_huawei_reverses_overseas_segments(self):
        self.assertEqual(
            geocode._compose_huawei_address(
                "日本, 东京都, 东京",
                {"countryName": "日本", "countryCode": "JP", "adminLevel1": "东京都"},
            ),
            "东京, 东京都, 日本",
        )

    def test_huawei_without_component_keeps_description(self):
        self.assertEqual(geocode._compose_huawei_address("某地", None), "某地")

    def test_huawei_empty_description_is_none(self):
        self.assertIsNone(geocode._compose_huawei_address(None, {"countryName": "中国"}))
        self.assertIsNone(geocode._compose_huawei_address("", {}))

    def test_amap_reorders_to_small_first(self):
        self.assertEqual(
            geocode._compose_amap_address(
                "海南省三亚市吉阳区亚龙湾路1号",
                {
                    "country": "中国",
                    "province": "海南省",
                    "city": "三亚市",
                    "district": "吉阳区",
                    "township": "吉阳区直辖村级区划",
                },
            ),
            "亚龙湾路1号, 吉阳区直辖村级区划, 吉阳区, 三亚市, 海南省, 中国",
        )

    def test_amap_empty_city_list_is_skipped(self):
        self.assertEqual(
            geocode._compose_amap_address(
                "北京市东城区南池子大街134号",
                {
                    "country": "中国",
                    "province": "北京市",
                    "city": [],
                    "district": "东城区",
                    "township": "东华门街道",
                },
            ),
            "南池子大街134号, 东华门街道, 东城区, 北京市, 中国",
        )

    def test_amap_without_component_keeps_formatted_address(self):
        self.assertEqual(geocode._compose_amap_address("某地", {}), "某地")

    def test_amap_empty_formatted_address_is_none(self):
        self.assertIsNone(geocode._compose_amap_address([], {}))
        self.assertIsNone(geocode._compose_amap_address(None, {}))


class _JsonResponse:
    def __init__(self, payload):
        self.payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        return self.payload


class _JsonSession:
    def __init__(self, payload):
        self.payload = payload

    def get(self, *args, **kwargs):
        return _JsonResponse(self.payload)

    def post(self, *args, **kwargs):
        return _JsonResponse(self.payload)


class ProviderIntegrationFormattingTests(unittest.IsolatedAsyncioTestCase):
    async def test_huawei_response_is_formatted(self):
        payload = {
            "returnCode": "0",
            "addressDescription": "上海市黄浦区外滩街道凯迪拉克·上海音乐厅",
            "addressComponent": {
                "countryName": "中国",
                "countryCode": "CN",
                "adminLevel1": "上海市",
                "adminLevel2": "上海市",
                "adminLevel3": "黄浦区",
                "adminLevel4": "外滩街道",
            },
        }
        session = _JsonSession(payload)
        with patch.object(geocode, "async_get_clientsession", return_value=session):
            address = await geocode._huawei(None, 18.2528, 109.5119)
        self.assertEqual(
            address, "凯迪拉克·上海音乐厅, 外滩街道, 黄浦区, 上海市, 中国"
        )

    async def test_amap_response_is_formatted(self):
        payload = {
            "status": "1",
            "regeocode": {
                "formatted_address": "海南省三亚市吉阳区亚龙湾路1号",
                "addressComponent": {
                    "country": "中国",
                    "province": "海南省",
                    "city": "三亚市",
                    "district": "吉阳区",
                    "township": "吉阳区直辖村级区划",
                },
            },
        }
        session = _JsonSession(payload)
        with patch.object(geocode, "async_get_clientsession", return_value=session):
            address = await geocode._amap(None, "key", 18.144081, 109.674855)
        self.assertEqual(
            address, "亚龙湾路1号, 吉阳区直辖村级区划, 吉阳区, 三亚市, 海南省, 中国"
        )


if __name__ == "__main__":
    unittest.main()
