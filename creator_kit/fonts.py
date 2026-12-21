"""Cross-platform typography resolver.

Visual parity across platforms:
  - macOS: PingFang SC (primary CJK), Helvetica Neue (Latin eyebrow), Menlo (monospace QC)
  - Windows: Source Han Sans SC / Noto Sans SC (思源黑体, supports both static weights & NotoSansSC-VF variable font),
             Segoe UI (Latin eyebrow), Consolas (monospace QC)
"""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path
import platform

from PIL import ImageFont

WEIGHT_AXIS = {
    "ultralight": 200,
    "thin": 250,
    "light": 300,
    "regular": 400,
    "medium": 500,
    "semibold": 600,
    "bold": 700,
    "heavy": 800,
}

PINGFANG_TTC_INDEX = {
    "light": 15,
    "regular": 3,
    "medium": 7,
    "semibold": 11,
    "bold": 11,
}

HELVETICA_TTC_INDEX = {
    "light": 7,
    "regular": 0,
    "medium": 10,
    "semibold": 10,
    "bold": 1,
}


def _windows_font_dirs() -> list[Path]:
    dirs: list[Path] = []
    win_dir = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    if win_dir.is_dir():
        dirs.append(win_dir)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        user_fonts = Path(local_app) / "Microsoft" / "Windows" / "Fonts"
        if user_fonts.is_dir():
            dirs.append(user_fonts)
    return dirs


def _search_dirs(extra_dirs: tuple[Path, ...] = ()) -> list[Path]:
    dirs = [Path(d) for d in extra_dirs if Path(d).is_dir()]
    env_dir = os.environ.get("CREATOR_FONTS_DIR")
    if env_dir and Path(env_dir).is_dir():
        dirs.insert(0, Path(env_dir))
    sys_name = platform.system()
    if sys_name == "Windows":
        dirs.extend(_windows_font_dirs())
    elif sys_name == "Darwin":
        for d in (
            Path.home() / "Library/Fonts",
            Path("/Library/Fonts"),
            Path("/System/Library/Fonts"),
        ):
            if d.is_dir():
                dirs.append(d)
    else:
        for d in (
            Path.home() / ".local/share/fonts",
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
        ):
            if d.is_dir():
                dirs.append(d)
    return dirs


def _find_pingfang_macos() -> Path | None:
    assets_v2 = Path("/System/Library/AssetsV2")
    if assets_v2.is_dir():
        for p in assets_v2.glob("com_apple_MobileAsset_Font*/**/PingFang.ttc"):
            if p.is_file():
                return p
    for fallback in (
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/Supplemental/PingFang.ttc"),
    ):
        if fallback.is_file():
            return fallback
    return None


def _find_first_file(names: tuple[str, ...], dirs: list[Path]) -> Path | None:
    lower_set = {n.lower(): i for i, n in enumerate(names)}
    best: tuple[int, Path] | None = None
    for d in dirs:
        try:
            for item in d.iterdir():
                if not item.is_file():
                    continue
                rank = lower_set.get(item.name.lower())
                if rank is not None and (best is None or rank < best[0]):
                    best = (rank, item)
                    if rank == 0:
                        return item
        except OSError:
            continue
    return best[1] if best else None


def _load_ttf(path: Path, px: int, *, index: int = 0, weight_val: int | None = None) -> ImageFont.FreeTypeFont:
    fnt = ImageFont.truetype(str(path), px, index=index)
    if weight_val is not None:
        try:
            axes = fnt.get_variation_axes()
            if axes:
                # Set wght axis when loading variable fonts (e.g. NotoSansSC-VF.ttf)
                vals = []
                for ax in axes:
                    tag = ax.get("name", b"")
                    if isinstance(tag, bytes):
                        tag = tag.decode("ascii", errors="ignore")
                    if tag.lower() in ("weight", "wght"):
                        lo = ax.get("minimum", 100)
                        hi = ax.get("maximum", 900)
                        vals.append(max(lo, min(hi, weight_val)))
                    else:
                        vals.append(ax.get("default", 0))
                fnt.set_variation_by_axes(vals)
        except Exception:
            pass
    return fnt


