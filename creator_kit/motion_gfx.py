"""Cross-platform minimalist Apple-inspired typography, subtitles, chapter headers & callout graphics."""
from __future__ import annotations

from fractions import Fraction
import math
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .fonts import load_latin_font, load_sans_font


def clamp01(x: float) -> float:
    return 0.0 if x <= 0.0 else (1.0 if x >= 1.0 else x)


def ease_out_cubic(p: float) -> float:
    p = clamp01(p)
    return 1.0 - (1.0 - p) ** 3


def ease_out_back(p: float, s: float = 1.25) -> float:
    p = clamp01(p)
    t = p - 1.0
    return 1.0 + t * t * ((s + 1.0) * t + s)


def apply_alpha(img: Image.Image, mult: float) -> Image.Image:
    if mult >= 0.999:
        return img
    if mult <= 0.002:
        return Image.new("RGBA", img.size, (0, 0, 0, 0))
    out = img.copy()
    out.putalpha(out.split()[3].point(lambda v: int(v * mult)))
    return out


def draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    fnt: ImageFont.FreeTypeFont,
    fill,
    tracking: float = 0.0,
) -> float:
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=fnt, fill=fill, anchor="lt")
        x += fnt.getlength(ch) + tracking
    return x - xy[0]


def wrap_chinese(text: str, fnt: ImageFont.FreeTypeFont, max_w: float) -> list[str]:
    if "\n" in text:
        return [ln.strip() for ln in text.splitlines() if ln.strip()]
    if fnt.getlength(text) <= max_w:
        return [text]
    for sep in ("，", "：", "、", "？", "；", "——", " "):
        if sep in text:
            best = None
            best_diff = 1e9
            pos = 0
            while True:
                p = text.find(sep, pos)
                if p == -1:
                    break
                l1 = text[: p + (1 if sep in ("？", "：") else 0)].strip()
                l2 = text[p + len(sep) :].strip()
                if l1 and l2 and fnt.getlength(l1) <= max_w and fnt.getlength(l2) <= max_w:
                    diff = abs(len(l1) - len(l2))
                    if diff < best_diff:
                        best_diff = diff
                        best = (l1, l2)
                pos = p + len(sep)
            if best:
                return [best[0], best[1]]
    mid = len(text) // 2
    for delta in range(0, 8):
        for cut in (mid + delta, mid - delta):
            if 2 < cut < len(text) - 2:
                l1, l2 = text[:cut], text[cut:]
                if fnt.getlength(l1) <= max_w and fnt.getlength(l2) <= max_w:
                    return [l1, l2]
    return [text[:mid], text[mid:]]


def draw_soft_shadow_text(
    canvas: Image.Image,
    xy: tuple[float, float],
    text: str,
    fnt: ImageFont.FreeTypeFont,
    fill=(255, 255, 255, 255),
    *,
    anchor: str = "mm",
    scale: float = 1.0,
    blur_wide: float = 12.0,
    blur_tight: float = 4.0,
    shadow_alpha: int = 215,
) -> None:
    """Crisp localized soft drop shadow behind floating pure-white text (no outline, no dark box)."""
    bw = max(2, int(round(blur_wide * scale)))
    bt = max(1, int(round(blur_tight * scale)))
    bbox = ImageDraw.Draw(canvas).textbbox(xy, text, font=fnt, anchor=anchor)
    pad = bw * 2 + int(round(12 * scale))
    x0 = max(0, int(bbox[0]) - pad)
    y0 = max(0, int(bbox[1]) - pad)
    x1 = min(canvas.width, int(bbox[2]) + pad)
    y1 = min(canvas.height, int(bbox[3]) + pad)
    if x1 <= x0 or y1 <= y0:
        return
    lw, lh = x1 - x0, y1 - y0
    lx, ly = xy[0] - x0, xy[1] - y0

    sw = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    ImageDraw.Draw(sw).text(
        (lx, ly + int(round(3.5 * scale))),
        text,
        font=fnt,
        fill=(0, 0, 0, shadow_alpha),
        anchor=anchor,
    )
    sw = sw.filter(ImageFilter.GaussianBlur(bw))
    canvas.alpha_composite(sw, dest=(x0, y0))

    st = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    ImageDraw.Draw(st).text(
        (lx, ly + int(round(1.5 * scale))),
        text,
        font=fnt,
        fill=(0, 0, 0, min(238, shadow_alpha + 15)),
        anchor=anchor,
    )
    st = st.filter(ImageFilter.GaussianBlur(bt))
    canvas.alpha_composite(st, dest=(x0, y0))

    ImageDraw.Draw(canvas).text(xy, text, font=fnt, fill=fill, anchor=anchor)


