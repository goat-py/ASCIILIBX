"""Image / GIF / APNG -> ASCII asset converter.

Pillow is imported lazily, so ``import asciilibx`` works without it; only calling
:func:`generate` needs it (``pip install asciilibx[generator]``).

Pipeline per pixel
------------------
1. RGBA is read; ``alpha < 128`` is background -> a space, no colour.
2. Luminance ``L = 0.2126 R + 0.7152 G + 0.0722 B``. The coefficients are applied
   directly to the sRGB byte values (no gamma linearisation): after the image is
   scaled down to character cells the difference is not visible, and it is what
   most converters do.
3. Character: ``charset[int(L / 255 * (len(charset) - 1))]`` (dark -> light).
4. Colour: the pixel RGB is quantised to the xterm-256 palette by
   :func:`rgb_to_xterm256` (16 system colours are never produced; the 6x6x6 cube
   and the 24-step grey ramp are used).
5. Whitespace characters are never wrapped in ANSI codes.
6. In ``8bit`` mode every line ends with ``ESC[0m``.
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .format import Asset, Frame, Limits, save_asset, visible_width
from .terminal import RESET

__all__ = [
    "DEFAULT_CHARSET",
    "rgb_to_xterm256",
    "luminance",
    "generate",
    "generate_to_file",
]

DEFAULT_CHARSET = " .:-=+*#%@"
_MIN_FRAME_MS = 20  # GIF delays below this are clamped (browsers do similar)

_CUBE_LEVELS = (0, 95, 135, 175, 215, 255)

ProgressArg = Union[bool, Callable[[int, int], None]]


# --------------------------------------------------------------------------
# colour maths
# --------------------------------------------------------------------------


def _cube_index(v: int) -> int:
    """Nearest index (0-5) on the xterm colour-cube axis [0,95,135,175,215,255]."""
    if v < 48:
        return 0
    if v < 115:
        return 1
    return (v - 35) // 40


def rgb_to_xterm256(r: int, g: int, b: int) -> int:
    """Map an RGB colour to the nearest xterm-256 palette index in 16..255.

    Candidates are the 6x6x6 colour cube (16..231) and the 24-step grey ramp
    (232..255, levels 8, 18, ... 238); the one with the smaller squared RGB
    distance wins. The 16 system colours are skipped because terminals let users
    redefine them, which would make output unpredictable.
    """
    r = max(0, min(255, int(r)))
    g = max(0, min(255, int(g)))
    b = max(0, min(255, int(b)))

    ri, gi, bi = _cube_index(r), _cube_index(g), _cube_index(b)
    cr, cg, cb = _CUBE_LEVELS[ri], _CUBE_LEVELS[gi], _CUBE_LEVELS[bi]
    cube_dist = (r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2

    avg = (r + g + b) // 3
    gi_ = max(0, min(23, (avg - 8 + 5) // 10))  # nearest of 8 + 10*i
    gv = 8 + 10 * gi_
    gray_dist = (r - gv) ** 2 + (g - gv) ** 2 + (b - gv) ** 2

    if gray_dist < cube_dist:
        return 232 + gi_
    return 16 + 36 * ri + 6 * gi + bi


_cached_xterm = lru_cache(maxsize=1 << 16)(rgb_to_xterm256)


def luminance(r: float, g: float, b: float) -> float:
    """Rec.709 luminance of an RGB triple, 0..255."""
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _require_pillow() -> Any:
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise ImportError(
            "Pillow is required to generate assets: pip install 'asciilibx[generator]'"
        ) from exc
    return Image


def _check_charset(charset: str) -> None:
    if not charset:
        raise ValueError("charset must not be empty")
    for ch in charset:
        if ch == " ":
            continue
        if not ch.isprintable() or visible_width(ch) != 1:
            raise ValueError(f"charset characters must be printable and one column wide: {ch!r}")


class _Progress:
    """Tiny progress bar on stderr (never stdout). Silent when stderr is not a TTY."""

    def __init__(self, total: int, enabled: bool) -> None:
        self.total = total
        try:
            tty = sys.stderr.isatty()
        except (AttributeError, ValueError):
            tty = False
        self.enabled = enabled and tty and total > 1

    def update(self, done: int) -> None:
        if not self.enabled:
            return
        bar_w = 30
        filled = bar_w * done // self.total
        sys.stderr.write(
            f"\r[{'#' * filled}{'.' * (bar_w - filled)}] {done}/{self.total} frames"
        )
        if done >= self.total:
            sys.stderr.write("\n")
        sys.stderr.flush()


def _resample() -> Any:
    Image = _require_pillow()
    return getattr(getattr(Image, "Resampling", Image), "LANCZOS")


def _target_height(src_w: int, src_h: int, width: int, cell_aspect: float) -> int:
    return max(1, int(round(src_h * width / src_w * cell_aspect)))


def _floyd_steinberg(lum: List[float], w: int, h: int, levels: int) -> List[int]:
    """Dither luminance to *levels* steps; returns a charset index per pixel.

    Uses nearest-level rounding (the diffusion needs a quantiser whose
    representative values match its thresholds), unlike the plain truncating
    lookup used when dithering is off.
    """
    top = levels - 1
    if top <= 0:
        return [0] * (w * h)
    buf = list(lum)
    out = [0] * (w * h)
    step = 255.0 / top
    for y in range(h):
        row = y * w
        for x in range(w):
            i = row + x
            old = min(255.0, max(0.0, buf[i]))
            idx = int(old / step + 0.5)
            out[i] = idx
            err = old - idx * step
            if x + 1 < w:
                buf[i + 1] += err * 7 / 16
            if y + 1 < h:
                nxt = i + w
                if x > 0:
                    buf[nxt - 1] += err * 3 / 16
                buf[nxt] += err * 5 / 16
                if x + 1 < w:
                    buf[nxt + 1] += err * 1 / 16
    return out


def _render_frame(
    rgba: Any, charset: str, color_mode: str, dither: bool
) -> List[str]:
    w, h = rgba.size
    data = rgba.tobytes()
    top = len(charset) - 1
    use_color = color_mode == "8bit"

    # Exact integer luminance (weights x 10000): float rounding would turn pure
    # white into 254.99999... and push it one charset step too dark.
    lum10k = [0] * (w * h)
    for p in range(w * h):
        o = p * 4
        lum10k[p] = 2126 * data[o] + 7152 * data[o + 1] + 722 * data[o + 2]
    if dither:
        idxs = _floyd_steinberg([v / 10000 for v in lum10k], w, h, len(charset))
    else:
        idxs = [v * top // 2_550_000 for v in lum10k]  # == int(L / 255 * top)

    lines: List[str] = []
    for y in range(h):
        parts: List[str] = []
        current = -1
        for x in range(w):
            p = y * w + x
            o = p * 4
            if data[o + 3] < 128:  # transparent -> background
                parts.append(" ")
                continue
            ch = charset[max(0, min(top, idxs[p]))]
            if ch.isspace():
                parts.append(ch)
                continue
            if use_color:
                col = _cached_xterm(data[o], data[o + 1], data[o + 2])
                if col != current:
                    parts.append(f"\x1b[38;5;{col}m")
                    current = col
            parts.append(ch)
        if use_color:
            parts.append(RESET)
        lines.append("".join(parts))
    return lines


def _iter_source_frames(img: Any) -> Tuple[List[Any], List[Optional[int]]]:
    """Yield full-canvas RGBA frames and their durations in ms.

    Pillow's GIF/APNG/WebP plugins already apply each frame's disposal method and
    blend mode when seeking, so every frame handed back is the composited canvas
    (no leftover pixels from previous frames, per-frame transparency preserved).
    Caveat: for a GIF whose first frame declares no transparency, "restore to
    background" uses the file's background colour (as the GIF spec says) rather
    than transparent, which is what browsers do.
    """
    from PIL import ImageSequence

    frames, durations = [], []
    for frame in ImageSequence.Iterator(img):
        durations.append(frame.info.get("duration"))
        frames.append(frame.convert("RGBA"))
    return frames, durations


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------


def generate(
    src: Any,
    *,
    width: int = 80,
    fps: float = 12,
    charset: str = DEFAULT_CHARSET,
    color_mode: str = "8bit",
    dither: bool = False,
    cell_aspect: float = 0.5,
    progress: ProgressArg = False,
    max_frames: int = Limits().max_frames,
) -> Asset:
    """Convert an image file (PNG/JPG/GIF/APNG/...) into an :class:`Asset`.

    *src* may be a path, a binary file object or a ``PIL.Image.Image``.
    ``cell_aspect`` is the width/height ratio of a character cell (~0.5: cells are
    twice as tall as wide), used to avoid vertically stretched output.
    ``progress=True`` draws a bar on stderr; a callable receives ``(done, total)``.
    """
    Image = _require_pillow()
    if color_mode not in ("none", "8bit"):
        raise ValueError("color_mode must be 'none' or '8bit'")
    if not 1 <= width <= Limits().max_width:
        raise ValueError(f"width must be in [1, {Limits().max_width}]")
    if not fps > 0:
        raise ValueError("fps must be positive")
    if not cell_aspect > 0:
        raise ValueError("cell_aspect must be positive")
    _check_charset(charset)

    opened = None  # only images *we* opened from a path are closed; callers keep theirs
    try:
        if isinstance(src, Image.Image):
            img = src
        elif isinstance(src, (str, os.PathLike)):
            opened = img = Image.open(os.fspath(src))
        else:
            img = Image.open(src)
        n_frames = getattr(img, "n_frames", 1)
        if n_frames > max_frames:
            raise ValueError(f"image has {n_frames} frames, limit is {max_frames}")
        frames_rgba, durations = _iter_source_frames(img)
    finally:
        if opened is not None:
            opened.close()

    animated = len(frames_rgba) > 1
    if not animated:
        from PIL import ImageOps

        try:
            frames_rgba = [ImageOps.exif_transpose(frames_rgba[0]).convert("RGBA")]
        except Exception:  # noqa: BLE001 - EXIF is best-effort
            pass

    src_w, src_h = frames_rgba[0].size
    if src_w < 1 or src_h < 1:
        raise ValueError("image has no pixels")
    height = _target_height(src_w, src_h, width, cell_aspect)
    resample = _resample()

    total = len(frames_rgba)
    bar = _Progress(total, progress is True)
    base_ms = 1000.0 / fps
    frames: List[Frame] = []
    for i, rgba in enumerate(frames_rgba, start=1):
        small = rgba.resize((width, height), resample)
        lines = _render_frame(small, charset, color_mode, dither)
        delay = 1.0
        if animated:
            ms = durations[i - 1]
            ms = _MIN_FRAME_MS if ms is None else max(_MIN_FRAME_MS, int(ms))
            delay = min(Limits().max_delay, round(ms / base_ms, 3))
        frames.append(Frame(lines=lines, delay=delay))
        bar.update(i)
        if callable(progress):
            progress(i, total)

    return Asset(fps=fps, width=width, color_mode=color_mode, frames=frames)


def generate_to_file(
    src: Any, dst: Union[str, "os.PathLike[str]"], *, compress: Optional[bool] = None, **kw: Any
) -> Dict[str, int]:
    """Generate and save an asset; returns ``{"frames", "bytes", "width", "height"}``."""
    asset = generate(src, **kw)
    size = save_asset(asset, dst, compress=compress)
    return {
        "frames": len(asset.frames),
        "bytes": size,
        "width": asset.width,
        "height": asset.height,
    }

