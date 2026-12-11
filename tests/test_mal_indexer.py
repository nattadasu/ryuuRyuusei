import os
import sys
import unittest
from unittest import mock

try:
    from modules.oobe import malIndexer
except ImportError:
    # add the path to the 'modules' directory to the system path
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    from modules.oobe import malIndexer

TSV_TEXT = "myanimelist\ttitle\n1\tCafé del Mar\n"


class FakeResponse:
    """Minimal aiohttp response stand-in serving an arbitrary MIME type"""

    def __init__(self, content_type: str, body: bytes = TSV_TEXT.encode("utf-8")):
        self.status = 200
        self.reason = "OK"
        self.content_type = content_type
        self._body = body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def read(self):
        return self._body

    async def text(self):
        return self._body.decode("utf-8")


class FakeSession:
    """Minimal aiohttp session stand-in recording the requested URL"""

    def __init__(self, response: FakeResponse):
        self._response = response
        self.requested_url = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    def get(self, url):
        self.requested_url = url
        return self._response


class MalIndexerTest(unittest.IsolatedAsyncioTestCase):
    """MAL indexer (AnimeAPI TSV dump) test class"""

    def test_main_site_is_github_raw(self):
        """TSV dump is downloaded from GitHub Raw, not the blob page"""
        self.assertEqual(
            malIndexer.MAIN_SITE,
            "https://raw.githubusercontent.com/nattadasu/animeApi"
            "/v3/database/animeapi.tsv",
        )

    async def test_download_supports_arbitrary_mime(self):
        """Body is cached as UTF-8 text whatever MIME GitHub serves"""
        for content_type in (
            "text/plain",
            "text/tab-separated-values",
            "application/octet-stream",
            "application/json",
        ):
            with self.subTest(content_type=content_type):
                session = FakeSession(FakeResponse(content_type))
                with (
                    mock.patch.object(
                        malIndexer.aiohttp, "ClientSession", return_value=session
                    ),
                    mock.patch.object(malIndexer, "Cache") as cache,
                ):
                    await malIndexer.mal_get_data()
                self.assertEqual(session.requested_url, malIndexer.MAIN_SITE)
                cache.write_cache.assert_called_once_with(
                    malIndexer.FILE_PATH, TSV_TEXT
                )

    async def test_download_http_error_does_not_cache(self):
        """Non-200 responses are not written to the cache"""
        response = FakeResponse("text/plain")
        response.status = 503
        response.reason = "Service Unavailable"
        session = FakeSession(response)
        with (
            mock.patch.object(
                malIndexer.aiohttp, "ClientSession", return_value=session
            ),
            mock.patch.object(malIndexer, "Cache") as cache,
        ):
            await malIndexer.mal_get_data()
        cache.write_cache.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
