"""On-demand asynchronous 1080p streaming proxy generator.

Auto-selects hardware acceleration per platform:
  - macOS: Apple VideoToolbox (h264_videotoolbox + aac_at)
  - Windows / Linux with NVIDIA GPU: NVENC (h264_nvenc + aac), with automatic libx264 fallback
  - Fallback: libx264 + aac
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import platform
import subprocess
import threading
import time

_NVENC_CHECK_LOCK = threading.Lock()
_NVENC_AVAILABLE: bool | None = None


def _has_nvenc() -> bool:
    global _NVENC_AVAILABLE
    with _NVENC_CHECK_LOCK:
        if _NVENC_AVAILABLE is not None:
            return _NVENC_AVAILABLE
        try:
            out = subprocess.check_output(
                ["ffmpeg", "-hide_banner", "-encoders"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            _NVENC_AVAILABLE = "h264_nvenc" in out
        except Exception:
            _NVENC_AVAILABLE = False
        return _NVENC_AVAILABLE


class ProxyManager:
    def __init__(
        self,
        cache_dir: Path,
        *,
        max_height: int = 1080,
        video_bitrate: str = "5M",
        enabled: bool = True,
    ):
        self.enabled = bool(enabled)
        self.cache_dir = cache_dir.resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_height = int(max_height)
        self.video_bitrate = str(video_bitrate)
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._pool: ThreadPoolExecutor | None = (
            ThreadPoolExecutor(max_workers=2, thread_name_prefix="proxy") if self.enabled else None
        )

    def key_for(self, vp: Path) -> str:
        st = vp.stat()
        raw = f"{vp.as_posix()}|{st.st_size}|{st.st_mtime_ns}|{self.max_height}|{self.video_bitrate}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def path_for(self, vp: Path) -> Path:
        return self.cache_dir / f"{self.key_for(vp)}_{vp.stem}_1080p.mp4"

    def status_for(self, vp: Path) -> dict:
        if not self.enabled:
            return {"status": "disabled", "enabled": False, "error": "Server-side proxy transcoding is disabled"}
        dst = self.path_for(vp)
        pkey = self.key_for(vp)
        if dst.is_file() and dst.stat().st_size > 1024:
            return {"status": "ready", "enabled": True, "key": pkey, "size_mib": round(dst.stat().st_size / (1024 * 1024), 2)}
        with self._lock:
            job = self._jobs.get(pkey)
        return dict(job) if job else {"status": "none", "enabled": True, "key": pkey}

    def _build_commands(self, vp: Path, tmp: Path) -> list[list[str]]:
        vf = f"scale=-2:'min({self.max_height},ih)':flags=lanczos"
        cmds: list[list[str]] = []

        if platform.system() == "Darwin":
            cmds.append([
                "ffmpeg", "-nostdin", "-v", "error", "-y",
                "-hwaccel", "videotoolbox",
                "-i", str(vp),
                "-vf", vf,
                "-c:v", "h264_videotoolbox", "-profile:v", "high", "-tag:v", "avc1",
                "-b:v", self.video_bitrate, "-maxrate", "8M", "-bufsize", "12M",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac_at", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart",
                str(tmp),
            ])
        elif _has_nvenc():
            cmds.append([
                "ffmpeg", "-nostdin", "-v", "error", "-y",
                "-i", str(vp),
                "-vf", vf,
                "-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23",
                "-profile:v", "high", "-tag:v", "avc1",
                "-b:v", self.video_bitrate, "-maxrate", "8M", "-bufsize", "12M",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart",
                str(tmp),
            ])

        # Universal software fallback
        cmds.append([
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-i", str(vp),
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-profile:v", "high", "-tag:v", "avc1",
            "-maxrate", "8M", "-bufsize", "12M",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            str(tmp),
        ])
        return cmds

    def ensure(self, vp: Path) -> dict:
        if not self.enabled or self._pool is None:
            return {"status": "disabled", "enabled": False, "error": "Server-side proxy transcoding is disabled"}
        dst = self.path_for(vp)
        pkey = self.key_for(vp)
        if dst.is_file() and dst.stat().st_size > 1024:
            return {"status": "ready", "enabled": True, "key": pkey, "size_mib": round(dst.stat().st_size / (1024 * 1024), 2)}

        with self._lock:
            job = self._jobs.get(pkey)
            if job and job["status"] in ("queued", "running"):
                return dict(job)
            self._jobs[pkey] = {"status": "queued", "key": pkey, "started_at": time.time()}

        def _run():
            tmp = dst.with_suffix(".tmp.mp4")
            with self._lock:
                self._jobs[pkey] = {"status": "running", "key": pkey, "started_at": time.time()}
            last_exc: Exception | None = None
            try:
                for cmd in self._build_commands(vp, tmp):
                    try:
                        if tmp.exists():
                            tmp.unlink()
                        subprocess.run(cmd, check=True)
                        last_exc = None
                        break
                    except Exception as exc:
                        last_exc = exc
                if last_exc is not None:
                    raise last_exc
                tmp.replace(dst)
                with self._lock:
                    self._jobs[pkey] = {
                        "status": "ready",
                        "key": pkey,
                        "size_mib": round(dst.stat().st_size / (1024 * 1024), 2),
                    }
            except Exception as exc:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except Exception:
                        pass
                with self._lock:
                    self._jobs[pkey] = {"status": "error", "key": pkey, "error": str(exc)}

        self._pool.submit(_run)
        return {"status": "queued", "key": pkey}

    def shutdown(self):
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
