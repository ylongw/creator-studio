"""Data-driven video look / color preset engine (presets/looks/*.json + optional .cube 3D LUTs).

Separates grading execution from creative styles so new looks can be added simply by
dropping a JSON (or YAML) preset file + optional 33^3 .cube LUT under ``presets/looks/``,
without editing engine code.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOOKS_DIR = REPO_ROOT / "presets" / "looks"
DEFAULT_LUTS_DIR = DEFAULT_LOOKS_DIR / "luts"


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
        raise ValueError(f"Unsupported preset format: {path}")
    if not isinstance(data, dict):
        raise ValueError(f"Preset must be a mapping: {path}")
    return data


def _preset_dirs(extra_dirs: tuple[Path | str, ...] = ()) -> list[Path]:
    dirs: list[Path] = []
    for d in extra_dirs:
        p = Path(d)
        if p.is_dir():
            dirs.append(p)
    if DEFAULT_LOOKS_DIR.is_dir():
        dirs.append(DEFAULT_LOOKS_DIR)
    return dirs


def list_looks(extra_dirs: tuple[Path | str, ...] = ()) -> list[dict[str, Any]]:
    """Return all available look presets (project-local extra_dirs override built-ins)."""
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
            if entry.get("lut3d"):
                lut_path = Path(entry["lut3d"])
                if not lut_path.is_absolute():
                    lut_path = (path.parent / lut_path).resolve()
                entry["_lut3d_path"] = str(lut_path)
            found[name] = entry
    return [found[k] for k in sorted(found)]


def load_look(name: str, extra_dirs: tuple[Path | str, ...] = ()) -> dict[str, Any]:
    """Load a single look preset by name (or direct file path)."""
    candidate = Path(name)
    if candidate.is_file():
        data = _load_structured(candidate)
        data.setdefault("name", candidate.stem)
        data["_path"] = str(candidate.resolve())
        if data.get("lut3d"):
            lp = Path(data["lut3d"])
            if not lp.is_absolute():
                lp = (candidate.parent / lp).resolve()
            data["_lut3d_path"] = str(lp)
        return data

    for item in list_looks(extra_dirs=extra_dirs):
        if item["name"] == name:
            return item
    available = ", ".join(item["name"] for item in list_looks(extra_dirs=extra_dirs))
    raise KeyError(f"Unknown look preset '{name}'. Available: {available or '(none)'}")


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a filesystem path for FFmpeg filter options (including Windows drive colons)."""
    posix = path.resolve().as_posix()
    return posix.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def build_wb_filter(
    measured_rgb: tuple[float, float, float],
    *,
    target_bias: tuple[float, float, float] = (8.0, 0.0, -6.0),
    warmth_keep: float = 0.20,
) -> str:
    """Compute a neutral-cream Rec.709 RGB gain filter from a sampled bright-neutral surface.

    Args:
        measured_rgb: Average (R, G, B) in 0..255 sampled from a white/gray desk or neutral card.
        target_bias: Desired warm-cream offset relative to green (default matches Sony A7C2 ivory).
        warmth_keep: Fraction of original lighting warmth to preserve (0.0 = strict neutral).
    """
    r, g, b = [max(1.0, float(v)) for v in measured_rgb]
    br, bg, bb = target_bias
    target = g + warmth_keep * (r - g - br)
    rr = (target + br) / r
    gg = (target + bg) / g
    bb_gain = (target + bb) / b
    return f"colorchannelmixer=rr={rr:.6f}:gg={gg:.6f}:bb={bb_gain:.6f}"


