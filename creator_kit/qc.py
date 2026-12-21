#!/usr/bin/env python3
"""Cross-platform automated video QC suite (probe, full decode, EBU R128 loudness, black/silence detect, contact sheet)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw

from .fonts import load_mono_font


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_contact_sheet(
    thumbs: list[tuple[str, Path]],
    out_path: Path,
    *,
    cols: int = 4,
    tw: int = 640,
    th: int = 360,
) -> None:
    if not thumbs:
        return
    rows = math.ceil(len(thumbs) / cols)
    sheet = Image.new("RGB", (cols * tw, rows * th), (16, 18, 22))
    draw = ImageDraw.Draw(sheet)
    fnt = load_mono_font(22 if tw <= 640 else 26)
    for i, (lbl, p) in enumerate(thumbs):
        with Image.open(p) as im:
            r, c = divmod(i, cols)
            sheet.paste(im.resize((tw, th)), (c * tw, r * th))
        lw = int(fnt.getlength(lbl)) + 20
        lh = 36 if tw <= 640 else 42
        draw.rectangle(
            (c * tw + tw - lw - 8, r * th + th - lh - 6, c * tw + tw - 8, r * th + th - 6),
            fill=(0, 0, 0),
        )
        draw.text((c * tw + tw - lw + 2, r * th + th - lh - 1), lbl, fill=(255, 230, 80), font=fnt)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=92)


def run_qc(
    video_path: Path,
    qc_dir: Path | None = None,
    *,
    interval_s: float = 10.0,
    expected_frames: int | None = None,
    tick_per_frame: int | None = None,
) -> dict:
    video = video_path.resolve(strict=True)
    out_dir = (qc_dir or (video.parent / "qc")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(video)],
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    )
    (out_dir / "probe.json").write_text(json.dumps(probe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    v = next(s for s in probe["streams"] if s["codec_type"] == "video")
    a = next((s for s in probe["streams"] if s["codec_type"] == "audio"), None)
    dur = float(probe["format"]["duration"])
    w, h = int(v["width"]), int(v["height"])

    dec = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "info", "-nostats", "-xerror", "-i", str(video),
            "-vf", "blackdetect=d=0.15:pix_th=0.10", "-f", "null", "-",
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    (out_dir / "decode.log").write_text(dec.stderr, encoding="utf-8")
    decode_ok = dec.returncode == 0
    blacks = [ln.strip() for ln in dec.stderr.splitlines() if "black_start:" in ln]

    lufs = tp = "N/A"
    silences: list[str] = []
    if a is not None:
        aud = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "info", "-nostats", "-i", str(video),
                "-af", "ebur128=peak=true,silencedetect=noise=-50dB:d=0.40", "-f", "null", "-",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        (out_dir / "audio.log").write_text(aud.stderr, encoding="utf-8")
        for ln in aud.stderr.splitlines():
            if "I:" in ln and "LUFS" in ln and "Threshold" not in ln:
                lufs = ln.split("I:")[1].strip()
            if "Peak:" in ln and "dBFS" in ln:
                tp = ln.split("Peak:")[1].strip()
            if "silence_start:" in ln or "silence_end:" in ln:
                silences.append(ln.strip())

    pts_ok: bool | None = None
    if expected_frames is not None and tick_per_frame is not None:
        pkt_out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "packet=pts", "-of", "csv=p=0", str(video),
            ],
            text=True,
            encoding="utf-8",
            errors="replace",
        ).splitlines()
        pts_vals = [int(ln.split(",")[0]) for ln in pkt_out if ln.strip()]
        pts_ok = len(pts_vals) == expected_frames and all(
            pts_vals[i] == i * tick_per_frame for i in range(len(pts_vals))
        )

    is_vertical = h > w
    tw, th = (360, 640) if is_vertical else (640, 360)
    shots_dir = out_dir / "frames_timeline"
    shots_dir.mkdir(exist_ok=True)
    thumbs: list[tuple[str, Path]] = []
    t = min(1.0, max(0.1, dur * 0.05))
    end_t = max(dur - 0.3, t + 0.01)
    while t < end_t:
        p = shots_dir / f"t_{t:05.1f}s.jpg"
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-y",
                "-ss", f"{t:.2f}", "-i", str(video),
                "-frames:v", "1",
                "-vf", f"scale={tw}:{th}:out_range=pc,format=yuvj420p",
                "-strict", "unofficial",
                "-q:v", "3", str(p),
            ],
            check=True,
        )
        thumbs.append((f"{t:05.1f}s", p))
        t += max(1.0, interval_s)
    make_contact_sheet(thumbs, out_dir / "frames_timeline.jpg", cols=4, tw=tw, th=th)

    v_mbps = int(v.get("bit_rate", 0) or probe["format"].get("bit_rate", 0) or 0) / 1e6
    a_desc = "none"
    if a is not None:
        a_kbps = int(a.get("bit_rate", 0) or 0) / 1e3
        a_desc = f"{a['codec_name']} {a.get('sample_rate', '?')}Hz {a.get('channels', '?')}ch {a_kbps:.1f}kbps"

    summary = {
        "video": str(video),
        "size_mib": round(video.stat().st_size / (1024 * 1024), 2),
        "sha256": sha256_file(video),
        "duration_s": round(dur, 3),
        "resolution": f"{w}x{h}",
        "fps": v.get("avg_frame_rate", ""),
        "nb_frames": int(v.get("nb_frames", 0) or 0),
        "codec": f"{v.get('codec_name')} ({v.get('profile')}) / {v.get('pix_fmt')}",
        "video_mbps": round(v_mbps, 2),
        "color": f"{v.get('color_primaries')}/{v.get('color_transfer')}/{v.get('color_space')} ({v.get('color_range')})",
        "audio": a_desc,
        "loudness": lufs,
        "true_peak": tp,
        "decode_ok": decode_ok,
        "pts_ok": pts_ok,
        "black_events": len(blacks),
        "silence_events": len(silences),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Run automated cross-platform video QC.")
    ap.add_argument("video", type=Path, help="Path to rendered MP4/MOV video")
    ap.add_argument("--qc-dir", type=Path, default=None, help="Output QC directory (default: <video_dir>/qc)")
    ap.add_argument("--interval", type=float, default=10.0, help="Contact sheet frame interval in seconds")
    args = ap.parse_args()
    summary = run_qc(args.video, args.qc_dir, interval_s=args.interval)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["decode_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
