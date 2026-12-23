from __future__ import annotations

import json
import math
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import unittest

from creator_kit import looks, voice_fx


class LookPresetTests(unittest.TestCase):
    def test_builtin_looks_registry_and_lut_validity(self):
        items = looks.list_looks()
        names = {item["name"] for item in items}
        self.assertTrue({"sony_a7c2_nt", "clean_natural", "a7c2_photo_match"}.issubset(names))

        nt = looks.load_look("sony_a7c2_nt")
        lut_path = Path(nt["_lut3d_path"])
        self.assertTrue(lut_path.is_file(), f"Missing LUT: {lut_path}")
        lines = [ln.strip() for ln in lut_path.read_text(encoding="ascii").splitlines() if ln.strip() and not ln.startswith("#")]
        self.assertIn("LUT_3D_SIZE 33", lines)
        data_lines = [ln for ln in lines if ln[0].isdigit()]
        self.assertEqual(len(data_lines), 33 ** 3)
        # Verify soft lifted black floor (~0.052) and highlight ceiling (~0.965)
        r0, g0, b0 = [float(v) for v in data_lines[0].split()]
        self.assertGreater(r0, 0.04)
        self.assertLess(r0, 0.07)
        r1, g1, b1 = [float(v) for v in data_lines[-1].split()]
        self.assertGreater(r1, 0.94)
        self.assertLess(r1, 0.99)

    def test_extra_dir_overrides_builtin_look(self):
        with tempfile.TemporaryDirectory() as td:
            custom = Path(td) / "warm_test.json"
            custom.write_text(json.dumps({
                "name": "warm_test",
                "title": "Custom Warm Test",
                "pipeline": {"bit_depth": 10, "gamma": 0.96, "cas_strength": 0.15},
            }), encoding="utf-8")
            vf = looks.build_look_vf("warm_test", width=1920, height=1080, extra_dirs=(td,))
            self.assertIn("zscale=w=1920:h=1080", vf)
            self.assertIn("cas=strength=0.150:planes=1", vf)

    def test_wb_filter_and_ffmpeg_execution(self):
        wb = looks.build_wb_filter((220, 200, 180))
        self.assertIn("colorchannelmixer=", wb)
        vf = looks.build_look_vf("sony_a7c2_nt", width=320, height=180, wb_rgb=(215, 205, 197))
        self.assertIn("lut3d=file=", vf)
        self.assertIn("cas=strength=0.250:planes=1", vf)

        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        with tempfile.TemporaryDirectory() as td:
            out_mp4 = Path(td) / "graded.mp4"
            sp.run(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=0.4",
                 "-vf", vf, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out_mp4)],
                check=True,
            )
            self.assertTrue(out_mp4.is_file() and out_mp4.stat().st_size > 1000)


class VoiceFxPresetTests(unittest.TestCase):
    def test_builtin_voice_registry_and_af_compile(self):
        items = voice_fx.list_voice_fx()
        names = {item["name"] for item in items}
        self.assertTrue({"luna_builtin_dereverb", "wireless_mic_clean"}.issubset(names))

        luna = voice_fx.load_voice_fx("luna_builtin_dereverb")
        af, lat = voice_fx.build_voice_af(luna, room_hz=418.0)
        self.assertIn("equalizer=f=418.0:t=q:w=1.40:g=-3.20", af)
        self.assertIn("agate=mode=downward", af)
        self.assertEqual(lat, 1200)

        wireless = voice_fx.load_voice_fx("wireless_mic_clean")
        af_w, lat_w = voice_fx.build_voice_af(wireless)
        self.assertIn("highpass=f=68", af_w)
        self.assertEqual(lat_w, 0)

    def test_wpe_dereverb_and_room_detection_and_ffmpeg_chain(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed")

        sr = 48000
        dur = 2.0
        n = int(sr * dur)
        t = np.arange(n, dtype=np.float32) / sr

        # Build realistic broadband speech-like bursts with a 380 Hz room resonance + late diffuse reverb tail
        rng = np.random.default_rng(42)
        burst = np.zeros(n, dtype=np.float32)
        for onset in (0.15, 0.72, 1.28):
            idx = int(onset * sr)
            ln = int(0.20 * sr)
            tt = np.arange(ln, dtype=np.float32) / sr
            env = np.sin(np.pi * np.arange(ln) / ln) ** 2
            # Mix modulated voice harmonics + broadband consonant energy so speech is non-stationary
            voiced = (
                0.28 * np.sin(2 * math.pi * (165 + 25 * np.sin(2 * math.pi * 6 * tt)) * tt)
                + 0.42 * np.sin(2 * math.pi * 380 * tt)
                + 0.25 * rng.standard_normal(ln).astype(np.float32)
            )
            burst[idx : idx + ln] += env * voiced
        # Convolve with an artificial 200 ms late-reverb room impulse response
        rir_len = int(0.22 * sr)
        rir = np.zeros(rir_len, dtype=np.float32)
        rir[0] = 1.0
        tail_idx = np.arange(int(0.025 * sr), rir_len)
        decay = np.exp(-(tail_idx - tail_idx[0]) / (0.065 * sr))
        rir[tail_idx] = 0.28 * decay * rng.standard_normal(len(tail_idx))
        reverb_sig = np.convolve(burst, rir)[:n].astype(np.float32)

        # 1. Room resonance detector should find ~380 Hz within [240, 480]
        peak_hz = voice_fx.detect_room_resonance_hz(reverb_sig, sr=sr)
        self.assertGreater(peak_hz, 355.0)
        self.assertLess(peak_hz, 405.0)

        # 2. WPE alone should strictly improve speech-to-late-tail ratio
        dry_est = voice_fx.wpe_dereverb(reverb_sig, sr=sr)
        self.assertEqual(len(dry_est), n)
        speech_mask = np.abs(burst) > 0.05
        tail_mask = (np.abs(burst) < 1e-4) & (t > 0.37) & (t < 0.68)
        ratio_before = float(np.sqrt(np.mean(reverb_sig[speech_mask] ** 2)) / (np.sqrt(np.mean(reverb_sig[tail_mask] ** 2)) + 1e-9))
        ratio_after = float(np.sqrt(np.mean(dry_est[speech_mask] ** 2)) / (np.sqrt(np.mean(dry_est[tail_mask] ** 2)) + 1e-9))
        self.assertGreater(ratio_after, ratio_before * 1.15)

        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg not installed")
        # 3. Full preset execution preserves exact sample length and further suppresses late reverb tail
        out_stereo, meta = voice_fx.process_voice_array(reverb_sig, preset="luna_builtin_dereverb", sr=sr)
        self.assertEqual(out_stereo.shape, (n, 2))
        self.assertTrue(np.isfinite(out_stereo).all())
        self.assertTrue(meta["wpe_enabled"])
        self.assertIsNotNone(meta["detected_room_hz"])
        mono_out = out_stereo[:, 0]
        ratio_full = float(np.sqrt(np.mean(mono_out[speech_mask] ** 2)) / (np.sqrt(np.mean(mono_out[tail_mask] ** 2)) + 1e-9))
        self.assertGreater(ratio_full, ratio_before * 1.10)


if __name__ == "__main__":
    unittest.main()
