#!/usr/bin/env python3
"""Deliver final rendered master video + cover images:
  1. Optional local backup/archive copy into configured NAS output folder (strictly additive).
  2. Stream-upload via Immich REST API (4 MiB chunks, SHA-1 dedup) and add into target album (default: Creator_Out).
  3. Optional Bark push notification with publish copy for quick manual posting on mobile.

Never touches Immich internal storage directories directly — strictly uses official HTTP REST API.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import mimetypes
from pathlib import Path
import shutil
import time
import urllib.parse
import urllib.request
import uuid
from zoneinfo import ZoneInfo

from .config import load_creator_config

try:
    TZ = ZoneInfo("Asia/Shanghai")
except Exception:
    TZ = timezone(timedelta(hours=8))
CHUNK_SIZE = 4 * 1024 * 1024
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic"}
MEDIA_EXTS = VIDEO_EXTS | IMAGE_EXTS


def _sha1_hex(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(CHUNK_SIZE), b""):
            h.update(chunk)
    return h.hexdigest()


def _connect(base_url: str, timeout: int = 600) -> tuple[http.client.HTTPConnection, str]:
    parsed = urllib.parse.urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    prefix = parsed.path.rstrip("/")
    if parsed.scheme == "https":
        conn: http.client.HTTPConnection = http.client.HTTPSConnection(host, port, timeout=timeout)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    return conn, prefix


def _api_json(base_url: str, api_key: str, method: str, endpoint: str, body: dict | None = None, timeout: int = 30):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "x-api-key": api_key,
        "Accept": "application/json",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base_url.rstrip('/')}{endpoint}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def ensure_album(base_url: str, api_key: str, album_name: str) -> str:
    """Find an existing Immich album by exact name, or create it and return its UUID."""
    albums = _api_json(base_url, api_key, "GET", "/api/albums")
    for alb in albums:
        if alb.get("albumName") == album_name:
            return str(alb["id"])
    created = _api_json(base_url, api_key, "POST", "/api/albums", {"albumName": album_name})
    album_id = str(created["id"])
    uuid.UUID(album_id)
    return album_id


def add_assets_to_album(base_url: str, api_key: str, album_id: str, asset_ids: list[str]) -> dict:
    if not asset_ids:
        return {"added": 0}
    # Batch in chunks of 50 to avoid large payloads
    results = []
    for i in range(0, len(asset_ids), 50):
        batch = asset_ids[i : i + 50]
        res = _api_json(base_url, api_key, "PUT", f"/api/albums/{album_id}/assets", {"ids": batch})
        results.append(res)
    return {"batches": len(results), "count": len(asset_ids)}


def upload_asset_streaming(
    base_url: str,
    api_key: str,
    file_path: Path,
    *,
    device_id: str = "creator-studio",
) -> tuple[str, str]:
    """Stream-upload a file to Immich and return (asset_id, status: created|duplicate)."""
    if not file_path.is_file():
        raise FileNotFoundError(f"Upload source not found: {file_path}")

    checksum = _sha1_hex(file_path)
    st = file_path.stat()
    ts_iso = datetime.fromtimestamp(st.st_mtime, tz=TZ).isoformat(timespec="seconds")
    file_size = st.st_size
    mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    boundary = f"----CreatorImmich{uuid.uuid4().hex}"
    device_asset_id = f"{device_id}-{checksum[:16]}-{file_size}"

    fields: list[tuple[str, str]] = [
        ("deviceAssetId", device_asset_id),
        ("deviceId", device_id),
        ("fileCreatedAt", ts_iso),
        ("fileModifiedAt", ts_iso),
        ("filename", file_path.name),
    ]

    text_parts = [
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n"
        ).encode("utf-8")
        for k, v in fields
    ]
    safe_name = file_path.name.replace('"', "_")
    file_header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="assetData"; filename="{safe_name}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8")
    closing = f"\r\n--{boundary}--\r\n".encode("utf-8")
    total_length = sum(len(p) for p in text_parts) + len(file_header) + file_size + len(closing)

    conn, prefix = _connect(base_url)
    try:
        conn.putrequest("POST", f"{prefix}/api/assets")
        conn.putheader("Host", urllib.parse.urlparse(base_url).netloc)
        conn.putheader("x-api-key", api_key)
        conn.putheader("x-immich-checksum", checksum)
        conn.putheader("Accept", "application/json")
        conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
        conn.putheader("Content-Length", str(total_length))
        conn.endheaders()

        for part in text_parts:
            conn.send(part)
        conn.send(file_header)
        with file_path.open("rb") as f:
            while True:
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                conn.send(chunk)
        conn.send(closing)

        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        if resp.status not in (200, 201):
            raise RuntimeError(f"Immich upload HTTP {resp.status}: {body[:240]}")
        data = json.loads(body)
        asset_id = str(data.get("id", ""))
        uuid.UUID(asset_id)
        status = str(data.get("status", "created"))
        return asset_id, status
    finally:
        conn.close()


def backup_to_nas_output(files: list[Path], nas_output_root: Path, subfolder: str) -> list[Path]:
    """Copy delivered master video + covers into NAS archive output folder without deleting originals."""
    target_dir = nas_output_root / subfolder
    target_dir.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for src in files:
        dst = target_dir / src.name
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)
        copied.append(dst)
    return copied


def send_bark(bark_url: str, title: str, body: str) -> None:
    if not bark_url:
        return
    payload = json.dumps({"title": title, "body": body, "group": "CreatorStudio"}).encode("utf-8")
    req = urllib.request.Request(
        bark_url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def deliver_files(
    files: list[Path],
    *,
    immich_url: str,
    api_key: str,
    album_name: str = "Creator_Out",
    nas_output_root: Path | None = None,
    nas_subfolder: str = "",
    bark_url: str = "",
    notify_title: str = "",
    notify_body: str = "",
    throttle_s: float = 0.0,
) -> dict:
    if not files:
        raise ValueError("No files specified for delivery.")
    for f in files:
        if not f.is_file():
            raise FileNotFoundError(f"Missing file: {f}")

    backed_up: list[str] = []
    if nas_output_root and nas_subfolder:
        backed_up = [str(p) for p in backup_to_nas_output(files, nas_output_root, nas_subfolder)]

    album_id = ensure_album(immich_url, api_key, album_name)
    uploaded: list[dict] = []
    asset_ids: list[str] = []
    for idx, f in enumerate(files, 1):
        aid, status = upload_asset_streaming(immich_url, api_key, f)
        asset_ids.append(aid)
        uploaded.append({"file": f.name, "asset_id": aid, "status": status, "size_mib": round(f.stat().st_size / (1024 * 1024), 2)})
        print(f"[{idx}/{len(files)}] {status}: {f.name} ({uploaded[-1]['size_mib']} MiB)", flush=True)
        if throttle_s > 0 and idx < len(files):
            time.sleep(throttle_s)

    add_assets_to_album(immich_url, api_key, album_id, asset_ids)

    if bark_url and notify_title:
        try:
            send_bark(bark_url, notify_title, notify_body or f"已上传 {len(files)} 个文件至 Immich 相册 {album_name}")
        except Exception as err:
            print(f"WARN Bark push failed: {err}", flush=True)

    return {
        "album_name": album_name,
        "album_id": album_id,
        "backed_up": backed_up,
        "uploaded": uploaded,
    }


def main() -> int:
    cfg = load_creator_config()
    ap = argparse.ArgumentParser(description="Backup master video + covers to NAS and upload to Immich album.")
    ap.add_argument("files", nargs="+", type=Path, help="Video and cover files (e.g. master_4k.mp4 cover_4x3.jpg cover_3x4.jpg)")
    ap.add_argument("--album", default=cfg.immich_album_name, help="Immich album name (default: Creator_Out)")
    ap.add_argument("--nas-subfolder", default="", help="Optional subfolder under NAS_OUTPUT_DIR (e.g. 2026/MyProject)")
    ap.add_argument("--no-nas-backup", action="store_true", help="Skip NAS output backup copy")
    ap.add_argument("--title", default="", help="Optional Bark notification title")
    ap.add_argument("--copy-file", type=Path, default=None, help="Optional publish_copy.md file to include in Bark body")
    ap.add_argument("--throttle", type=float, default=0.0, help="Seconds to pause between uploads")
    args = ap.parse_args()

    if not cfg.immich_url or not cfg.immich_api_key:
        raise SystemExit("IMMICH_URL and IMMICH_API_KEY must be set in local.config.json / .env")

    nas_root = None if args.no_nas_backup else (Path(cfg.nas_output_dir) if cfg.nas_output_dir else None)
    body = ""
    if args.copy_file and args.copy_file.is_file():
        body = args.copy_file.read_text(encoding="utf-8").strip()[:1200]

    res = deliver_files(
        args.files,
        immich_url=cfg.immich_url,
        api_key=cfg.immich_api_key,
        album_name=args.album,
        nas_output_root=nas_root,
        nas_subfolder=args.nas_subfolder,
        bark_url=cfg.bark_push_url,
        notify_title=args.title,
        notify_body=body,
        throttle_s=args.throttle,
    )
    print(f"Delivered {len(res['uploaded'])} file(s) -> Immich album '{res['album_name']}'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
