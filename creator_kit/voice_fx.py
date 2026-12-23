"""Data-driven voice FX / dereverberation engine (presets/voice/*.json).

Turns echoey built-in camera microphone recordings (e.g. Insta360 Luna at arm's length)
into dry, warm, close-mic podcast quality via:
  1. Pure-NumPy STFT Weighted Prediction Error (WPE) blind dereverberation (zero neural metal artifacts)
  2. Automatic room-boxiness resonance detection (240–480 Hz) and surgical attenuation
  3. Mild FFT denoise with exact latency compensation + pre-compression downward expander (agate)
  4. Close-mic warmth / presence EQ, gentle de-essing, soft compression, and EBU R128 loudness normalization

New voice presets are added purely as JSON (or YAML) files under ``presets/voice/``.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess as sp
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VOICE_DIR = REPO_ROOT / "presets" / "voice"


def _load_structured(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
    elif path.suffix.lower() in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise RuntimeError(f"PyYAML is required to load {path.name}") from exc
        data = yaml.safe_load(raw)
    else:
        raise ValueError(f"Unsupported voice preset format: {path}")
    if not isinstance(data, dict):
        raise ValueError(f"Voice preset must be a mapping: {path}")
    return data


def _preset_dirs(extra_dirs: tuple[Path | str, ...] = ()) -> list[Path]:
    dirs: list[Path] = []
    for d in extra_dirs:
        p = Path(d)
        if p.is_dir():
            dirs.append(p)
    if DEFAULT_VOICE_DIR.is_dir():
        dirs.append(DEFAULT_VOICE_DIR)
    return dirs


def list_voice_fx(extra_dirs: tuple[Path | str, ...] = ()) -> list[dict[str, Any]]:
    """Return all available voice FX presets (project-local extra_dirs override built-ins)."""
    found: dict[str, dict[str, Any]] = {}
    for directory in reversed(_preset_dirs(extra_dirs)):
        for path in sorted(directory.iterdir()):
            if not path.is_file() or path.suffix.lower() not in (".json", ".yaml", ".yml"):
                continue
            data = _load_structured(path)
            name = str(data.get("name") or path.stem)
            entry = dict(data)
            entry["name"] = name
            entry["_path"] = str(path)
            found[name] = entry
    return [found[k] for k in sorted(found)]


def load_voice_fx(name: str, extra_dirs: tuple[Path | str, ...] = ()) -> dict[str, Any]:
    """Load a voice FX preset by name (or direct file path)."""
    candidate = Path(name)
    if candidate.is_file():
        data = _load_structured(candidate)
        data.setdefault("name", candidate.stem)
        data["_path"] = str(candidate.resolve())
        return data

    for item in list_voice_fx(extra_dirs=extra_dirs):
        if item["name"] == name:
            return item
    available = ", ".join(item["name"] for item in list_voice_fx(extra_dirs=extra_dirs))
    raise KeyError(f"Unknown voice FX preset '{name}'. Available: {available or '(none)'}")


def _require_numpy():
    try:
        import numpy as np
        return np
    except ImportError as exc:
        raise RuntimeError("numpy is required for creator_kit.voice_fx audio processing") from exc


def wpe_dereverb(
    mono: Any,
    *,
    sr: int = 48000,
    n_fft: int = 1024,
    hop: int = 256,
    delay: int = 3,
    taps: int = 12,
    iterations: int = 3,
    wet_freq_hz: list[float] | None = None,
    wet_mix: list[float] | None = None,
) -> Any:
    """Pure-NumPy single-channel STFT Weighted Prediction Error (WPE) blind dereverberation."""
    np = _require_numpy()
    audio = np.asarray(mono, dtype=np.float32).reshape(-1)
    if len(audio) < n_fft + (delay + taps + 2) * hop:
        return audio.copy()

    def _predict(signal, weights):
        history = np.lib.stride_tricks.sliding_window_view(signal, taps, axis=1)
        history = history[:, : signal.shape[1] - delay - taps + 1]
        response = signal[:, delay + taps - 1 :]
        sqrt_w = np.sqrt(weights[:, delay + taps - 1 :])
        x = np.ascontiguousarray(history * sqrt_w[:, :, None])
        rhs = response * sqrt_w
        hermitian = x.conj().transpose(0, 2, 1)
        gram = hermitian @ x
        cross = hermitian @ rhs[:, :, None]
        diag = np.arange(taps)
        scale = gram.trace(axis1=1, axis2=2).real / taps
        gram[:, diag, diag] += (0.008 * scale + 1e-6)[:, None]
        coeff = np.linalg.solve(gram, cross)[:, :, 0]
        predicted = np.zeros_like(signal)
        predicted[:, delay + taps - 1 :] = np.einsum("fti,fi->ft", history, coeff)
        return predicted

    window = np.sqrt(np.hanning(n_fft + 1)[:-1]).astype(np.float32)
    padding = n_fft // 2
    rem = (-len(audio)) % hop
    padded = np.pad(audio, (padding, padding + rem))
    blocks = np.lib.stride_tricks.sliding_window_view(padded, n_fft)[::hop]
    obs = np.ascontiguousarray(np.fft.rfft(blocks * window).T, dtype=np.complex64)
    residual = obs
    floor = np.maximum(1e-9, 0.003 * np.mean(np.abs(obs) ** 2, axis=1, keepdims=True))
    late = np.zeros_like(obs)
    for _ in range(max(1, int(iterations))):
        power = np.abs(residual) ** 2
        smooth = np.pad(power, ((0, 0), (1, 1)), mode="edge")
        variance = 0.25 * smooth[:, :-2] + 0.5 * power + 0.25 * smooth[:, 2:]
        late = _predict(obs, 1.0 / np.maximum(variance, floor))
        residual = obs - late

    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    f_pts = wet_freq_hz or [0, 140, 270, 1500, 4500, 12000, 24000]
    w_pts = wet_mix or [0.60, 0.69, 0.85, 0.85, 0.74, 0.70, 0.65]
    wet = np.interp(freqs, f_pts, w_pts).astype(np.float32)
    restored = obs - wet[:, None] * late

    frames = np.fft.irfft(restored.T, n=n_fft) * window
    out = np.zeros(len(padded), dtype=np.float64)
    norm = np.zeros_like(out)
    n_groups = n_fft // hop
    for i in range(n_groups):
        group = frames[i::n_groups]
        lo = i * hop
        hi = lo + group.size
        out[lo:hi] += group.ravel()
        norm[lo:hi].reshape(-1, n_fft)[:] += window ** 2
    keep = slice(padding, padding + len(audio))
    result = (out[keep] / np.maximum(norm[keep], 1e-8)).astype(np.float32)
    if not np.isfinite(result).all():
        raise ValueError("WPE produced non-finite samples")
    return result


def detect_room_resonance_hz(
    mono: Any,
    *,
    sr: int = 48000,
    search_min_hz: float = 240.0,
    search_max_hz: float = 480.0,
    default_hz: float = 420.0,
) -> float:
    """Estimate dominant room-boxiness resonance frequency within [search_min_hz, search_max_hz]."""
    np = _require_numpy()
    audio = np.asarray(mono, dtype=np.float32).reshape(-1)
    n_fft = 4096
    hop = 1024
    if len(audio) < n_fft:
        return float(default_hz)
    frames = np.lib.stride_tricks.sliding_window_view(audio, n_fft)[::hop]
    rms_f = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    thresh = float(np.percentile(rms_f, 70)) * 0.35
    active = frames[rms_f >= thresh]
    if len(active) == 0:
        return float(default_hz)
    win = np.hanning(n_fft).astype(np.float32)
    spec = np.mean(np.abs(np.fft.rfft(active * win, axis=1)) ** 2, axis=0)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    band = (freqs >= search_min_hz) & (freqs <= search_max_hz)
    if not np.any(band):
        return float(default_hz)
    band_freqs = freqs[band]
    band_power = spec[band]
    # Smooth slightly with 3-bin moving average to pick real room modes, not single harmonics
    if len(band_power) >= 5:
        kernel = np.array([0.2, 0.6, 0.2])
        band_power = np.convolve(band_power, kernel, mode="same")
    peak_hz = float(band_freqs[int(np.argmax(band_power))])
    return round(peak_hz, 1)


def _pcm_ffmpeg(args: list[str], audio: Any | None = None, *, sr: int = 48000):
    np = _require_numpy()
    fmt = ["-ar", str(sr), "-ac", "2", "-f", "f32le"]
    raw = sp.check_output(
        ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", *args, *fmt, "pipe:1"],
        input=None if audio is None else np.asarray(audio, dtype="<f4").tobytes(),
    )
    return np.frombuffer(raw, "<f4").reshape(-1, 2).copy()


def _measure_lufs(stereo: Any, *, sr: int = 48000) -> float:
    np = _require_numpy()
    fmt = ["-ar", str(sr), "-ac", "2", "-f", "f32le"]
    proc = sp.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", *fmt, "-i", "pipe:0", "-vn",
         "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
        input=np.asarray(stereo, dtype="<f4").tobytes(),
        capture_output=True,
        check=True,
    )
    text = proc.stderr.decode("utf-8", errors="replace")
    m = re.search(r'\{[^{}]*"input_i"[^{}]*\}', text)
    if not m:
        raise RuntimeError("Failed to parse EBU R128 loudness from ffmpeg output")
    return float(json.loads(m.group())["input_i"])


def build_voice_af(
    preset_data: dict[str, Any],
    *,
    room_hz: float | None = None,
) -> tuple[str, int]:
    """Assemble the FFmpeg ``-af`` chain and return ``(af_string, latency_samples_48k)``."""
    parts: list[str] = []
    notch = preset_data.get("auto_room_notch") or {}
    eff_room_hz = room_hz if room_hz is not None else float(notch.get("default_hz", 420.0))

    for step in preset_data.get("ffmpeg_chain", []):
        if step == "@auto_room_notch":
            if notch.get("enabled", False):
                q = float(notch.get("q", 1.4))
                cut = float(notch.get("cut_db", -3.2))
                parts.append(f"equalizer=f={eff_room_hz:.1f}:t=q:w={q:.2f}:g={cut:.2f}")
        else:
            parts.append(str(step))

    chain = ",".join(parts) if parts else "anull"
    latency = int(preset_data.get("latency_samples_48k", 1200 if "afftdn=" in chain else 0))
    return chain, latency


def process_voice_array(
    audio: Any,
    preset: str = "luna_builtin_dereverb",
    *,
    sr: int = 48000,
    context_before: Any | None = None,
    context_after: Any | None = None,
    room_hz_override: float | None = None,
    extra_dirs: tuple[Path | str, ...] = (),
) -> tuple[Any, dict[str, Any]]:
    """Process a voice array (mono or stereo float32) through a named preset.

    Returns ``(stereo_f32, metadata_dict)`` with exact input sample count preserved.
    """
    np = _require_numpy()
    cfg = load_voice_fx(preset, extra_dirs=extra_dirs)
    arr = np.asarray(audio, dtype=np.float32)
    mono = arr.mean(axis=1) if arr.ndim == 2 else arr.reshape(-1)
    n_orig = len(mono)

    # 1. Optional WPE blind dereverberation (with optional context padding for clean filter convergence)
    wpe_cfg = cfg.get("wpe") or {}
    if wpe_cfg.get("enabled", False):
        pre = np.asarray(context_before, dtype=np.float32).reshape(-1) if context_before is not None else np.zeros(0, dtype=np.float32)
        post = np.asarray(context_after, dtype=np.float32).reshape(-1) if context_after is not None else np.zeros(0, dtype=np.float32)
        combined = np.concatenate([pre, mono, post]) if (len(pre) or len(post)) else mono
        restored_full = wpe_dereverb(
            combined,
            sr=sr,
            n_fft=int(wpe_cfg.get("n_fft", 1024)),
            hop=int(wpe_cfg.get("hop", 256)),
            delay=int(wpe_cfg.get("delay", 3)),
            taps=int(wpe_cfg.get("taps", 12)),
            iterations=int(wpe_cfg.get("iterations", 3)),
            wet_freq_hz=wpe_cfg.get("wet_freq_hz"),
            wet_mix=wpe_cfg.get("wet_mix"),
        )
        mono = restored_full[len(pre) : len(pre) + n_orig]

    # 2. Automatic room-resonance detection
    notch = cfg.get("auto_room_notch") or {}
    detected_hz: float | None = None
    if notch.get("enabled", False):
        if room_hz_override is not None:
            detected_hz = float(room_hz_override)
        else:
            detected_hz = detect_room_resonance_hz(
                mono,
                sr=sr,
                search_min_hz=float(notch.get("search_min_hz", 240.0)),
                search_max_hz=float(notch.get("search_max_hz", 480.0)),
                default_hz=float(notch.get("default_hz", 420.0)),
            )

    # 3. Pre-level to consistent nominal RMS before dynamics/gate/EQ
    rms_val = float(np.sqrt(np.mean(mono.astype(np.float64) ** 2) + 1e-12))
    pre_rms_db = float(cfg.get("pre_level_rms_dbfs", -21.0))
    if rms_val > 1e-6:
        cur_db = 20.0 * float(np.log10(rms_val))
        mono = mono * (10.0 ** ((pre_rms_db - cur_db) / 20.0))

    # 4. Run FFmpeg shaping chain with exact latency compensation
    chain, lat_48k = build_voice_af(cfg, room_hz=detected_hz)
    lat = round(lat_48k * sr / 48000)
    pad = round(0.15 * sr)
    padded_stereo = np.repeat(np.pad(mono, (pad, pad + lat))[:, None], 2, axis=1)
    shaped = _pcm_ffmpeg(["-ar", str(sr), "-ac", "2", "-f", "f32le", "-i", "pipe:0", "-af", chain], padded_stereo, sr=sr)
    start = pad + lat
    clean = shaped[start : start + n_orig].copy()
    if len(clean) < n_orig:
        clean = np.pad(clean, ((0, n_orig - len(clean)), (0, 0)))

    # 5. Soft edge fade + loudness normalization
    fade_s = float(cfg.get("edge_fade_s", 0.012))
    n_fade = min(round(fade_s * sr), n_orig // 4)
    if n_fade > 1:
        ramp = (np.sin(np.linspace(0.0, np.pi / 2.0, n_fade)) ** 2).astype(np.float32)
        clean[:n_fade] *= ramp[:, None]
        clean[-n_fade:] *= ramp[::-1, None]

    target_lufs = cfg.get("target_lufs")
    measured_lufs = None
    if target_lufs is not None and float(np.max(np.abs(clean))) > 1e-5:
        measured_lufs = _measure_lufs(clean, sr=sr)
        if measured_lufs > -60.0:
            gain_db = float(target_lufs) - measured_lufs
            # Cap gain to avoid blowing up near-silence clips
            gain_db = max(-24.0, min(24.0, gain_db))
            clean *= 10.0 ** (gain_db / 20.0)
            measured_lufs = float(target_lufs)

    meta = {
        "preset": cfg["name"],
        "wpe_enabled": bool(wpe_cfg.get("enabled", False)),
        "detected_room_hz": detected_hz,
        "ffmpeg_af": chain,
        "latency_compensated_samples": lat,
        "samples": n_orig,
        "sample_rate": sr,
        "target_lufs": measured_lufs,
    }
    return clean.astype(np.float32), meta


def process_voice_file(
    in_path: Path,
    out_path: Path,
    *,
    preset: str = "luna_builtin_dereverb",
    sr: int = 48000,
    room_hz_override: float | None = None,
    extra_dirs: tuple[Path | str, ...] = (),
) -> dict[str, Any]:
    """Read any audio/video file, apply a voice FX preset, and write 24-bit stereo WAV."""
    np = _require_numpy()
    raw = _pcm_ffmpeg(["-i", str(in_path), "-vn"], sr=sr)
    clean, meta = process_voice_array(
        raw,
        preset=preset,
        sr=sr,
        room_hz_override=room_hz_override,
        extra_dirs=extra_dirs,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sp.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
         "-ar", str(sr), "-ac", "2", "-f", "f32le", "-i", "pipe:0",
         "-c:a", "pcm_s24le", str(out_path)],
        input=np.asarray(clean, dtype="<f4").tobytes(),
        check=True,
    )
    meta["input"] = str(in_path)
    meta["output"] = str(out_path)
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect and apply Creator Studio voice FX presets.")
    ap.add_argument("input", nargs="?", type=Path, help="Input audio/video file")
    ap.add_argument("output", nargs="?", type=Path, help="Output 24-bit 48 kHz WAV file")
    ap.add_argument("--preset", default="luna_builtin_dereverb", help="Voice FX preset name")
    ap.add_argument("--list", action="store_true", help="List available voice FX presets")
    ap.add_argument("--show", default="", help="Show full JSON definition for a voice FX preset")
    ap.add_argument("--room-hz", type=float, default=None, help="Override auto-detected room resonance Hz")
    args = ap.parse_args(argv)

    if args.list:
        for item in list_voice_fx():
            rec = ", ".join(item.get("recommended_for", []))
            wpe_flag = "WPE" if (item.get("wpe") or {}).get("enabled") else "Light"
            print(f"- {item['name']:24s} | [{wpe_flag:5s}] {item.get('title', '')}  [{rec}]")
        return 0
    if args.show:
        print(json.dumps(load_voice_fx(args.show), ensure_ascii=False, indent=2))
        return 0
    if args.input and args.output:
        meta = process_voice_file(args.input, args.output, preset=args.preset, room_hz_override=args.room_hz)
        print(json.dumps(meta, ensure_ascii=False, indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
