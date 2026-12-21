"""Unit tests for cross-platform creator_kit modules (hardware, fonts, motion_gfx, ingest, publish_immich)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
import uuid

from creator_kit.config import load_creator_config
from creator_kit.fonts import load_latin_font, load_mono_font, load_sans_font
from creator_kit.ingest import copy_verified, discover_sources, ingest_to_project
from creator_kit.motion_gfx import build_caption_png, build_chapter_header, build_minimal_callout, wrap_chinese
from creator_kit.platform_hw import (
    build_aac_encode_args,
    build_h264_encode_args,
    build_prores_422_args,
    detect_hardware,
    get_render_preset,
)
from creator_kit.publish_immich import deliver_files
from creator_kit.qc import run_qc


class CreatorKitTests(unittest.TestCase):
    def test_hardware_profiles_and_presets(self):
        vt = detect_hardware("videotoolbox")
        self.assertEqual(vt.backend, "videotoolbox")
        self.assertIn("h264_videotoolbox", build_h264_encode_args(vt))
        self.assertIn("bt709", build_h264_encode_args(vt))

        nv = detect_hardware("nvenc")
        self.assertEqual(nv.backend, "nvenc")
        nv_args = build_h264_encode_args(nv, video_rate="30M", max_rate="45M", buf_size="60M")
        self.assertIn("h264_nvenc", nv_args)
        self.assertIn("-rc", nv_args)
        self.assertIn("prores_ks", build_prores_422_args(nv))
        self.assertEqual(build_aac_encode_args(nv)[1], "aac")

        cpu = detect_hardware("cpu")
        self.assertIn("libx264", build_h264_encode_args(cpu))

        rev = get_render_preset("review", aspect="16:9")
        self.assertEqual((rev.width, rev.height, rev.video_rate), (1920, 1080, "5M"))
        vert = get_render_preset("4k", aspect="9:16")
        self.assertEqual((vert.width, vert.height, vert.video_rate), (2160, 3840, "30M"))

    def test_fonts_and_graphics_rendering(self):
        f_sans = load_sans_font(48, "semibold")
        f_lat = load_latin_font(24, "medium")
        f_mono = load_mono_font(20)
        self.assertIsNotNone(f_sans)
        self.assertIsNotNone(f_lat)
        self.assertIsNotNone(f_mono)

        lines = wrap_chinese("这是一句用来测试中文自动换行排版效果的字幕，看看切得均不均匀", f_sans, 600)
        self.assertGreaterEqual(len(lines), 1)

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            cap = build_caption_png("测试纯白柔影字幕效果", d / "cap.png", canvas_w=1920, scale=1.0)
            self.assertTrue((d / "cap.png").is_file())
            self.assertGreater(cap["max_line_w"], 0)

            build_chapter_header("CHAPTER 01", "外观与手感", 1, 4, d / "hdr.png", scale=1.0)
            self.assertTrue((d / "hdr.png").is_file())

            co = build_minimal_callout("机身重量", "255g", d / "co.png", canvas_w=1920, scale=1.0)
            self.assertTrue((d / "co.png").is_file())
            self.assertEqual(co["file"], "co.png")

    def test_verified_readonly_ingest(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            nas = root / "nas_raw" / "2026" / "12" / "21"
            nas.mkdir(parents=True)
            clip = nas / "VID_20261221_125439_077.mp4"
            clip.write_bytes(b"FAKE_MP4_DATA_1234567890")
            (nas / "VID_20261221_125439_077.lrv").write_bytes(b"LOWRES")
            other = root / "nas_raw" / "2026" / "12" / "18"
            other.mkdir(parents=True)
            (other / "OLD.mp4").write_bytes(b"OLD_CLIP")

            matched = discover_sources(root / "nas_raw", date_prefix="2026-12-21")
            self.assertEqual([p.name for p in matched], ["VID_20261221_125439_077.mp4"])

            proj = root / "10_Projects" / "2026-12-21_Test"
            res1 = ingest_to_project(root / "nas_raw", proj, date_prefix="2026-12-21")
            self.assertEqual(res1["count"], 1)
            self.assertEqual(res1["records"][0]["status"], "copied")
            self.assertTrue(clip.is_file())  # NAS source untouched

            # Second run verifies checksum and skips re-copy
            res2 = copy_verified(clip, proj / "footage" / "main_cam" / clip.name)
            self.assertEqual(res2["status"], "skipped_verified")

    def test_config_loader_and_mock_immich_delivery(self):
        albums_store: list[dict] = []
        album_links: dict[str, list[str]] = {}
        uploaded_checksums: list[str] = []

        class MockImmichHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                if self.path == "/api/albums":
                    raw = json.dumps(albums_store).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            def do_POST(self):
                clen = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(clen)
                if self.path == "/api/albums":
                    req = json.loads(body.decode("utf-8"))
                    aid = str(uuid.uuid4())
                    albums_store.append({"id": aid, "albumName": req["albumName"], "assetCount": 0})
                    raw = json.dumps({"id": aid, "albumName": req["albumName"]}).encode("utf-8")
                    self.send_response(201)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                elif self.path == "/api/assets":
                    uploaded_checksums.append(self.headers.get("x-immich-checksum", ""))
                    aid = str(uuid.uuid4())
                    raw = json.dumps({"id": aid, "status": "created"}).encode("utf-8")
                    self.send_response(201)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)

            def do_PUT(self):
                clen = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(clen).decode("utf-8"))
                alb_id = self.path.split("/")[3]
                album_links.setdefault(alb_id, []).extend(req["ids"])
                raw = json.dumps([{"id": i, "success": True} for i in req["ids"]]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = HTTPServer(("127.0.0.1", 0), MockImmichHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                cfg_file = root / "local.config.json"
                cfg_file.write_text(json.dumps({"workspace_root": str(root / "ws"), "immich_album_name": "Creator_Out"}), encoding="utf-8")
                cfg = load_creator_config(config_path=cfg_file)
                self.assertEqual(cfg.immich_album_name, "Creator_Out")

                vid = root / "demo_4k.mp4"
                c1 = root / "cover_4x3.jpg"
                c2 = root / "cover_3x4.jpg"
                vid.write_bytes(b"DEMO_VIDEO_BYTES")
                c1.write_bytes(b"COVER_4X3")
                c2.write_bytes(b"COVER_3X4")
                nas_out = root / "nas_out"

                res = deliver_files(
                    [vid, c1, c2],
                    immich_url=f"http://127.0.0.1:{srv.server_port}",
                    api_key="dummy-key",
                    album_name="Creator_Out",
                    nas_output_root=nas_out,
                    nas_subfolder="2026/Demo",
                )
                self.assertEqual(len(res["uploaded"]), 3)
                self.assertEqual(len(uploaded_checksums), 3)
                self.assertEqual(len(album_links[res["album_id"]]), 3)
                self.assertTrue((nas_out / "2026" / "Demo" / "demo_4k.mp4").is_file())
                self.assertTrue((nas_out / "2026" / "Demo" / "cover_3x4.jpg").is_file())
        finally:
            srv.shutdown()
            srv.server_close()

    def test_qc_end_to_end_if_ffmpeg_available(self):
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("ffmpeg/ffprobe not installed")
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            mp4 = d / "sample.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "128k",
                    "-movflags", "+faststart", str(mp4),
                ],
                check=True,
            )
            summary = run_qc(mp4, d / "qc", interval_s=1.0)
            self.assertTrue(summary["decode_ok"])
            self.assertEqual(summary["resolution"], "640x360")
            self.assertTrue((d / "qc" / "frames_timeline.jpg").is_file())


if __name__ == "__main__":
    unittest.main()
