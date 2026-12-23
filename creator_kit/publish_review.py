#!/usr/bin/env python3
"""Whitelist-only, SHA-256 verified, atomic review package publisher (Windows & macOS -> NAS 01_Review).

Publishes ONLY lightweight review artifacts (1080p review MP4, normalized qc/summary.json,
first-level QC sheets, markdown docs, and versioned covers) to NAS 01_Review — never touches
raw footage, 4K masters, .work caches, or NAS-owned review_notes.json.

Supports both:
  - Direct filesystem / SMB destination (--dest-dir or NAS_REVIEW_DIR)
  - SSH + SFTP destination (--ssh-host nas --remote-dir /path/to/Creator/01_Review)
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import struct
import subprocess as sp
import tempfile
import urllib.parse
import urllib.request
import uuid

from .config import load_creator_config

ALLOWED_DOCS = {"edl.md", "report.md", "specs.md", "publish_copy.md", "发布文案.md", "README.md"}
ALLOWED_QC_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_COVER_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v"}
BLOCKED_VIDEO_TOKENS = ("4k", "母带", "master")
DEFAULT_MAX_VIDEO_MIB = 250.0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check_mp4_faststart(path: Path) -> bool | None:
    """Return True if moov precedes mdat, False if mdat precedes moov, None if not an ISO BMFF container."""
    try:
        file_size = path.stat().st_size
        pos = 0
        moov_pos: int | None = None
        mdat_pos: int | None = None
        with path.open("rb") as fh:
            while pos + 8 <= file_size:
                fh.seek(pos)
                hdr = fh.read(16)
                if len(hdr) < 8:
                    break
                size = struct.unpack(">I", hdr[:4])[0]
                btype = hdr[4:8]
                hdr_len = 8
                if size == 1 and len(hdr) >= 16:
                    size = struct.unpack(">Q", hdr[8:16])[0]
                    hdr_len = 16
                elif size == 0:
                    size = file_size - pos
                if size < hdr_len:
                    break
                if btype == b"moov" and moov_pos is None:
                    moov_pos = pos
                elif btype == b"mdat" and mdat_pos is None:
                    mdat_pos = pos
                if moov_pos is not None and mdat_pos is not None:
                    break
                pos += size
        if moov_pos is None or mdat_pos is None:
            return None
        return moov_pos < mdat_pos
    except OSError:
        return None


def _is_blocked_master_name(name: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in BLOCKED_VIDEO_TOKENS)


def select_review_video(vdir: Path, explicit_video: Path | None = None, *, allow_large: bool = False) -> Path:
    """Select the single 1080p review MP4 from edit/<version>, strictly refusing 4K masters."""
    if explicit_video is not None:
        vp = explicit_video.resolve()
        if not vp.is_file():
            raise FileNotFoundError(f"Review video not found: {vp}")
    else:
        candidates = [
            f
            for f in sorted(vdir.iterdir())
            if f.is_file() and f.suffix.lower() in VIDEO_EXTS and not f.name.startswith(".")
        ]
        # Prefer explicit review-labeled videos; reject 4K masters automatically
        non_master = [f for f in candidates if not _is_blocked_master_name(f.name)]
        preferred = [f for f in non_master if ("审阅" in f.name or "review" in f.name.lower() or "1080p" in f.name.lower())]
        picked = preferred or non_master
        if not picked:
            raise FileNotFoundError(
                f"No eligible 1080p review video found in {vdir} (4K/master videos are excluded from 01_Review)."
            )
        vp = picked[0]

    if not allow_large and _is_blocked_master_name(vp.name):
        raise ValueError(f"Refusing to publish 4K/master file to 01_Review: {vp.name} (pass --allow-large to override)")
    size_mib = vp.stat().st_size / (1024 * 1024)
    if not allow_large and size_mib > DEFAULT_MAX_VIDEO_MIB:
        raise ValueError(
            f"Refusing to publish oversized video ({size_mib:.1f} MiB > {DEFAULT_MAX_VIDEO_MIB:.0f} MiB): {vp.name}"
        )
    return vp


def _normalize_qc_summary(qc_sum: Path, video_name: str) -> bytes:
    """Return UTF-8 JSON bytes with the 'video' field normalized to bare filename for cross-platform NAS scanning."""
    data = json.loads(qc_sum.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = dict(data)
        data["video"] = video_name
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def collect_review_package(
    project_dir: Path,
    version: str,
    *,
    explicit_video: Path | None = None,
    include_covers: bool = True,
    allow_large: bool = False,
) -> dict:
    """Collect whitelisted review package files and compute deterministic SHA-256 manifest."""
    ver = version.strip().lower()
    if not ver or "/" in ver or "\\" in ver or ver.startswith("."):
        raise ValueError(f"Invalid version identifier: {version!r}")

    vdir = project_dir / "edit" / ver
    if not vdir.is_dir():
        raise FileNotFoundError(f"Version directory not found: {vdir}")

    video = select_review_video(vdir, explicit_video=explicit_video, allow_large=allow_large)
    faststart = check_mp4_faststart(video)

    # Rel paths inside edit/<ver>/
    edit_files: dict[str, Path | bytes] = {video.name: video}

    qc_dir = vdir / "qc"
    qc_sum = qc_dir / "summary.json"
    if qc_sum.is_file():
        edit_files["qc/summary.json"] = _normalize_qc_summary(qc_sum, video.name)
    if qc_dir.is_dir():
        for img in sorted(qc_dir.iterdir()):
            if img.is_file() and img.suffix.lower() in ALLOWED_QC_IMAGE_EXTS and not img.name.startswith("."):
                edit_files[f"qc/{img.name}"] = img

    for dname in sorted(ALLOWED_DOCS):
        dp = vdir / dname
        if dp.is_file():
            edit_files[dname] = dp

    # Covers: edit/<ver>/covers/ takes precedence over project-level covers/<ver>/ or covers/
    cover_files: dict[str, Path] = {}
    if include_covers:
        cover_sources: list[Path] = []
        for cdir in (vdir / "covers", project_dir / "covers" / ver):
            if cdir.is_dir():
                for img in sorted(cdir.iterdir()):
                    if img.is_file() and img.suffix.lower() in ALLOWED_COVER_EXTS and not img.name.startswith("."):
                        cover_sources.append(img)
        if not cover_sources and (project_dir / "covers").is_dir():
            for img in sorted((project_dir / "covers").iterdir()):
                if img.is_file() and img.suffix.lower() in ALLOWED_COVER_EXTS and not img.name.startswith("."):
                    cover_sources.append(img)
        for img in cover_sources:
            # Ensure filename carries version tag so scanner dedup never collapses across versions
            name = img.name if ver in img.name.lower() else f"{ver}_{img.name}"
            cover_files.setdefault(name, img)

    manifest_entries: dict[str, str] = {}
    for rel, src in sorted(edit_files.items()):
        digest = hashlib.sha256(src).hexdigest() if isinstance(src, bytes) else sha256_file(src)
        manifest_entries[f"edit/{ver}/{rel}"] = digest
    for name, src in sorted(cover_files.items()):
        manifest_entries[f"covers/{ver}/{name}"] = sha256_file(src)

    package_digest = hashlib.sha256(
        json.dumps(manifest_entries, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    return {
        "project": project_dir.name,
        "version": ver,
        "video": video,
        "faststart": faststart,
        "edit_files": edit_files,
        "cover_files": cover_files,
        "checksums": manifest_entries,
        "package_sha256": package_digest,
    }


def _write_staged_tree(stage_root: Path, pkg: dict) -> None:
    ver = pkg["version"]
    for rel, src in pkg["edit_files"].items():
        dst = stage_root / "edit" / ver / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(src, bytes):
            dst.write_bytes(src)
        else:
            shutil.copy2(src, dst)
    for name, src in pkg["cover_files"].items():
        dst = stage_root / "covers" / ver / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    meta_dst = stage_root / "edit" / ver / ".review_package.json"
    meta_dst.write_text(
        json.dumps(
            {
                "project": pkg["project"],
                "version": ver,
                "package_sha256": pkg["package_sha256"],
                "checksums": pkg["checksums"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def publish_local(pkg: dict, dest_root: Path) -> dict:
    """Atomically publish a review package into a local or SMB-mounted 01_Review directory."""
    proj_dest = dest_root.resolve() / pkg["project"]
    ver = pkg["version"]
    final_edit = proj_dest / "edit" / ver
    final_covers = proj_dest / "covers" / ver

    if final_edit.exists():
        marker = final_edit / ".review_package.json"
        if marker.is_file():
            try:
                existing = json.loads(marker.read_text(encoding="utf-8"))
                if existing.get("package_sha256") == pkg["package_sha256"]:
                    return {"status": "unchanged", "project": pkg["project"], "version": ver, "dest": str(final_edit)}
            except Exception:
                pass
        raise FileExistsError(
            f"Version {pkg['project']}/{ver} already exists with different content at {final_edit}. "
            "Bump to a new version (e.g. vN+1) instead of overwriting."
        )

    (proj_dest / "edit").mkdir(parents=True, exist_ok=True)
    stage_root = proj_dest / f".staging-{ver}-{uuid.uuid4().hex[:8]}"
    try:
        stage_root.mkdir(parents=True, exist_ok=False)
        _write_staged_tree(stage_root, pkg)

        # Verify every copied file SHA-256 on destination filesystem
        for rel_key, expected in pkg["checksums"].items():
            actual = sha256_file(stage_root / rel_key)
            if actual != expected:
                raise IOError(f"Checksum mismatch after copy for {rel_key}: {actual} != {expected}")

        # Commit covers first, then edit/<ver> atomically
        staged_covers = stage_root / "covers" / ver
        if staged_covers.is_dir():
            (proj_dest / "covers").mkdir(parents=True, exist_ok=True)
            if not final_covers.exists():
                staged_covers.replace(final_covers)
        (stage_root / "edit" / ver).replace(final_edit)
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)

    return {"status": "published", "project": pkg["project"], "version": ver, "dest": str(final_edit)}


def _run_sftp_batch(ssh_host: str, lines: list[str], *, timeout: int = 300, check: bool = True) -> sp.CompletedProcess[str]:
    """Execute an SFTP batch script cleanly on both POSIX and Windows.

    Redirects stdout/stderr to a regular temp file rather than subprocess.PIPE because
    Win32-OpenSSH 10.x can deadlock on Python's non-overlapped anonymous pipes.
    """
    with tempfile.NamedTemporaryFile("w", suffix=".sftp", encoding="utf-8", delete=False) as tf:
        tf.write("\n".join(lines) + "\n")
        batch_path = Path(tf.name)
    out_path = batch_path.with_suffix(".log")
    try:
        with out_path.open("wb") as out_fh:
            proc = sp.run(
                ["sftp", "-o", "BatchMode=yes", "-b", str(batch_path), ssh_host],
                stdin=sp.DEVNULL,
                stdout=out_fh,
                stderr=sp.STDOUT,
                timeout=timeout,
                check=False,
            )
        output = out_path.read_text(encoding="utf-8", errors="replace") if out_path.is_file() else ""
        if check and proc.returncode != 0:
            raise sp.CalledProcessError(proc.returncode, proc.args, output=output)
        return sp.CompletedProcess(proc.args, proc.returncode, stdout=output, stderr="")
    finally:
        batch_path.unlink(missing_ok=True)
        out_path.unlink(missing_ok=True)


def publish_ssh(pkg: dict, ssh_host: str, remote_review_dir: str) -> dict:
    """Atomically publish a review package to NAS via pure SFTP batch (mkdir/put/rename, cross-platform Windows & macOS)."""
    proj = pkg["project"]
    ver = pkg["version"]
    base = remote_review_dir.rstrip("/")
    remote_proj = f"{base}/{proj}"
    remote_edit = f"{remote_proj}/edit/{ver}"
    remote_covers = f"{remote_proj}/covers/{ver}"
    stage_name = f".staging-{ver}-{uuid.uuid4().hex[:8]}"
    remote_stage = f"{remote_proj}/{stage_name}"

    with tempfile.TemporaryDirectory(prefix="review-stage-") as td:
        tmp_root = Path(td)
        # 1. Check if version already exists via SFTP ls + optional marker download
        ls_res = _run_sftp_batch(ssh_host, [f'ls "{remote_edit}"'], timeout=30, check=False)
        if ls_res.returncode == 0:
            marker_local = tmp_root / "remote_marker.json"
            get_res = _run_sftp_batch(
                ssh_host,
                [f'get "{remote_edit}/.review_package.json" "{marker_local.as_posix()}"'],
                timeout=30,
                check=False,
            )
            if get_res.returncode == 0 and marker_local.is_file():
                try:
                    existing = json.loads(marker_local.read_text(encoding="utf-8"))
                    if existing.get("package_sha256") == pkg["package_sha256"]:
                        return {"status": "unchanged", "project": proj, "version": ver, "dest": f"{ssh_host}:{remote_edit}"}
                except Exception:
                    pass
            raise FileExistsError(
                f"Remote version {proj}/{ver} already exists with different content at {ssh_host}:{remote_edit}. "
                "Bump to a new version (e.g. vN+1) instead of overwriting."
            )

        # 2. Stage normalized files locally (including normalized qc/summary.json & .review_package.json)
        local_stage = tmp_root / "pkg"
        local_stage.mkdir()
        _write_staged_tree(local_stage, pkg)

        # 3. Single SFTP batch: create staging dirs, upload all files, atomically rename into place
        sftp_lines: list[str] = [
            f'-mkdir "{base}"',
            f'-mkdir "{remote_proj}"',
            f'-mkdir "{remote_proj}/edit"',
            f'-mkdir "{remote_proj}/covers"',
            f'mkdir "{remote_stage}"',
            f'mkdir "{remote_stage}/edit"',
            f'mkdir "{remote_stage}/edit/{ver}"',
        ]
        if any(k.startswith(f"edit/{ver}/qc/") for k in pkg["checksums"]):
            sftp_lines.append(f'mkdir "{remote_stage}/edit/{ver}/qc"')
        if pkg["cover_files"]:
            sftp_lines.append(f'mkdir "{remote_stage}/covers"')
            sftp_lines.append(f'mkdir "{remote_stage}/covers/{ver}"')

        for local_fp in sorted(local_stage.rglob("*")):
            if local_fp.is_file():
                rel = local_fp.relative_to(local_stage).as_posix()
                sftp_lines.append(f'put "{local_fp.as_posix()}" "{remote_stage}/{rel}"')

        # Atomic commit via SFTP rename (covers first, then edit/<ver>)
        if pkg["cover_files"]:
            sftp_lines.append(f'-rename "{remote_stage}/covers/{ver}" "{remote_covers}"')
        sftp_lines.append(f'rename "{remote_stage}/edit/{ver}" "{remote_edit}"')
        # Clean empty staging dirs best-effort
        sftp_lines.extend([
            f'-rmdir "{remote_stage}/covers"',
            f'-rmdir "{remote_stage}/edit"',
            f'-rmdir "{remote_stage}"',
        ])

        _run_sftp_batch(ssh_host, sftp_lines, timeout=300, check=True)

    return {"status": "published", "project": proj, "version": ver, "dest": f"{ssh_host}:{remote_edit}"}


def trigger_review_refresh(review_url: str, token: str = "") -> bool:
    if not review_url:
        return False
    url = f"{review_url.rstrip('/')}/api/projects?refresh=1"
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status == 200


def main(argv: list[str] | None = None) -> int:
    cfg = load_creator_config()
    ap = argparse.ArgumentParser(description="Atomically publish a whitelisted 1080p review package to NAS 01_Review.")
    ap.add_argument("--project", required=True, help="Project folder name under projects_root (or full path)")
    ap.add_argument("--version", required=True, help="Version directory under edit/ (e.g. v1, v2)")
    ap.add_argument("--video", type=Path, default=None, help="Optional explicit review MP4 path")
    ap.add_argument("--dest-dir", type=Path, default=None, help="Local/SMB 01_Review root (overrides NAS_REVIEW_DIR)")
    ap.add_argument("--ssh-host", default="", help="SSH host alias (e.g. nas) for SFTP+SSH atomic publish")
    ap.add_argument("--remote-dir", default="", help="Remote 01_Review directory on --ssh-host")
    ap.add_argument("--no-covers", action="store_true", help="Skip publishing covers")
    ap.add_argument("--allow-large", action="store_true", help="Allow videos >250 MiB or matching master keywords")
    ap.add_argument("--dry-run", action="store_true", help="Inspect whitelisted files and checksums without copying")
    ap.add_argument("--no-refresh", action="store_true", help="Do not call review_url /api/projects?refresh=1")
    args = ap.parse_args(argv)

    proj_cand = Path(args.project).expanduser()
    project_dir = proj_cand.resolve() if proj_cand.is_dir() else (cfg.projects_root / args.project).resolve()
    if not project_dir.is_dir():
        raise SystemExit(f"Project directory not found: {project_dir}")

    pkg = collect_review_package(
        project_dir,
        args.version,
        explicit_video=args.video,
        include_covers=not args.no_covers,
        allow_large=args.allow_large,
    )

    if args.dry_run:
        print(json.dumps({
            "dry_run": True,
            "project": pkg["project"],
            "version": pkg["version"],
            "video": pkg["video"].name,
            "faststart": pkg["faststart"],
            "package_sha256": pkg["package_sha256"],
            "files": sorted(pkg["checksums"].keys()),
        }, ensure_ascii=False, indent=2))
        return 0

    ssh_host = args.ssh_host or cfg.nas_ssh_host
    remote_dir = args.remote_dir or cfg.nas_ssh_review_dir
    dest_dir = args.dest_dir or (Path(cfg.nas_review_dir) if cfg.nas_review_dir else None)

    if args.dest_dir is not None or (dest_dir and not args.ssh_host):
        assert dest_dir is not None
        res = publish_local(pkg, dest_dir)
    elif ssh_host and remote_dir:
        res = publish_ssh(pkg, ssh_host, remote_dir)
    else:
        raise SystemExit("Configure --dest-dir / NAS_REVIEW_DIR or --ssh-host + --remote-dir / NAS_SSH_REVIEW_DIR.")

    refreshed = False
    if not args.no_refresh and cfg.review_url:
        try:
            refreshed = trigger_review_refresh(cfg.review_url, cfg.review_token)
        except Exception as exc:
            print(f"WARN refresh failed: {exc}")

    rel_video = f"{pkg['project']}/edit/{pkg['version']}/{pkg['video'].name}"
    direct_url = f"{cfg.review_url}/?v={urllib.parse.quote(rel_video, safe='/')}" if cfg.review_url else rel_video
    print(json.dumps({**res, "faststart": pkg["faststart"], "refreshed": refreshed, "review_url": direct_url}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