def draw_shadow_bar(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    radius: int,
    fill,
    *,
    scale: float = 1.0,
) -> None:
    x0, y0, x1, y1 = box
    blur = max(4, int(round(10 * scale)))
    pad = blur * 2 + 8
    sx0, sy0 = max(0, x0 - pad), max(0, y0 - pad)
    sx1, sy1 = min(canvas.width, x1 + pad), min(canvas.height, y1 + pad)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    sh = Image.new("RGBA", (sx1 - sx0, sy1 - sy0), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        (x0 - sx0, y0 - sy0 + int(round(3 * scale)), x1 - sx0, y1 - sy0 + int(round(3 * scale))),
        radius=radius,
        fill=(0, 0, 0, 155),
    )
    sh = sh.filter(ImageFilter.GaussianBlur(blur))
    canvas.alpha_composite(sh, dest=(sx0, sy0))
    ImageDraw.Draw(canvas).rounded_rectangle(box, radius=radius, fill=fill)


def build_chapter_header(
    eyebrow: str,
    title: str,
    step: int,
    total_steps: int,
    out_path: Path,
    *,
    scale: float = 1.0,
    eyebrow_px: float = 20.0,
    chapter_px: float = 34.0,
) -> None:
    """Minimalist top-left chapter indicator with progress hairline."""
    strip_w, strip_h = int(round(610 * scale)), int(round(130 * scale))
    img = Image.new("RGBA", (strip_w, strip_h), (0, 0, 0, 0))

    x0 = int(round(48 * scale))
    y_eye = int(round(34 * scale))
    y_title = int(round(53 * scale))
    y_bar = int(round(93 * scale))

    f_eye = load_latin_font(eyebrow_px * scale, "medium")
    f_title = load_sans_font(chapter_px * scale, "semibold")

    sh_eye = Image.new("RGBA", (strip_w, strip_h), (0, 0, 0, 0))
    draw_tracked_text(
        ImageDraw.Draw(sh_eye),
        (x0, y_eye + int(round(1.5 * scale))),
        eyebrow,
        f_eye,
        (0, 0, 0, 195),
        tracking=2.5 * scale,
    )
    sh_eye = sh_eye.filter(ImageFilter.GaussianBlur(max(2, int(round(4.5 * scale)))))
    img.alpha_composite(sh_eye)
    draw_tracked_text(ImageDraw.Draw(img), (x0, y_eye), eyebrow, f_eye, (255, 255, 255, 232), tracking=2.5 * scale)

    draw_soft_shadow_text(
        img,
        (x0, y_title),
        title,
        f_title,
        (255, 255, 255, 252),
        anchor="lt",
        scale=scale,
        blur_wide=9.0,
        blur_tight=3.0,
        shadow_alpha=205,
    )

    title_w = max(int(round(105 * scale)), int(f_title.getlength(title)))
    bar_w = min(int(round(190 * scale)), max(int(round(105 * scale)), title_w))
    bar_h = max(2, int(round(2.5 * scale)))
    d = ImageDraw.Draw(img)

    sh_bar = Image.new("RGBA", (strip_w, strip_h), (0, 0, 0, 0))
    ImageDraw.Draw(sh_bar).rounded_rectangle(
        (x0, y_bar + 1, x0 + bar_w, y_bar + bar_h + 1), radius=1, fill=(0, 0, 0, 165)
    )
    sh_bar = sh_bar.filter(ImageFilter.GaussianBlur(max(2, int(round(2.5 * scale)))))
    img.alpha_composite(sh_bar)

    d.rounded_rectangle((x0, y_bar, x0 + bar_w, y_bar + bar_h), radius=1, fill=(255, 255, 255, 90))
    fill_w = max(10, round(bar_w * (step / max(1, total_steps))))
    d.rounded_rectangle((x0, y_bar, x0 + fill_w, y_bar + bar_h), radius=1, fill=(255, 255, 255, 248))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


