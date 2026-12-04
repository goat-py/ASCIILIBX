"""Terminal helpers: ANSI constants, TTY/colour detection, size, Windows VT, cropping.

Nothing here has side effects at import time.
"""

from __future__ import annotations

import os
import shutil
import sys
from typing import IO, Optional, Tuple

from .format import SGR_RE, _char_width, strip_sgr

__all__ = [
    "RESET",
    "CURSOR_HIDE",
    "CURSOR_SHOW",
    "cursor_up",
    "enable_vt",
    "is_tty",
    "color_enabled",
    "can_animate",
    "terminal_size",
    "downgrade_to_none",
    "crop_line",
]

ESC = "\x1b"
RESET = f"{ESC}[0m"
CURSOR_HIDE = f"{ESC}[?25l"
CURSOR_SHOW = f"{ESC}[?25h"

_vt_enabled = False


def cursor_up(n: int) -> str:
    """Escape sequence moving the cursor up *n* lines (empty for n <= 0)."""
    return f"{ESC}[{n}A" if n > 0 else ""


def enable_vt() -> None:
    """Enable ANSI/VT processing on Windows consoles. Idempotent, no-op elsewhere."""
    global _vt_enabled
    if _vt_enabled:
        return
    _vt_enabled = True
    if os.name == "nt":
        os.system("")  # documented trick: switches the console into VT mode


def is_tty(stream: Optional[IO[str]] = None) -> bool:
    """True if *stream* (default ``sys.stdout``) is an interactive terminal."""
    stream = stream if stream is not None else sys.stdout
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):  # missing method or closed file
        return False


def color_enabled(requested: str, stream: Optional[IO[str]] = None) -> bool:
    """Decide whether colour may be emitted.

    Colour needs: it was requested (``"8bit"``), the stream is a TTY, ``NO_COLOR``
    is unset/empty (https://no-color.org) and ``TERM`` is not ``dumb``.
    """
    if requested != "8bit":
        return False
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    return is_tty(stream)


def can_animate(stream: Optional[IO[str]] = None) -> bool:
    """True if in-place redraw (cursor movement) can be expected to work on *stream*."""
    return is_tty(stream) and os.environ.get("TERM") != "dumb"


def terminal_size(fallback: Tuple[int, int] = (80, 24)) -> Tuple[int, int]:
    """(columns, lines) of the terminal, using *fallback* when unknown."""
    size = shutil.get_terminal_size(fallback)
    return size.columns, size.lines


def downgrade_to_none(line: str) -> str:
    """Strip all colour from a line (for ``color_mode="none"``)."""
    return strip_sgr(line)


def crop_line(line: str, columns: int) -> str:
    """Truncate *line* to *columns* visible columns without breaking SGR sequences.

    A reset is appended when colour was in effect, so a cut line cannot bleed.
    """
    if columns <= 0:
        return ""
    out = []
    used = 0
    pos = 0
    saw_sgr = False
    n = len(line)
    while pos < n:
        m = SGR_RE.match(line, pos)
        if m:
            out.append(m.group(0))
            saw_sgr = True
            pos = m.end()
            continue
        w = _char_width(line[pos])
        if used + w > columns:
            break
        out.append(line[pos])
        used += w
        pos += 1
    if saw_sgr and (pos < n):
        out.append(RESET)
    return "".join(out)
