"""Background ASCII player: a decorator and a context manager.

    from asciilibx import Loader

    @Loader("spinner.ascii")
    def main(): ...

    with Loader("spinner.ascii"):
        work()

The animation runs in a daemon thread and is drawn in place with ``\\r`` and
cursor-up. By default it draws on **stderr** (like pip/tqdm), so ``prog > out.txt``
keeps stdout clean while the loader still shows; pass ``stream=sys.stdout`` to
change that. Whatever the wrapped code prints to the same terminal while the
loader is running will interleave with it - log to a file or print after it ends.

Fallbacks: if the stream is not a TTY (or ``TERM=dumb``) nothing is animated and
nothing is printed (optionally one static frame, ``static_fallback=True``);
``NO_COLOR`` or a non-TTY strips colour.
"""

from __future__ import annotations

import atexit
import functools
import inspect
import sys
import threading
import time
from types import TracebackType
from typing import IO, Any, Callable, List, Optional, Type, TypeVar, Union

from .format import Asset, PathLike, load_asset, strip_sgr
from .terminal import (
    CURSOR_HIDE,
    CURSOR_SHOW,
    RESET,
    can_animate,
    color_enabled,
    crop_line,
    cursor_up,
    enable_vt,
    terminal_size,
)

__all__ = ["Loader"]

F = TypeVar("F", bound=Callable[..., Any])


