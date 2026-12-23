from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import struct
import threading
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse
import urllib.request

from creator_kit import publish_review
from server.app import ReusableThreadingHTTPServer, ReviewApp, ReviewHandler
from server.config import ServerConfig


def _make_fake_mp4(path: Path, *, faststart: bool = True) -> None:
    """Write a minimal valid ISO BMFF file with ftyp, moov (mvhd+tkhd), and mdat."""
    mvhd = bytearray(32)
    struct.pack_into(">I", mvhd, 0, 32)
    mvhd[4:8] = b"mvhd"
    struct.pack_into(">I", mvhd, 20, 1000)  # timescale
    struct.pack_into(">I", mvhd, 24, 60000)  # 60s
    tkhd = bytearray(92)
    struct.pack_into(">I", tkhd, 0, 92)
    tkhd[4:8] = b"tkhd"
    struct.pack_into(">I", tkhd, 84, 1920 << 16)
    struct.pack_into(">I", tkhd, 88, 1080 << 16)
    trak = struct.pack(">I", 8 + len(tkhd)) + b"trak" + bytes(tkhd)
    moov = struct.pack(">I", 8 + len(mvhd) + len(trak)) + b"moov" + bytes(mvhd) + trak
    ftyp = struct.pack(">I", 16) + b"ftypisom\x00\x00\x02\x00"
    mdat = struct.pack(">I", 24) + b"mdat" + (b"\x00" * 16)
    blob = (ftyp + moov + mdat) if faststart else (ftyp + mdat + moov)
    path.write_bytes(blob)


class ReviewP0HardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.review_root = self.root / "01_Review"
        self.state_root = self.root / ".review-state"
        self.notes_root = self.state_root / "notes"
        self.cache_dir = self.state_root / "cache"

        self.proj = self.review_root / "2026-12-23_Demo"
        self.v1 = self.proj / "edit" / "v1"
        (self.v1 / "qc").mkdir(parents=True)
        (self.proj / "edit" / ".work").mkdir(parents=True)

        self.video = self.v1 / "demo_V1_1080p审阅版.mp4"
        _make_fake_mp4(self.video, faststart=True)
        _make_fake_mp4(self.proj / "edit" / ".work" / "should_not_appear.mp4")

        # Simulate Windows backslash absolute path inside qc/summary.json
        (self.v1 / "qc" / "summary.json").write_text(
            json.dumps({
                "video": r"C:\ContentCreator\10_Projects\2026-12-23_Demo\edit\v1\demo_V1_1080p审阅版.mp4",
                "duration_s": 60.0,
                "resolution": "1920x1080",
                "fps": "60000/1001",
                "video_mbps": 5.5,
                "loudness": "-16.0 LUFS",
                "true_peak": "-2.1 dBFS",
                "decode_ok": True,
            }),
            encoding="utf-8",
        )
        (self.v1 / "report.md").write_text("# V1 report\n", encoding="utf-8")
        (self.v1 / "huge.md").write_text("x" * (3 * 1024 * 1024), encoding="utf-8")

        cfg = ServerConfig(
            host="127.0.0.1",
            port=0,
            projects_root=self.review_root,
            proxy_cache_dir=self.cache_dir,
            notes_root=self.notes_root,
            proxy_enabled=False,
            ffprobe_enabled=False,
            scan_ttl_s=30.0,
            max_doc_bytes=2 * 1024 * 1024,
        )
        self.app = ReviewApp(cfg)
        self.srv = ReusableThreadingHTTPServer(("127.0.0.1", 0), ReviewHandler, self.app, quiet=True)
        self.port = self.srv.server_port
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        # Restore write bits if test made review_root read-only
        for p in [self.v1, self.proj, self.review_root]:
            try:
                p.chmod(0o755)
            except OSError:
                pass
        self.srv.shutdown()
        self.srv.server_close()
        self.app.shutdown()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            try:
                raw = err.read().decode("utf-8", errors="replace")
                return err.code, json.loads(raw) if raw.strip() else {}
            finally:
                err.close()

    def test_nas_mode_disables_proxy_and_ffprobe_and_parses_windows_qc(self):
        with patch("subprocess.run", side_effect=AssertionError("subprocess.run must not be called")), \
             patch("subprocess.check_output", side_effect=AssertionError("subprocess.check_output must not be called")):
            status, health = self._req("GET", "/api/health")
            self.assertEqual(status, 200)
            self.assertFalse(health["proxy_enabled"])
            self.assertFalse(health["ffprobe_enabled"])
            self.assertEqual(health["notes_mode"], "external")

            status, data = self._req("GET", "/api/projects?refresh=1")
            self.assertEqual(status, 200)
            videos = data["projects"][0]["videos"]
            self.assertEqual(len(videos), 1)  # .work excluded!
            v0 = videos[0]
            self.assertEqual(v0["fps"], "60000/1001")  # Windows backslash path parsed!
            self.assertEqual(v0["loudness"], "-16.0 LUFS")

            rel = v0["rel"]
            p_status, p_body = self._req("POST", "/api/proxy", {"path": rel})
            self.assertEqual(p_status, 403)
            self.assertEqual(p_body["status"], "disabled")

            m_status, _ = self._req("GET", f"/media/{urllib.parse.quote(rel, safe='/')}?proxy=1")
            self.assertEqual(m_status, 403)

            # Doc size cap (2 MiB)
            huge_rel = "2026-12-23_Demo/edit/v1/huge.md"
            d_status, _ = self._req("GET", f"/api/doc?path={urllib.parse.quote(huge_rel)}")
            self.assertEqual(d_status, 413)

    def test_100_concurrent_note_posts_zero_loss_and_external_notes_root(self):
        rel = "2026-12-23_Demo/edit/v1/demo_V1_1080p审阅版.mp4"
        if os.name != "nt":
            self.v1.chmod(0o555)  # Prove /review can be strictly read-only!

        def post_one(idx: int):
            return self._req("POST", "/api/notes", {"path": rel, "text": f"note-{idx}", "time_s": idx * 0.5, "device": "iPad"})

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(post_one, range(100)))

        self.assertTrue(all(st == 201 for st, _ in results))
        st, payload = self._req("GET", f"/api/notes?path={urllib.parse.quote(rel)}")
        self.assertEqual(st, 200)
        self.assertEqual(len(payload["notes"]), 100)
        self.assertFalse((self.v1 / "review_notes.json").exists())
        self.assertTrue((self.notes_root / "2026-12-23_Demo" / "edit" / "v1" / "review_notes.json").is_file())

    def test_revision_conflict_409_and_corrupt_json_protection(self):
        rel = "2026-12-23_Demo/edit/v1/demo_V1_1080p审阅版.mp4"
        st, created = self._req("POST", "/api/notes", {"path": rel, "text": "v1 text", "time_s": 5.0})
        self.assertEqual(st, 201)
        nid = created["note"]["id"]
        self.assertEqual(created["note"]["revision"], 1)

        # Device A edits revision 1 -> succeeds (revision becomes 2)
        st_a, upd = self._req("PATCH", "/api/notes", {"path": rel, "id": nid, "text": "device A", "expected_revision": 1})
        self.assertEqual(st_a, 200)
        self.assertEqual(upd["note"]["revision"], 2)

        # Device B edits stale revision 1 -> HTTP 409 Conflict with fresh note
        st_b, conflict = self._req("PATCH", "/api/notes", {"path": rel, "id": nid, "text": "device B", "expected_revision": 1})
        self.assertEqual(st_b, 409)
        self.assertEqual(conflict["note"]["text"], "device A")

        # Corrupt notes JSON must NOT be silently overwritten on write
        nf = self.notes_root / "2026-12-23_Demo" / "edit" / "v1" / "review_notes.json"
        nf.write_text("{CORRUPTED_JSON", encoding="utf-8")
        st_c, _ = self._req("POST", "/api/notes", {"path": rel, "text": "should fail", "time_s": 1.0})
        self.assertEqual(st_c, 500)
        self.assertEqual(nf.read_text(encoding="utf-8"), "{CORRUPTED_JSON")


