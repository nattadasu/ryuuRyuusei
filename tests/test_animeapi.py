import os
import sys
import unittest
from datetime import datetime
from unittest import mock

try:
    from classes.animeapi import AnimeApi, AnimeApiAnime
except ImportError:
    # add the path to the 'modules' directory to the system path
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    from classes.animeapi import AnimeApi, AnimeApiAnime

from classes.excepts import ProviderHttpError
from modules.const import ANIMEAPI_URL


class AnimeApiTest(unittest.IsolatedAsyncioTestCase):
    """Anime API test class"""

    async def test_animeapi(self):
        """Test Anime API"""
        async with AnimeApi() as aa:
            resp = await aa.get_relation(
                media_id=1, platform=aa.AnimeApiPlatforms.MYANIMELIST
            )
        self.assertTrue(isinstance(resp, AnimeApiAnime))

    def test_default_base_url(self):
        """AnimeApi defaults to ANIMEAPI_URL from modules.const"""
        with mock.patch.dict(os.environ, {"ANIMEAPI_URL": ""}):
            aa = AnimeApi()
        self.assertEqual(aa.base_url, ANIMEAPI_URL)
        self.assertEqual(aa.api.base_url, ANIMEAPI_URL)

    def test_env_base_url(self):
        """ANIMEAPI_URL env var (set after import) overrides the default"""
        with mock.patch.dict(
            os.environ, {"ANIMEAPI_URL": "https://env.example.invalid/"}
        ):
            aa = AnimeApi()
        self.assertEqual(aa.base_url, "https://env.example.invalid")
        self.assertEqual(aa.api.base_url, "https://env.example.invalid")

    def test_custom_base_url(self):
        """Explicit base_url wins over ANIMEAPI_URL env var"""
        with mock.patch.dict(
            os.environ, {"ANIMEAPI_URL": "https://env.example.invalid"}
        ):
            aa = AnimeApi(base_url="https://custom.example.invalid/")
        self.assertEqual(aa.base_url, "https://custom.example.invalid")
        self.assertEqual(aa.api.base_url, "https://custom.example.invalid")

    async def test_get_update_time_http_error(self):
        """get_update_time failure raises ProviderHttpError with status"""

        class FakeHttpError(Exception):
            status = 400

        aa = AnimeApi(base_url="https://geckyzz.my.id/api/mappings/")
        aa.api.get_updated_time = mock.AsyncMock(side_effect=FakeHttpError("400"))
        with self.assertRaises(ProviderHttpError) as ctx:
            await aa.get_update_time()
        self.assertEqual(ctx.exception.status_code, 400)

    async def test_latest_update(self):
        """Test checking latest update"""
        async with AnimeApi() as aa:
            resp = await aa.get_update_time()
        self.assertTrue(isinstance(resp, datetime))


if __name__ == "__main__":
    unittest.main(verbosity=2)
