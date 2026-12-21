#!/usr/bin/env python3
"""Read-only footage ingest from NAS (local mount / SMB UNC / SSH) into local project footage/.

Safety contract:
  - Strictly read-only on NAS sources (never modifies, moves, or deletes NAS originals).
  - Copies to local NVMe SSD for reliable multi-worker FFmpeg decoding and rendering.
  - Verifies file size and SHA-256 checksum on every copied asset and writes ingest_manifest.json.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil

from .config import load_creator_config

MEDIA_EXTS = {".mp4", ".mov", ".m4v", ".insv", ".jpg", ".jpeg", ".png", ".heic", ".wav", ".mp3", ".m4a"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_verified(src: Path, dst: Path) -> dict:
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_size = src.stat().st_size
    if dst.exists() and dst.stat().st_size == src_size:
        src_sha = sha256_file(src)
        dst_sha = sha256_file(dst)
        if src_sha == dst_sha:
            return {"source": str(src), "dest": str(dst), "size_bytes": src_size, "sha256": dst_sha, "status": "skipped_verified"}

    tmp = dst.with_suffix(dst.suffix + ".part")
    try:
        shutil.copy2(src, tmp)
        if tmp.stat().st_size != src_size:
            raise RuntimeError(f"Size mismatch for {src.name}: expected {src_size}, got {tmp.stat().st_size}")
        src_sha = sha256_file(src)
        tmp_sha = sha256_file(tmp)
        if src_sha != tmp_sha:
            raise RuntimeError(f"SHA-256 mismatch for {src.name}")
        tmp.replace(dst)
        return {"source": str(src), "dest": str(dst), "size_bytes": src_size, "sha256": tmp_sha, "status": "copied"}
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def discover_sources(source_root: Path, *, date_prefix: str = "") -> list[Path]:
    """Find media files under source_root, optionally filtered by date path like '2026/12/21' or '2026-12-21'."""
    if source_root.is_file():
        return [source_root]
    if not source_root.exists():
        raise FileNotFoundError(f"Source path not accessible: {source_root}")

    norm_date = date_prefix.strip().replace("-", "/") if date_prefix else ""
    out: list[Path] = []
    for p in sorted(source_root.rglob("*")):
        if not p.is_file() or p.name.startswith("."):
            continue
        if p.suffix.lower() not in MEDIA_EXTS:
            continue
        # Exclude low-res proxy files (e.g., Insta360 .lrv)
        if p.suffix.lower() == ".lrv":
            continue
        if norm_date:
            rel_posix = p.relative_to(source_root).as_posix()
            compact = norm_date.replace("/", "")
            if norm_date not in rel_posix and compact not in p.name:
                continue
        out.append(p)
    return out


def ingest_to_project(
    source_root: Path,
    project_dir: Path,
    *,
    subdir: str = "main_cam",
    date_prefix: str = "",
    dry_run: bool = False,
) -> dict:
    files = discover_sources(source_root, date_prefix=date_prefix)
    footage_dir = project_dir / "footage" / subdir
    records: list[dict] = []

    if dry_run:
        for f in files:
            records.append({"source": str(f), "dest": str(footage_dir / f.name), "size_bytes": f.stat().st_size, "status": "dry_run"})
        return {"project": str(project_dir), "count": len(records), "records": records}

    footage_dir.mkdir(parents=True, exist_ok=True)
    for f in files:
        rec = copy_verified(f, footage_dir / f.name)
        print(f"[{rec['status']}] {f.name} ({rec['size_bytes'] / (1024 * 1024):.1f} MiB)", flush=True)
        records.append(rec)

    manifest_path = project_dir / "footage" / "ingest_manifest.json"
    existing: list[dict] = []
    if manifest_path.is_file():
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8")).get("records", [])
        except Exception:
            existing = []
    by_dest = {r["dest"]: r for r in existing if "dest" in r}
    for r in records:
        by_dest[r["dest"]] = r

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source_root": str(source_root),
        "records": list(by_dest.values()),
    }
    manifest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"project": str(project_dir), "count": len(records), "records": records}


def main() -> int:
    cfg = load_creator_config()
    ap = argparse.ArgumentParser(description="Read-only verified ingest of NAS camera footage to local project SSD.")
    ap.add_argument("--project", required=True, help="Project folder name under 10_Projects/ or absolute path")
    ap.add_argument("--camera", choices=("luna", "sony", "custom"), default="luna", help="Configured camera source")
    ap.add_argument("--source", type=Path, default=None, help="Explicit source file or folder (overrides --camera)")
    ap.add_argument("--date", default="", help="Optional date filter, e.g. 2026-12-21 or 2026/12/21")
    ap.add_argument("--subdir", default="main_cam", help="Subdirectory under footage/ (default: main_cam)")
    ap.add_argument("--dry-run", action="store_true", help="List matched files without copying")
    args = ap.parse_args()

    proj = Path(args.project)
    if not proj.is_absolute():
        proj = cfg.projects_root / args.project

    if args.source:
        src = args.source
    elif args.camera == "luna":
        if not cfg.nas_raw_luna:
            raise SystemExit("NAS_RAW_LUNA is not configured in local.config.json / .env")
        src = Path(cfg.nas_raw_luna)
    elif args.camera == "sony":
        if not cfg.nas_raw_sony:
            raise SystemExit("NAS_RAW_SONY is not configured in local.config.json / .env")
        src = Path(cfg.nas_raw_sony)
    else:
        raise SystemExit("--source is required when --camera=custom")

    res = ingest_to_project(src, proj, subdir=args.subdir, date_prefix=args.date, dry_run=args.dry_run)
    print(f"Done: {res['count']} file(s) -> {proj / 'footage' / args.subdir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