class PublishReviewTests(unittest.TestCase):
    def test_whitelist_normalize_idempotent_and_conflict_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "10_Projects" / "2026-12-23_Charger"
            v1 = proj / "edit" / "v1"
            (v1 / "qc").mkdir(parents=True)
            (v1 / ".work").mkdir(parents=True)
            (proj / "footage").mkdir(parents=True)
            (proj / "covers").mkdir(parents=True)

            rev_mp4 = v1 / "charger_V1_1080p审阅版.mp4"
            _make_fake_mp4(rev_mp4, faststart=True)
            _make_fake_mp4(v1 / "charger_V1_4K母带.mp4", faststart=True)
            (proj / "footage" / "raw.mp4").write_bytes(b"RAW")
            (v1 / ".work" / "tmp.mp4").write_bytes(b"TMP")
            (v1 / "review_notes.json").write_text("[]", encoding="utf-8")
            (v1 / "report.md").write_text("# report", encoding="utf-8")
            (v1 / "qc" / "frames_timeline.jpg").write_bytes(b"\xff\xd8\xff\xd9")
            (v1 / "qc" / "summary.json").write_text(
                json.dumps({"video": r"C:\Work\charger_V1_1080p审阅版.mp4", "fps": "60000/1001"}),
                encoding="utf-8",
            )
            (proj / "covers" / "cover_4x3.jpg").write_bytes(b"\xff\xd8\xff\xd9")

            dest = root / "01_Review"
            pkg = publish_review.collect_review_package(proj, "v1")
            self.assertEqual(pkg["video"].name, "charger_V1_1080p审阅版.mp4")
            self.assertTrue(pkg["faststart"])
            self.assertNotIn("review_notes.json", pkg["edit_files"])
            self.assertTrue(all("4K" not in k and ".work" not in k and "footage" not in k for k in pkg["checksums"]))

            r1 = publish_review.publish_local(pkg, dest)
            self.assertEqual(r1["status"], "published")
            published_qc = json.loads((dest / "2026-12-23_Charger" / "edit" / "v1" / "qc" / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(published_qc["video"], "charger_V1_1080p审阅版.mp4")
            self.assertTrue((dest / "2026-12-23_Charger" / "covers" / "v1" / "v1_cover_4x3.jpg").is_file())

            # Idempotent re-run
            r2 = publish_review.publish_local(pkg, dest)
            self.assertEqual(r2["status"], "unchanged")

            # Conflicting content on same version must be rejected
            (v1 / "report.md").write_text("# modified report", encoding="utf-8")
            pkg2 = publish_review.collect_review_package(proj, "v1")
            with self.assertRaises(FileExistsError):
                publish_review.publish_local(pkg2, dest)


if __name__ == "__main__":
    unittest.main()