def build_minimal_callout(
    kicker: str,
    value: str,
    out_path: Path,
    *,
    canvas_w: int = 1920,
    scale: float = 1.0,
) -> dict:
    """Floating monochrome pure-white right-aligned callout (zero dark backdrop box)."""
    f_kick = load_sans_font(38 * scale, "medium")
    f_val = load_sans_font(76 * scale, "semibold")

    pad = int(round(36 * scale))
    w_k = f_kick.getlength(kicker)
    w_v = f_val.getlength(value)
    cw = max(int(round(380 * scale)), int(math.ceil(max(w_k, w_v) + pad * 2)))
    cw = (cw + 1) // 2 * 2
    ch = int(round(196 * scale)) // 2 * 2

    img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    xr = cw - pad
    draw_soft_shadow_text(
        img, (xr, int(round(48 * scale))), kicker, f_kick, (255, 255, 255, 224),
        anchor="rm", scale=scale, blur_wide=10.0, blur_tight=3.5, shadow_alpha=215,
    )
    draw_soft_shadow_text(
        img, (xr, int(round(126 * scale))), value, f_val, (255, 255, 255, 255),
        anchor="rm", scale=scale, blur_wide=13.0, blur_tight=4.5, shadow_alpha=225,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return {
        "file": out_path.name,
        "x": canvas_w - cw - int(round(38 * scale)),
        "y": int(round(56 * scale)),
        "w": cw,
        "h": ch,
    }


def build_caption_png(
    text: str,
    out_path: Path,
    *,
    canvas_w: int = 1920,
    scale: float = 1.0,
    subtitle_px: float = 76.0,
    max_width_ratio: float = 0.80,
) -> dict:
    """Render mobile-friendly large white subtitle strip with localized soft shadow (no outline)."""
    strip_h = int(round(210 * scale))
    img = Image.new("RGBA", (canvas_w, strip_h), (0, 0, 0, 0))
    sub_px = float(subtitle_px)
    max_w = int(canvas_w * max_width_ratio)
    fnt = load_sans_font(sub_px, "semibold")
    lines = wrap_chinese(text, fnt, max_w)
    while any(fnt.getlength(ln) > max_w for ln in lines) and sub_px > 54 * scale:
        sub_px -= 1 * scale
        fnt = load_sans_font(sub_px, "semibold")
        lines = wrap_chinese(text, fnt, max_w)

    cx = canvas_w // 2
    if len(lines) == 1:
        draw_soft_shadow_text(
            img, (cx, int(round(127 * scale))), lines[0], fnt, (255, 255, 255, 254),
            anchor="mm", scale=scale, blur_wide=12.0, blur_tight=4.0, shadow_alpha=220,
        )
    else:
        draw_soft_shadow_text(
            img, (cx, int(round(77 * scale))), lines[0], fnt, (255, 255, 255, 254),
            anchor="mm", scale=scale, blur_wide=12.0, blur_tight=4.0, shadow_alpha=220,
        )
        draw_soft_shadow_text(
            img, (cx, int(round(157 * scale))), lines[1], fnt, (255, 255, 255, 254),
            anchor="mm", scale=scale, blur_wide=12.0, blur_tight=4.0, shadow_alpha=220,
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    max_line_w = max(fnt.getlength(ln) for ln in lines)
    return {
        "text": text,
        "lines": lines,
        "font_px": round(sub_px, 1),
        "max_line_w": round(max_line_w, 1),
        "width_ratio": round(max_line_w / canvas_w, 3),
    }


def encode_frames_to_qtrle(
    frame_iter,
    w: int,
    h: int,
    out_mov: Path,
    *,
    fps: Fraction = Fraction(60000, 1001),
) -> None:
    """Pipe RGBA PIL images directly to lossless alpha QuickTime RLE MOV (cross-platform)."""
    out_mov.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgba",
        "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
        "-c:v", "qtrle", "-pix_fmt", "argb",
        str(out_mov),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for frame in frame_iter:
            proc.stdin.write(frame.convert("RGBA").tobytes())
    finally:
        proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg qtrle encoding failed (exit={rc}) for {out_mov}")
