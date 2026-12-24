from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from creator_kit import publish_ledger as pl_cli
from server.app import ReusableThreadingHTTPServer, ReviewApp, ReviewHandler
from server.config import ServerConfig
from server.ledger import SHANGHAI_TZ, PublishLedgerStore


class PublishLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.projects_root = self.root / "review"
        self.state_root = self.root / "state"
        self.projects_root.mkdir()
        self.state_root.mkdir()

        # Seed one scanned project in 01_Review
        p1 = self.projects_root / "2026-12-21_3DPrint-Desktop-Charger-Hub" / "edit" / "v2"
        p1.mkdir(parents=True)
        (p1 / "charger_v2_1080p.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

        cfg = ServerConfig(
            host="127.0.0.1",
            port=0,
            projects_root=self.projects_root,
            proxy_cache_dir=self.state_root / "cache",
            notes_root=self.state_root / "notes",
            ledger_path=self.state_root / "publish_ledger.json",
            proxy_enabled=False,
            ffprobe_enabled=False,
        )
        self.app = ReviewApp(cfg)
        self.httpd = ReusableThreadingHTTPServer(("127.0.0.1", 0), ReviewHandler, self.app, quiet=True)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.app.shutdown()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            body_txt = exc.read().decode("utf-8")
            exc.close()
            return exc.code, body_txt

    def test_schedule_route_and_dual_platform_ledger_merge_collision_and_slots(self):
        # 1. /schedule SPA route returns HTML
        st, html = self._req("GET", "/schedule")
        self.assertEqual(st, 200)
        self.assertIn("schedulePage", html)

        # 2. Initial GET /api/ledger auto-discovers scanned project with douyin + bilibili only
        st, raw = self._req("GET", "/api/ledger")
        self.assertEqual(st, 200)
        view = json.loads(raw)
        self.assertEqual(view["platforms"], ["douyin", "bilibili"])
        self.assertEqual(len(view["items"]), 1)
        self.assertEqual(view["items"][0]["id"], "2026-12-21_3DPrint-Desktop-Charger-Hub")
        self.assertTrue(view["items"][0]["in_review"])

        # 3. Rejects unsupported platform (xiaohongshu)
        st_bad, raw_bad = self._req(
            "POST",
            "/api/ledger",
            {
                "id": "2026-12-21_3DPrint-Desktop-Charger-Hub",
                "platforms": {"xiaohongshu": {"status": "draft"}},
            },
        )
        self.assertEqual(st_bad, 400)
        self.assertIn("xiaohongshu", raw_bad)

        # 4. Register archived project not in 01_Review (e.g. 4.2-inch E-Ink board) + optimistic lock 409
        rc = pl_cli.main([
            "--server", self.base_url,
            "set", "2026-12-21_DIY-EInk-HA-Dashboard",
            "--title", "DIY 4.2 寸三色墨水屏 HA 智能看板",
            "--platform", "douyin",
            "--status", "published",
            "--at", "2026-12-21",
        ])
        self.assertEqual(rc, 0)

        st_conflict, _ = self._req(
            "POST",
            "/api/ledger",
            {
                "id": "2026-12-21_DIY-EInk-HA-Dashboard",
                "title": "stale update",
                "expected_revision": 99,
            },
        )
        self.assertEqual(st_conflict, 409)

        # 5. Schedule collision detection & next daily 18:30 slot calculation
        store = PublishLedgerStore(self.state_root / "publish_ledger.json")
        store.upsert(
            "2026-12-21_3DPrint-Desktop-Charger-Hub",
            platforms_patch={
                "douyin": {"status": "scheduled", "scheduled_at": "2026-12-25T18:30"},
                "bilibili": {"status": "scheduled", "scheduled_at": "2026-12-25T18:30"},
            },
        )
        store.upsert(
            "2026-12-22_ADAM-Audio-D3V_Unboxing",
            platforms_patch={
                "douyin": {"status": "scheduled", "scheduled_at": "2026-12-25T20:00"},
                "bilibili": {"status": "published", "published_at": "2026-12-23"},
            },
        )
        ref = datetime(2026, 12, 24, 18, 0, tzinfo=SHANGHAI_TZ)
        merged = store.build_view([], now=ref)
        summary = merged["summary"]
        # Douyin has 2 items on 2026-12-25 -> collision reported; next free slot skips 12-25 to 12-26T18:30
        self.assertEqual(len(summary["collisions"]), 1)
        self.assertEqual(summary["collisions"][0]["platform"], "douyin")
        self.assertEqual(summary["collisions"][0]["date"], "2026-12-25")
        self.assertEqual(summary["next_slots"]["douyin"], "2026-12-26T18:30")
        self.assertEqual(summary["next_slots"]["bilibili"], "2026-12-26T18:30")

        # 6. Corrupt ledger file returns HTTP 500 without overwriting corrupt data
        ledger_fp = self.state_root / "publish_ledger.json"
        ledger_fp.write_text("{corrupt-json", encoding="utf-8")
        st_err, _ = self._req("GET", "/api/ledger")
        self.assertEqual(st_err, 500)
        self.assertEqual(ledger_fp.read_text(encoding="utf-8"), "{corrupt-json")


if __name__ == "__main__":
    unittest.main()