@lru_cache(maxsize=256)
def load_sans_font(
    size: float,
    weight: str = "semibold",
    *,
    override_path: str = "",
    extra_dirs: tuple[str, ...] = (),
) -> ImageFont.FreeTypeFont:
    """Load primary Chinese sans-serif font (macOS: PingFang SC, Windows: Source Han Sans / Noto Sans SC)."""
    px = max(12, int(round(size)))
    wkey = weight.lower().strip()
    wval = WEIGHT_AXIS.get(wkey, 500)
    dirs = _search_dirs(tuple(Path(d) for d in extra_dirs))

    explicit = override_path or os.environ.get("CREATOR_FONT_SANS", "")
    if explicit and Path(explicit).is_file():
        return _load_ttf(Path(explicit), px, weight_val=wval)

    sys_name = platform.system()
    if sys_name == "Darwin":
        pf = _find_pingfang_macos()
        if pf:
            idx = PINGFANG_TTC_INDEX.get(wkey, 7)
            try:
                return _load_ttf(pf, px, index=idx)
            except Exception:
                return _load_ttf(pf, px, index=0)

    # Windows / Linux: prefer Source Han Sans SC / Noto Sans SC (思源黑体)
    weight_static_map: dict[str, tuple[str, ...]] = {
        "light": (
            "SourceHanSansSC-Light.otf", "SourceHanSansSC-Light.ttf",
            "SourceHanSansCN-Light.otf", "NotoSansSC-Light.otf", "NotoSansSC-Light.ttf",
            "NotoSansCJKsc-Light.otf",
        ),
        "regular": (
            "SourceHanSansSC-Regular.otf", "SourceHanSansSC-Regular.ttf",
            "SourceHanSansCN-Regular.otf", "NotoSansSC-Regular.otf", "NotoSansSC-Regular.ttf",
            "NotoSansCJKsc-Regular.otf",
        ),
        "medium": (
            "SourceHanSansSC-Medium.otf", "SourceHanSansSC-Medium.ttf",
            "SourceHanSansCN-Medium.otf", "NotoSansSC-Medium.otf", "NotoSansSC-Medium.ttf",
            "NotoSansCJKsc-Medium.otf",
        ),
        "semibold": (
            "SourceHanSansSC-Bold.otf", "SourceHanSansCN-Bold.otf",
            "SourceHanSansSC-Medium.otf", "NotoSansSC-SemiBold.ttf", "NotoSansSC-Bold.otf",
            "NotoSansCJKsc-Bold.otf",
        ),
        "bold": (
            "SourceHanSansSC-Bold.otf", "SourceHanSansSC-Bold.ttf",
            "SourceHanSansCN-Bold.otf", "NotoSansSC-Bold.otf", "NotoSansSC-Bold.ttf",
            "NotoSansCJKsc-Bold.otf",
        ),
    }

    # 1. Static Source Han Sans / Noto Sans SC files
    static_match = _find_first_file(weight_static_map.get(wkey, weight_static_map["medium"]), dirs)
    if static_match:
        return _load_ttf(static_match, px)

    # 2. Variable Font NotoSansSC-VF.ttf (supports continuous 100..900 weight!)
    vf_match = _find_first_file(("NotoSansSC-VF.ttf", "SourceHanSansSC-VF.ttf", "NotoSansCJKsc-VF.ttf"), dirs)
    if vf_match:
        return _load_ttf(vf_match, px, weight_val=wval)

    # 3. Fallback: Microsoft YaHei on Windows, or generic sans
    msyh = ("msyhbd.ttc", "msyh.ttc") if wkey in ("semibold", "bold", "heavy") else ("msyhl.ttc", "msyh.ttc") if wkey == "light" else ("msyh.ttc",)
    fb = _find_first_file(msyh + ("DejaVuSans.ttf",), dirs)
    if fb:
        return _load_ttf(fb, px)
    return ImageFont.load_default()


@lru_cache(maxsize=128)
def load_latin_font(
    size: float,
    weight: str = "medium",
    *,
    override_path: str = "",
    extra_dirs: tuple[str, ...] = (),
) -> ImageFont.FreeTypeFont:
    """Load clean Latin sans font (macOS: Helvetica Neue, Windows: Segoe UI)."""
    px = max(10, int(round(size)))
    wkey = weight.lower().strip()
    dirs = _search_dirs(tuple(Path(d) for d in extra_dirs))

    explicit = override_path or os.environ.get("CREATOR_FONT_LATIN", "")
    if explicit and Path(explicit).is_file():
        return _load_ttf(Path(explicit), px, weight_val=WEIGHT_AXIS.get(wkey, 500))

    if platform.system() == "Darwin":
        hn = Path("/System/Library/Fonts/HelveticaNeue.ttc")
        if hn.is_file():
            idx = HELVETICA_TTC_INDEX.get(wkey, 10)
            try:
                return _load_ttf(hn, px, index=idx)
            except Exception:
                return _load_ttf(hn, px, index=0)

    win_map = {
        "light": ("segoeuil.ttf", "segoeui.ttf"),
        "regular": ("segoeui.ttf",),
        "medium": ("seguisb.ttf", "segoeui.ttf"),
        "semibold": ("seguisb.ttf", "segoeuib.ttf", "segoeui.ttf"),
        "bold": ("segoeuib.ttf", "segoeui.ttf"),
    }
    match = _find_first_file(win_map.get(wkey, ("segoeui.ttf",)), dirs)
    if match:
        return _load_ttf(match, px)
    return load_sans_font(size, weight, extra_dirs=extra_dirs)


@lru_cache(maxsize=64)
def load_mono_font(
    size: float,
    *,
    override_path: str = "",
    extra_dirs: tuple[str, ...] = (),
) -> ImageFont.FreeTypeFont:
    """Load monospace font for QC contact sheets (macOS: Menlo, Windows: Consolas)."""
    px = max(10, int(round(size)))
    dirs = _search_dirs(tuple(Path(d) for d in extra_dirs))

    explicit = override_path or os.environ.get("CREATOR_FONT_MONO", "")
    if explicit and Path(explicit).is_file():
        return _load_ttf(Path(explicit), px)

    if platform.system() == "Darwin":
        menlo = Path("/System/Library/Fonts/Menlo.ttc")
        if menlo.is_file():
            return _load_ttf(menlo, px, index=0)

    match = _find_first_file(("consolab.ttf", "consola.ttf", "JetBrainsMono-Regular.ttf", "DejaVuSansMono.ttf"), dirs)
    if match:
        return _load_ttf(match, px)
    return ImageFont.load_default()
