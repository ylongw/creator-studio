#!/usr/bin/env python3
"""Make 10-bit editing intermediates from Sony Rec.709 or S-Log3 Cine originals (macOS + Windows)."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile


REC709 = {key: "bt709" for key in ("color_primaries", "color_transfer", "color_space")}
GYRO_FIELDS = {"original": {"gyroscope": True}, "stabilized": {}, "zooming": {"fovs": True}}
SONY_LOG = {
    "CaptureGammaEquation": "s-log3-cine",
    "CaptureColorPrimaries": "s-gamut3-cine",
    "CodingEquations": "rec709",
}


def probe(path: Path):
    return json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
            text=True,
        )
    )["streams"]


def gyroflow_command() -> str:
    candidates: list[str | Path | None] = [
        os.environ.get("GYROFLOW_BIN"),
        shutil.which("gyroflow"),
    ]
    if platform.system() == "Darwin":
        candidates += [
            Path.home() / "Applications/Gyroflow.app/Contents/MacOS/gyroflow",
            Path("/Applications/Gyroflow.app/Contents/MacOS/gyroflow"),
        ]
    elif platform.system() == "Windows":
        local_app = Path(os.environ.get("LOCALAPPDATA", ""))
        prog_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        candidates += [
            shutil.which("gyroflow.exe"),
            prog_files / "Gyroflow/gyroflow.exe",
            local_app / "Programs/Gyroflow/gyroflow.exe",
            Path("C:/Tools/Gyroflow/gyroflow.exe"),
        ]

    for path in candidates:
        if path and Path(path).is_file() and (platform.system() == "Windows" or os.access(path, os.X_OK)):
            return str(path)
    raise ValueError("找不到 Gyroflow CLI。请设置 GYROFLOW_BIN 或安装 Gyroflow（仅 Sony A7C II 手持增稳需要）。")


def run_gyroflow(command: list[str], log: Path) -> None:
    with log.open("wb") as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        tail = log.read_text(errors="replace").splitlines()[-12:]
        raise ValueError("\n".join(tail))


def check_slog3(source: Path) -> None:
    metadata = json.loads(
        subprocess.check_output(
            [
                "exiftool", "-j", "-a", "-G4", "-AcquisitionRecordGroupItemName",
                "-AcquisitionRecordGroupItemValue", str(source),
            ],
            text=True,
        )
    )[0]
    settings = {
        name: metadata.get(key.removesuffix("Name") + "Value")
        for key, name in metadata.items()
        if key.endswith(":AcquisitionRecordGroupItemName")
    }
    if any(settings.get(key) != value for key, value in SONY_LOG.items()):
        raise ValueError("全范围素材需要 Sony 元数据确认为 S-Gamut3.Cine / S-Log3 和 Rec.709 YCbCr 矩阵。")


def stabilize(source: Path, output_dir: Path, executable: str, zoom_limit: float) -> None:
    source = source.resolve(strict=True)
    output = output_dir / f"{source.stem}_gyroflow.mov"
    if output.exists():
        raise ValueError(f"目标文件已存在: {output}")

    streams = probe(source)
    video = next((s for s in streams if s["codec_type"] == "video"), {})
    if not any(s.get("codec_tag_string") == "rtmd" for s in streams):
        raise ValueError("找不到 Sony RTMD。请使用相机原片。")
    if video.get("pix_fmt") != "yuv422p10le":
        raise ValueError("本流程已验证的输入是 10-bit 4:2:2 素材。")
    slog3 = video.get("color_range") == "pc"
    if slog3:
        check_slog3(source)
    elif video.get("color_range") != "tv" or any(video.get(k) != v for k, v in REC709.items()):
        raise ValueError("需要有限范围 Rec.709 直出素材，或全范围 Sony S-Gamut3.Cine / S-Log3 原片。")
    timecode = next((s["tags"]["timecode"] for s in streams if "timecode" in s.get("tags", {})), None)
    preset = {
        "version": 2,
        "stabilization": {
            "max_zoom": zoom_limit,
            "max_zoom_iterations": 10,
            "adaptive_zoom_window": 4.0,
            "adaptive_zoom_method": 1,
            "horizon_lock_amount": 0.0,
        },
    }
    command = [executable, str(source), "--no-gpu-decoding", "--preset", json.dumps(preset)]
    print(f"处理 {source.name}", flush=True)
    with tempfile.TemporaryDirectory(prefix=".gyroflow-", dir=output_dir) as temporary:
        directory = Path(temporary)
        frames_path = directory / "frames.json"
        run_gyroflow(
            command + [
                "--export-metadata", f"3:{frames_path}",
                "--export-metadata-fields", json.dumps(GYRO_FIELDS),
            ],
            directory / "metadata.log",
        )
        frames = json.loads(frames_path.read_text(encoding="utf-8"))
        if not any(any(frame.get("org_gyro", [])) for frame in frames):
            raise ValueError("Gyroflow 没有读到可用的陀螺仪数据。")
        print(f"  陀螺仪数据已读入，增稳渲染 {len(frames)} 帧", flush=True)

        rendered = directory / "render.mov"
        parameters = {
            "codec": "ProRes",
            "codec_options": "ProRes 422",
            "pixel_format": "P210LE",
            "output_path": str(rendered),
            "output_width": video["width"],
            "output_height": video["height"],
            "use_gpu": True,
            "audio": False,
        }
        run_gyroflow(command + ["--out-params", json.dumps(parameters)], directory / "render.log")

        tagged = directory / "tagged.mov"
        remux = [
            "ffmpeg", "-nostdin", "-v", "error", "-i", str(rendered), "-i", str(source),
            "-map", "0:v:0", "-map", "1:a?", "-map_metadata", "-1", "-c", "copy",
        ]
        if slog3:
            remux += [
                "-bsf:v", "prores_metadata=colorspace=bt709",
                "-colorspace", "bt709", "-color_range", "tv", "-movflags", "+write_colr",
                "-metadata", "comment=Sony S-Gamut3.Cine / S-Log3, ProRes video levels",
            ]
        else:
            remux += [
                "-bsf:v", "prores_metadata=color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-color_range", "tv", "-movflags", "+write_colr",
            ]
        if timecode:
            remux += ["-timecode", timecode]
        subprocess.run(remux + [str(tagged)], check=True)

        processed = probe(tagged)
        dimensions_and_timing = ("width", "height", "avg_frame_rate", "nb_frames", "start_time", "duration")
        if any(processed[0].get(k) != video.get(k) for k in dimensions_and_timing):
            raise ValueError("输出的画面规格、帧数或时间轴与原片不一致。")
        output_colors = {"color_space": "bt709"} if slog3 else REC709
        if any(processed[0].get(k) != v for k, v in output_colors.items()):
            raise ValueError("输出的色彩标记与预期不一致。")
        if slog3 and any(processed[0].get(k, "unknown") != "unknown" for k in ("color_transfer", "color_primaries")):
            raise ValueError("S-Log3 中间片带有不适用的显示色彩标记。")
        if (processed[0].get("codec_name"), processed[0].get("pix_fmt")) != ("prores", "yuv422p10le"):
            raise ValueError("输出规格应为 10-bit 4:2:2 ProRes。")
        if timecode and processed[0].get("tags", {}).get("timecode") != timecode:
            raise ValueError("输出的时间码与原片不一致。")
        audio_keys = ("codec_name", "sample_rate", "channels", "start_time", "duration")
        if ([tuple(s.get(k) for k in audio_keys) for s in streams if s["codec_type"] == "audio"]
                != [tuple(s.get(k) for k in audio_keys) for s in processed if s["codec_type"] == "audio"]):
            raise ValueError("输出的音频规格或时间轴与原片不一致。")
        shutil.move(str(tagged), str(output))
    print(output, flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--zoom-limit", type=float, default=112.0, help="Gyroflow 缩放上限（%%）")
    parser.add_argument("sources", nargs="+", type=Path)
    args = parser.parse_args()
    if not 100 < args.zoom_limit <= 300:
        parser.error("--zoom-limit 必须大于 100 且不超过 300")
    try:
        executable = gyroflow_command()
    except ValueError as error:
        parser.error(str(error))
    output_dir = args.out_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    failed = False
    for source in args.sources:
        try:
            stabilize(source, output_dir, executable, args.zoom_limit)
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            failed = True
            print(f"{source.name} 处理失败\n{error}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
