import json
import tempfile
import unittest
from pathlib import Path

from creator_kit import draft_uploader as du


class DraftUploaderTests(unittest.TestCase):
    def test_stage_ascii_asset_creates_clean_ascii_path_from_cjk_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "测试中文视频_4K母带.mp4"
            src.write_bytes(b"ftypisom-mock-video")
            stage_dir = root / "stage"
            stage_dir.mkdir()

            staged = du.stage_ascii_asset(src, stage_dir, "video")
            self.assertEqual(staged.name, "video.mp4")
            self.assertTrue(staged.is_file())
            self.assertEqual(staged.read_bytes(), b"ftypisom-mock-video")
            self.assertTrue(str(staged).isascii())

    def test_prompts_enforce_dual_4x3_3x4_covers_and_never_publish(self) -> None:
        self.assertEqual(set(du.PLATFORMS.keys()), {"bilibili", "douyin"})
        self.assertNotIn("xiaohongshu", du.PLATFORMS)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vid = root / "video.mp4"
            c43 = root / "cover_4x3.jpg"
            c34 = root / "cover_3x4.jpg"
            for p in (vid, c43, c34):
                p.write_bytes(b"dummy")

            for key, spec in du.PLATFORMS.items():
                prompt = du.build_cua_prompt(
                    spec,
                    video_path=vid,
                    cover_4x3_path=c43,
                    cover_3x4_path=c34,
                    title="测试标题",
                    description="测试简介 #标签",
                    tags=["标签A", "标签B"],
                    partition="科技数码" if key == "bilibili" else "",
                    reuse_tab=False,
                )
                self.assertIn(spec.draft_button_hint, prompt)
                self.assertIn(spec.publish_button_forbidden, prompt)
                self.assertIn("4:3", prompt)
                self.assertIn("3:4", prompt)
                self.assertIn(str(c43), prompt)
                self.assertIn(str(c34), prompt)
                self.assertIn("app.setValue", prompt)
                self.assertIn("MRTR", prompt)

    def test_dry_run_cli_validates_files_and_prints_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vid = root / "中文片名_4K.mp4"
            c43 = root / "cover_4x3.jpg"
            c34 = root / "cover_3x4.jpg"
            desc = root / "desc.txt"
            vid.write_bytes(b"0" * 1024)
            c43.write_bytes(b"1" * 256)
            c34.write_bytes(b"2" * 256)
            desc.write_text("简介正文\n#数码评测", encoding="utf-8")

            rc = du.main([
                "--platform", "douyin",
                "--video", str(vid),
                "--cover-4x3", str(c43),
                "--cover-3x4", str(c34),
                "--title", "ADAM D3V 实测",
                "--desc-file", str(desc),
                "--tags", "桌面音箱,监听音箱",
                "--skip-lock-check",
                "--dry-run",
            ])
            self.assertEqual(rc, 0)

    def test_extract_last_screenshots_reads_events_jsonl(self) -> None:
        import base64
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ev = root / "events.jsonl"
            sample_b64 = base64.b64encode(b"\xff\xd8\xffmockjpg").decode()
            lines = [
                json.dumps({
                    "type": "item.completed",
                    "item": {
                        "type": "mcp_tool_call",
                        "server": "cua_repl",
                        "result": {"content": [{"type": "image", "data": sample_b64}]},
                    },
                })
            ]
            ev.write_text("\n".join(lines) + "\n", encoding="utf-8")
            out_dir = root / "shots"
            saved = du.extract_last_screenshots(ev, out_dir, limit=2)
            self.assertEqual(len(saved), 1)
            self.assertEqual(Path(saved[0]).read_bytes(), b"\xff\xd8\xffmockjpg")


if __name__ == "__main__":
    unittest.main()