class Loader:
    """Plays an ASCII asset in the background while the wrapped code runs.

    Parameters
    ----------
    asset:
        Path to a ``.ascii`` file, or an already loaded :class:`Asset`.
    loop:
        Repeat until the wrapped code finishes (default). With ``False`` the asset
        plays once and its last frame stays until the loader stops.
    fps_override:
        Play at this frame rate instead of the asset's own.
    color_mode:
        ``"8bit"`` or ``"none"``; ``None`` follows the asset. Colour is also
        dropped automatically for non-TTY streams and when ``NO_COLOR`` is set.
    stream:
        Where to draw (default: stderr).
    static_fallback:
        When not animating (non-TTY), print the first frame once.
    """

    def __init__(
        self,
        asset: Union[Asset, PathLike],
        *,
        loop: bool = True,
        fps_override: Optional[float] = None,
        color_mode: Optional[str] = None,
        stream: Optional[IO[str]] = None,
        static_fallback: bool = False,
    ) -> None:
        if color_mode not in (None, "none", "8bit"):
            raise ValueError("color_mode must be None, 'none' or '8bit'")
        if fps_override is not None and not fps_override > 0:
            raise ValueError("fps_override must be positive")
        self.asset: Asset = asset if isinstance(asset, Asset) else load_asset(asset)
        self.loop = loop
        self.fps_override = fps_override
        self.color_mode = color_mode
        self._stream_arg = stream
        self.static_fallback = static_fallback

        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._stream: Optional[IO[str]] = None
        self._drawn_height = 0
        self._drawn_width = 0
        self._cleanup_registered = False

    # ------------------------------------------------------------------ config

    @property
    def fps(self) -> float:
        return float(self.fps_override if self.fps_override is not None else self.asset.fps)

    def _spawn(self) -> "Loader":
        """A fresh Loader with the same settings (own thread/state)."""
        return Loader(
            self.asset,
            loop=self.loop,
            fps_override=self.fps_override,
            color_mode=self.color_mode,
            stream=self._stream_arg,
            static_fallback=self.static_fallback,
        )

    # --------------------------------------------------------------- rendering

    def _prepare(self, color: bool) -> List[List[str]]:
        """Frames adapted to the current terminal: colour on/off, cropped to fit."""
        cols, rows = terminal_size()
        max_cols = max(1, cols - 1)  # never touch the last column (avoids auto-wrap)
        max_rows = max(1, rows - 1)
        frames: List[List[str]] = []
        for frame in self.asset.frames:
            lines = frame.lines[:max_rows]
            out = []
            for ln in lines:
                if not color:
                    ln = strip_sgr(ln)
                out.append(crop_line(ln, max_cols))
            frames.append(out)
        return frames

    def _write(self, text: str) -> None:
        assert self._stream is not None
        self._stream.write(text)
        self._stream.flush()

    def _draw(self, lines: List[str], color: bool) -> None:
        # Print all lines, then move the cursor back up to the first one.
        n = len(lines)
        width = max((_vis(ln) for ln in lines), default=0)
        pad_to = max(width, self._drawn_width)
        parts = []
        for ln in lines:
            fill = " " * (pad_to - _vis(ln))
            parts.append("\r" + ln + (RESET if color else "") + fill)
        text = "\n".join(parts) + "\r" + cursor_up(n - 1)
        self._write(text)
        self._drawn_height = n
        self._drawn_width = pad_to

    def _clear(self) -> None:
        n, w = self._drawn_height, self._drawn_width
        if n <= 0:
            return
        blank = "\r" + " " * w
        self._write("\n".join([blank] * n) + cursor_up(n - 1) + "\r")
        self._drawn_height = 0
        self._drawn_width = 0

    # ------------------------------------------------------------------ thread

    def _run(self, color: bool) -> None:
        try:
            frames = self._prepare(color)
            size = terminal_size()
            base = 1.0 / self.fps
            idx = 0
            deadline = time.monotonic()
            while not self._stop_event.is_set():
                cur = terminal_size()
                if cur != size:  # terminal was resized: re-fit the frames
                    size = cur
                    self._clear()
                    frames = self._prepare(color)
                self._draw(frames[idx], color)
                delay = self.asset.frames[idx].delay * base
                idx += 1
                if idx >= len(frames):
                    if not self.loop:
                        self._stop_event.wait()  # hold the last frame
                        break
                    idx = 0
                deadline += delay
                self._stop_event.wait(max(0.0, deadline - time.monotonic()))
                if deadline < time.monotonic() - 1.0:  # fell far behind (suspend): resync
                    deadline = time.monotonic()
        except Exception:  # noqa: BLE001 - a broken pipe etc. must never crash the app
            self._stop_event.set()

    # ----------------------------------------------------------------- control

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("Loader is already running")
        stream = self._stream_arg if self._stream_arg is not None else sys.stderr
        self._stream = stream
        mode = self.color_mode if self.color_mode is not None else self.asset.color_mode
        color = color_enabled(mode, stream)

        if not can_animate(stream):
            if self.static_fallback:
                first = self.asset.frames[0].lines
                if not color:
                    first = [strip_sgr(ln) for ln in first]
                stream.write("\n".join(first) + ("\n" + RESET if color else "\n"))
                stream.flush()
            return

        enable_vt()
        self._stop_event.clear()
        self._drawn_height = self._drawn_width = 0
        self._write(CURSOR_HIDE)
        atexit.register(self._restore)  # cursor comes back even on abnormal exit
        self._cleanup_registered = True
        self._thread = threading.Thread(
            target=self._run, args=(color,), name="asciilibx-loader", daemon=True
        )
        self._thread.start()

    def _restore(self) -> None:
        if self._stream is None:
            return
        try:
            self._clear()
            self._write(RESET + CURSOR_SHOW)
        except Exception:  # noqa: BLE001 - stream may already be closed
            pass

    def stop(self) -> None:
        """Stop the animation, wipe it from the screen, restore cursor and colour."""
        thread, self._thread = self._thread, None
        if thread is None:
            return
        try:
            self._stop_event.set()
            thread.join(timeout=5.0)
        finally:
            self._restore()
            if self._cleanup_registered:
                atexit.unregister(self._restore)
                self._cleanup_registered = False

    def __enter__(self) -> "Loader":
        self.start()
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> None:
        self.stop()

    def __call__(self, func: F) -> F:
        """Use as a decorator; the loader runs while *func* runs (sync or async)."""
        if inspect.iscoroutinefunction(func):

            @functools.wraps(func)
            async def awrapper(*args: Any, **kwargs: Any) -> Any:
                with self._spawn():
                    return await func(*args, **kwargs)

            return awrapper  # type: ignore[return-value]

        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with self._spawn():
                return func(*args, **kwargs)

        return wrapper  # type: ignore[return-value]


def _vis(line: str) -> int:
    from .format import visible_width

    return visible_width(line)
