"""Routes map: the optional base map is off by default, saved in the library, and the only outside image host."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio.app import create_app  # noqa: E402

HEADERS = {"X-Fit-Studio": "1"}


class RoutesMapTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.app = create_app(Path(self.folder.name) / "library")
        self.client = TestClient(self.app, base_url="http://127.0.0.1")

    def tearDown(self):
        self.app.state.mcp_http.stop()
        self.app.state.store.close()
        self.folder.cleanup()

    def test_base_map_is_off_until_turned_on(self):
        self.assertFalse(self.client.get("/api/settings").json()["map_tiles"])
        self.assertFalse(self.client.get("/api/heatmap").json()["tiles"])
        on = self.client.put("/api/settings", json={"map_tiles": True}, headers=HEADERS)
        self.assertTrue(on.json()["map_tiles"])
        self.assertTrue(self.client.get("/api/heatmap").json()["tiles"])
        off = self.client.put("/api/settings", json={"map_tiles": False}, headers=HEADERS)
        self.assertFalse(off.json()["map_tiles"])

    def test_base_map_setting_rejects_other_values(self):
        self.assertEqual(self.client.put("/api/settings", json={"map_tiles": "yes"}, headers=HEADERS).status_code, 400)
        self.assertEqual(self.client.put("/api/settings", json={"map_tiles": True}).status_code, 403)  # not from the page

    def test_tile_server_is_the_only_outside_host(self):
        policy = self.client.get("/").headers["Content-Security-Policy"]
        outside = sorted({part for part in policy.replace(";", " ").split() if part.startswith("http")})
        self.assertEqual(outside, ["https://tile.openstreetmap.org"])
        self.assertIn("connect-src 'self'", policy)


if __name__ == "__main__":
    unittest.main()
