import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from .helpers import DBCase
from finmgr import api


@unittest.skipUnless(api.WEB_DIST.exists(), "dashboard not built")
class FileAccess(unittest.TestCase):
    def served(self, path):
        return Path(api.spa(path).path).resolve()

    def test_only_dashboard_files_are_served(self):
        index = (api.WEB_DIST / "index.html").resolve()
        for bad in ("../../README.md", "/etc/hosts", "../../data/finance.db", "assets/../../../README.md", "", "budgets"):
            self.assertEqual(self.served(bad), index, bad)

    def test_symlink_cannot_escape(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "dist"
            root.mkdir()
            (root / "index.html").write_text("ok")
            (root / "ok.txt").write_text("fine")
            (Path(d) / "secret").write_text("x")
            (root / "link").symlink_to(Path(d) / "secret")
            with mock.patch.object(api, "WEB_DIST", root):
                self.assertEqual(self.served("link").name, "index.html")
                self.assertEqual(self.served("ok.txt").name, "ok.txt")


class OtherSites(DBCase):
    def setUp(self):
        super().setUp()
        self.c = TestClient(api.app, base_url="http://127.0.0.1:8765")  # no lifespan: no watcher or backup thread

    def test_local_requests_work(self):
        self.assertEqual(self.c.get("/api/categories").status_code, 200)
        for o in ("http://127.0.0.1:8765", "http://localhost:5173"):
            self.assertEqual(self.c.put("/api/settings", json={"notify": True}, headers={"Origin": o}).status_code, 200)

    def test_fake_host_is_rejected(self):
        self.assertEqual(self.c.get("/api/categories", headers={"Host": "evil.example"}).status_code, 400)

    def test_other_origins_are_rejected(self):
        for h in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": "http://localhost.evil.example"},
                  {"Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.c.post("/api/imports/scan", headers=h).status_code, 403, h)
