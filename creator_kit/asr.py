#!/usr/bin/env python3
"""Cross-platform voiceover transcription helper (faster-whisper CUDA on Windows, CPU/auto fallback on macOS/Linux)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform


def _fmt_srt_ts(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def transcribe_file(
    media_path: Path,
    out_dir: Path,
    *,
    model_size: str = "medium",
    language: str = "zh",
    device: str = "auto",
) -> dict:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "faster-whisper is not installed. Install with: uv pip install faster-whisper"
        ) from exc

    chosen_device = device
    compute_type = "int8"
    if chosen_device == "auto":
        if platform.system() != "Darwin":
            try:
                import ctranslate2
                if ctranslate2.get_cuda_device_count() > 0:
                    chosen_device = "cuda"
                    compute_type = "float16"
                else:
                    chosen_device = "cpu"
            except Exception:
                chosen_device = "cpu"
        else:
            chosen_device = "cpu"
    elif chosen_device == "cuda":
        compute_type = "float16"

    model = WhisperModel(model_size, device=chosen_device, compute_type=compute_type)
    segments_iter, info = model.transcribe(
        str(media_path),
        language=language or None,
        vad_filter=True,
        word_timestamps=True,
    )

    segments = []
    srt_lines = []
    for idx, seg in enumerate(segments_iter, 1):
        text = seg.text.strip()
        if not text:
            continue
        segments.append({
            "index": idx,
            "start": round(float(seg.start), 3),
            "end": round(float(seg.end), 3),
            "text": text,
            "words": [
                {"start": round(float(w.start), 3), "end": round(float(w.end), 3), "word": w.word}
                for w in (seg.words or [])
            ],
        })
        srt_lines.append(f"{idx}\n{_fmt_srt_ts(seg.start)} --> {_fmt_srt_ts(seg.end)}\n{text}\n")

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = media_path.stem
    srt_path = out_dir / f"{stem}.srt"
    json_path = out_dir / f"{stem}.transcript.json"
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
    payload = {
        "source": media_path.name,
        "language": getattr(info, "language", language),
        "device": chosen_device,
        "model": model_size,
        "segments": segments,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"srt": str(srt_path), "json": str(json_path), "segments": len(segments), "device": chosen_device}


def main() -> int:
    ap = argparse.ArgumentParser(description="Transcribe camera clip audio to SRT + word-level JSON.")
    ap.add_argument("media", type=Path, help="Input video or audio file")
    ap.add_argument("--out-dir", type=Path, default=None, help="Output folder (default: media parent)")
    ap.add_argument("--model", default="medium", help="Whisper model size (default: medium)")
    ap.add_argument("--language", default="zh", help="Language code (default: zh)")
    ap.add_argument("--device", default="auto", choices=("auto", "cuda", "cpu"))
    args = ap.parse_args()

    res = transcribe_file(
        args.media.resolve(strict=True),
        (args.out_dir or args.media.parent).resolve(),
        model_size=args.model,
        language=args.language,
        device=args.device,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
