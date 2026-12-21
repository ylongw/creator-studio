"""Cross-platform FFmpeg hardware acceleration & render preset helper (macOS VideoToolbox / Windows NVENC / CPU)."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import os
import platform
import subprocess


@dataclass(frozen=True)
class HardwareProfile:
    system: str
    backend: str          # "videotoolbox" | "nvenc" | "cpu"
    hwaccel_args: tuple[str, ...]
    video_encoder: str
    audio_encoder: str
    prores_encoder: str
    recommended_workers: int


@dataclass(frozen=True)
class RenderPreset:
    name: str             # "review" | "1080p" | "4k"
    width: int
    height: int
    video_rate: str
    max_rate: str
    buf_size: str
    audio_rate: str


PRESETS_16X9: dict[str, RenderPreset] = {
    "review": RenderPreset("review", 1920, 1080, "5M", "8M", "12M", "192k"),
    "1080p": RenderPreset("1080p", 1920, 1080, "12M", "18M", "24M", "320k"),
    "4k": RenderPreset("4k", 3840, 2160, "30M", "45M", "60M", "320k"),
}

PRESETS_9X16: dict[str, RenderPreset] = {
    "review": RenderPreset("review", 1080, 1920, "5M", "8M", "12M", "192k"),
    "1080p": RenderPreset("1080p", 1080, 1920, "12M", "18M", "24M", "320k"),
    "4k": RenderPreset("4k", 2160, 3840, "30M", "45M", "60M", "320k"),
}


def get_render_preset(name: str = "review", *, aspect: str = "16:9") -> RenderPreset:
    table = PRESETS_9X16 if aspect in ("9:16", "vertical", "portrait") else PRESETS_16X9
    key = name.lower().strip()
    if key not in table:
        raise ValueError(f"Unknown preset '{name}'. Expected one of: {', '.join(table)}")
    return table[key]


@lru_cache(maxsize=1)
def _ffmpeg_encoders_text() -> str:
    try:
        return subprocess.check_output(
            ["ffmpeg", "-hide_banner", "-encoders"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except Exception:
        return ""


@lru_cache(maxsize=1)
def _has_nvidia_gpu() -> bool:
    try:
        r = subprocess.run(
            ["nvidia-smi", "-L"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.returncode == 0 and "GPU" in r.stdout
    except Exception:
        return False


def detect_hardware(force_backend: str | None = None) -> HardwareProfile:
    """Detect best available FFmpeg hardware profile for the host OS."""
    sys_name = platform.system()
    forced = (force_backend or os.environ.get("CREATOR_HW_BACKEND") or "").strip().lower()
    encoders = _ffmpeg_encoders_text()
    cpu_cnt = os.cpu_count() or 4

    if forced == "videotoolbox" or (not forced and sys_name == "Darwin" and "h264_videotoolbox" in encoders):
        return HardwareProfile(
            system=sys_name,
            backend="videotoolbox",
            hwaccel_args=("-hwaccel", "videotoolbox"),
            video_encoder="h264_videotoolbox",
            audio_encoder="aac_at" if "aac_at" in encoders else "aac",
            prores_encoder="prores_videotoolbox" if "prores_videotoolbox" in encoders else "prores_ks",
            recommended_workers=min(8, max(2, cpu_cnt // 2)),
        )

    if forced == "nvenc" or (not forced and "h264_nvenc" in encoders and _has_nvidia_gpu()):
        # Consumer GeForce cards support 5-8 concurrent NVENC sessions (driver >= 550); 4 workers balances VRAM & throughput
        return HardwareProfile(
            system=sys_name,
            backend="nvenc",
            hwaccel_args=("-hwaccel", "cuda"),
            video_encoder="h264_nvenc",
            audio_encoder="aac",
            prores_encoder="prores_ks",
            recommended_workers=min(4, max(2, cpu_cnt // 3)),
        )

    return HardwareProfile(
        system=sys_name,
        backend="cpu",
        hwaccel_args=(),
        video_encoder="libx264",
        audio_encoder="aac",
        prores_encoder="prores_ks",
        recommended_workers=min(4, max(1, cpu_cnt // 2)),
    )


def build_h264_encode_args(
    hw: HardwareProfile,
    *,
    video_rate: str = "12M",
    max_rate: str = "18M",
    buf_size: str = "24M",
    gop: int = 60,
    no_bframes: bool = True,
) -> list[str]:
    """Return consistent Rec.709 H.264 High avc1 encoding flags across macOS VideoToolbox, NVIDIA NVENC, and libx264."""
    common_color = [
        "-pix_fmt", "yuv420p",
        "-color_range", "tv",
        "-colorspace", "bt709",
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
    ]
    bf_args = ["-bf", "0"] if no_bframes else []

    if hw.backend == "videotoolbox":
        return [
            "-c:v", "h264_videotoolbox",
            "-profile:v", "high",
            "-tag:v", "avc1",
            *bf_args, "-g", str(gop),
            "-b:v", video_rate, "-maxrate", max_rate, "-bufsize", buf_size,
            *common_color,
        ]

    if hw.backend == "nvenc":
        return [
            "-c:v", "h264_nvenc",
            "-preset", "p5",
            "-rc", "vbr",
            "-multipass", "qres",
            "-profile:v", "high",
            "-tag:v", "avc1",
            *bf_args, "-g", str(gop),
            "-b:v", video_rate, "-maxrate", max_rate, "-bufsize", buf_size,
            *common_color,
        ]

    return [
        "-c:v", "libx264",
        "-preset", "medium",
        "-profile:v", "high",
        "-tag:v", "avc1",
        *bf_args, "-g", str(gop),
        "-b:v", video_rate, "-maxrate", max_rate, "-bufsize", buf_size,
        *common_color,
    ]


def build_aac_encode_args(hw: HardwareProfile, *, sample_rate: int = 48000, bitrate: str = "320k") -> list[str]:
    return ["-c:a", hw.audio_encoder, "-ar", str(sample_rate), "-ac", "2", "-b:a", bitrate]


def build_prores_422_args(hw: HardwareProfile) -> list[str]:
    if hw.prores_encoder == "prores_videotoolbox":
        return ["-c:v", "prores_videotoolbox", "-profile:v", "standard", "-pix_fmt", "p210le"]
    return ["-c:v", "prores_ks", "-profile:v", "2", "-vendor", "apl0", "-pix_fmt", "yuv422p10le"]