def build_look_vf(
    name: str,
    *,
    width: int | None = None,
    height: int | None = None,
    gamma: float | None = None,
    wb_rgb: tuple[float, float, float] | None = None,
    wb_filter: str = "",
    scale_filter: str = "lanczos",
    extra_dirs: tuple[Path | str, ...] = (),
) -> str:
    """Compile a look preset into a 10-bit/16-bit precision FFmpeg ``-vf`` filtergraph string."""
    preset = load_look(name, extra_dirs=extra_dirs)
    pipe = preset.get("pipeline", {})
    filters: list[str] = []

    bit_depth = int(pipe.get("bit_depth", 10))
    if bit_depth >= 10:
        filters.append("format=yuv420p10le")

    if width and height:
        filters.append(f"zscale=w={int(width)}:h={int(height)}:filter={scale_filter}")
        if bit_depth >= 10:
            filters.append("format=yuv420p10le")

    denoise = pipe.get("denoise")
    if denoise:
        filters.append(str(denoise))

    eff_gamma = gamma if gamma is not None else pipe.get("gamma")
    if eff_gamma is not None and abs(float(eff_gamma) - 1.0) > 1e-4:
        gval = float(eff_gamma)
        if bit_depth >= 10:
            filters.append(f"lutyuv=y='64+876*pow(clip((val-64)/876,0,1),{gval:.4f})'")
        else:
            filters.append(f"eq=gamma={1.0 / gval:.4f}")

    black_lift = pipe.get("black_lift")
    if black_lift is not None and float(black_lift) != 0.0:
        lift = float(black_lift)
        if bit_depth >= 10:
            filters.append(f"lutyuv=y='val+{lift:.3f}*clip((940-val)/876,0,1)'")
        else:
            filters.append(f"lutyuv=y='val+{lift / 4.0:.3f}*clip((235-val)/219,0,1)'")

    lut_path_str = preset.get("_lut3d_path")
    eff_wb = wb_filter or (build_wb_filter(wb_rgb) if wb_rgb is not None else "")
    needs_rgb = bool(lut_path_str or eff_wb)
    if needs_rgb:
        filters.extend([
            "zscale=matrixin=709:matrix=gbr:rangein=limited:range=full",
            "format=gbrp16le",
        ])
        if eff_wb:
            filters.append(eff_wb)
        if lut_path_str:
            lut_path = Path(lut_path_str)
            if not lut_path.is_file():
                raise FileNotFoundError(f"LUT file referenced by look '{name}' not found: {lut_path}")
            interp = str(pipe.get("lut_interp", "tetrahedral"))
            escaped = _escape_ffmpeg_filter_path(lut_path)
            filters.append(f"lut3d=file='{escaped}':interp={interp}")
        filters.extend([
            "format=gbrp16le",
            "zscale=matrixin=gbr:matrix=709:rangein=full:range=limited",
            "format=yuv420p10le" if bit_depth >= 10 else "format=yuv420p",
        ])

    cas = pipe.get("cas_strength")
    if cas is not None and float(cas) > 0.0:
        filters.append(f"cas=strength={float(cas):.3f}:planes=1")

    if bit_depth >= 10:
        dither = str(pipe.get("dither", "ordered"))
        filters.extend([
            "limiter=min=64:max=940:planes=1",
            "limiter=min=64:max=960:planes=6",
            f"zscale=dither={dither}",
            "format=yuv420p",
        ])
    else:
        filters.append("format=yuv420p")

    filters.append("setsar=1")
    return ",".join(filters)


