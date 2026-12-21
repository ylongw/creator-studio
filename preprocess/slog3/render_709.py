#!/usr/bin/env python3
"""Apply one S-Log3 / S-Gamut3.Cine transform and export an SDR ProRes 422 clip (macOS + Windows)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from creator_kit.platform_hw import build_prores_422_args, detect_hardware

TIMING = ("avg_frame_rate", "start_time", "duration", "nb_frames")
VIDEO = ("width", "height", *TIMING)
REC709 = ("color_primaries", "color_space", "color_transfer")


def probe(path: Path):
    streams = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
            text=True,
        )
    )["streams"]
    return next(s for s in streams if s["codec_type"] == "video"), streams


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log_video", type=Path)
    parser.add_argument("--camera-original", required=True, type=Path)
    parser.add_argument("--input-range", choices=("full", "limited"), required=True)
    parser.add_argument("--lut", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    input_path = args.log_video.resolve(strict=True)
    original_path = args.camera_original.resolve(strict=True)
    lut = args.lut.resolve(strict=True)
    output = args.output.resolve()
    if output.suffix.lower() != ".mov" or output.exists():
        parser.error("--output 必须指向一个新的 .mov 文件")
    video, _ = probe(input_path)
    original, streams = probe(original_path)
    if any(video.get(key) != original.get(key) for key in VIDEO):
        parser.error("灰片的分辨率或画面时间轴与原片不一致")
    timecode = next((s["tags"]["timecode"] for s in streams if "timecode" in s.get("tags", {})), None)

    hw = detect_hardware()
    prores_args = build_prores_422_args(hw)
    pix_fmt_filter = "format=yuv422p10le,format=p210le" if hw.prores_encoder == "prores_videotoolbox" else "format=yuv422p10le"

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".rec709-", dir=output.parent) as temp:
        directory = Path(temp)
        # Copy LUT locally (cross-platform; avoids Windows symlink privilege issues and FFmpeg filter path escaping)
        shutil.copy2(lut, directory / "look.cube")
        staged = directory / "video.mov"
        filters = (
            f"zscale=matrixin=709:rangein={args.input_range}:range=full,format=gbrpf32le,"
            "lut3d=file=look.cube:interp=tetrahedral,"
            "zscale=matrixin=gbr:matrix=709:rangein=full:range=limited:dither=ordered,"
            f"{pix_fmt_filter},"
            "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
        )
        command = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
            "-i", str(input_path), "-i", str(original_path), "-map", "0:v:0", "-map", "1:a?",
            "-map_metadata", "-1", "-vf", filters, "-fps_mode", "passthrough",
            *prores_args,
            "-c:a", "copy", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-color_range", "tv", "-movflags", "+write_colr",
            "-bsf:v", "prores_metadata=color_primaries=bt709:color_trc=bt709:colorspace=bt709",
        ]
        if timecode:
            command += ["-timecode", timecode]
        subprocess.run(command + [str(staged)], cwd=directory, check=True)
        rendered, rendered_streams = probe(staged)
        if any(rendered.get(key) != video.get(key) for key in VIDEO):
            raise ValueError("导出的尺寸或画面时间轴和灰片不一致")
        if rendered.get("pix_fmt") != "yuv422p10le" or any(rendered.get(key) != "bt709" for key in REC709):
            raise ValueError("导出必须是 10-bit 4:2:2 Rec.709")
        if timecode and rendered.get("tags", {}).get("timecode") != timecode:
            raise ValueError("导出的时间码与原片不一致")
        audio_keys = ("codec_name", "sample_rate", "channels", "start_time", "duration")
        expected_audio = [tuple(s.get(key) for key in audio_keys) for s in streams if s["codec_type"] == "audio"]
        rendered_audio = [
            tuple(s.get(key) for key in audio_keys) for s in rendered_streams if s["codec_type"] == "audio"
        ]
        if rendered_audio != expected_audio:
            raise ValueError("导出的音轨或时间轴与原片不一致")
        shutil.move(str(staged), str(output))
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