def generate_sony_nt_lut(
    output_path: Path | None = None,
    *,
    size: int = 33,
    black_floor: float = 0.052,
    highlight_ceiling: float = 0.965,
    base_saturation: float = 0.90,
) -> Path:
    """Generate the universal Rec.709 -> Sony A7C2 NT-inspired soft neutral 3D LUT (.cube).

    Unlike project-specific LUTs, this universal edition contains zero single-hue bias so
    it can be safely applied to any subject (speakers, 3D prints, e-ink, skin tones, vlogs)
    and imported directly into FFmpeg, DaVinci Resolve, Final Cut Pro, or Jianying.
    """
    import bisect

    def _clip(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
        return lo if v < lo else (hi if v > hi else v)

    def _smoothstep(v: float) -> float:
        c = _clip(v)
        return c * c * (3.0 - 2.0 * c)

    xs = (0.0, 0.12, 0.28, 0.50, 0.68, 0.85, 1.0)
    ys = (black_floor, 0.155, 0.316, 0.528, 0.695, 0.840, highlight_ceiling)
    slopes = (0.78, 0.94, 1.00, 0.95, 0.89, 0.84, 0.78)
    axis = [i / (size - 1) for i in range(size)]

    rows: list[str] = []
    diag: list[tuple[float, float, float]] = []
    for bi, b in enumerate(axis):
        for gi, g in enumerate(axis):
            for ri, r in enumerate(axis):
                y = 0.2126 * r + 0.7152 * g + 0.0722 * b
                k = bisect.bisect_left(xs, y) - 1
                if k < 0:
                    k = 0
                elif k > len(xs) - 2:
                    k = len(xs) - 2
                w = xs[k + 1] - xs[k]
                t = (y - xs[k]) / w
                tone = (
                    ys[k]
                    + (ys[k + 1] - ys[k]) * _smoothstep(t)
                    + w * t * (1.0 - t) * ((1.0 - t) * slopes[k] - t * slopes[k + 1])
                )
                sat = base_saturation - 0.08 * (1.0 - _smoothstep(y / 0.16))
                sat *= 1.0 - 0.58 * _smoothstep((y - 0.81) / 0.17)
                spread = max(r, g, b) - min(r, g, b)
                warm = _smoothstep(y / 0.26) * (1.0 - _smoothstep((spread - 0.02) / 0.22))
                ro = _clip(tone + (r - y) * sat + warm * 0.004)
                go = _clip(tone + (g - y) * sat)
                bo = _clip(tone + (b - y) * sat - warm * 0.003)
                rows.append(f"{ro:.8f} {go:.8f} {bo:.8f}\n")
                if ri == gi == bi:
                    diag.append((ro, go, bo))

    assert len(rows) == size ** 3
    for a, b_pt in zip(diag, diag[1:]):
        assert all(bv > av for av, bv in zip(a, b_pt)), "LUT neutral diagonal must remain strictly monotone"

    target = output_path or (DEFAULT_LUTS_DIR / "sony_a7c2_nt_soft.cube")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".cube.part")
    with tmp.open("w", encoding="ascii", newline="\n") as fh:
        fh.write('TITLE "Creator Studio - Sony A7C2 NT Soft Neutral (Universal Rec709)"\n')
        fh.write("# Universal Display-Referred Rec.709 RGB [0..1] 33^3 3D LUT\n")
        fh.write(f"LUT_3D_SIZE {size}\n")
        fh.write("DOMAIN_MIN 0.0 0.0 0.0\n")
        fh.write("DOMAIN_MAX 1.0 1.0 1.0\n")
        fh.writelines(rows)
    tmp.replace(target)
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect and compile Creator Studio video look presets.")
    ap.add_argument("--list", action="store_true", help="List all available video look presets")
    ap.add_argument("--show", default="", help="Show full JSON definition for a look preset")
    ap.add_argument("--build-vf", default="", help="Print compiled FFmpeg -vf filtergraph for a look preset")
    ap.add_argument("--width", type=int, default=None, help="Optional target width for --build-vf")
    ap.add_argument("--height", type=int, default=None, help="Optional target height for --build-vf")
    ap.add_argument("--gamma", type=float, default=None, help="Optional per-shot gamma override")
    ap.add_argument("--regen-sony-nt-lut", action="store_true", help="Regenerate universal sony_a7c2_nt_soft.cube")
    args = ap.parse_args(argv)

    if args.regen_sony_nt_lut:
        p = generate_sony_nt_lut()
        print(f"Generated: {p}")
        return 0
    if args.list:
        for item in list_looks():
            rec = ", ".join(item.get("recommended_for", []))
            print(f"- {item['name']:20s} | {item.get('title', '')}  [{rec}]")
        return 0
    if args.show:
        print(json.dumps(load_look(args.show), ensure_ascii=False, indent=2))
        return 0
    if args.build_vf:
        print(build_look_vf(args.build_vf, width=args.width, height=args.height, gamma=args.gamma))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
