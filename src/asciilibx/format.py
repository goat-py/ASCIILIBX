"""Asset format (``.ascii``): model, validation, sanitising, reading and writing.

An asset is versioned JSON::

    {"version": 1, "fps": 12, "width": 80, "color_mode": "8bit",
     "frames": [{"delay": 1, "lines": ["...SGR-coloured text...", "..."]}]}

Security model: an asset is *data*, never instructions for the terminal. The
validator allows exactly one kind of escape sequence, SGR (``ESC [ <digits;> m``),
and rejects every other control character, including cursor movement, screen
clear, OSC, ``\\r``, ``\\b``, BEL and C1 controls. Invisible Unicode format
characters (e.g. bidi overrides) are rejected too.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
import unicodedata
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

__all__ = [
    "SUPPORTED_VERSION",
    "COLOR_MODES",
    "Limits",
    "Frame",
    "Asset",
    "AssetError",
    "SGR_RE",
    "strip_sgr",
    "visible_width",
    "validate_asset",
    "validate_data",
    "load_asset",
    "parse_asset",
    "save_asset",
    "asset_to_dict",
]

SUPPORTED_VERSION = 1
COLOR_MODES = ("none", "8bit")

PathLike = Union[str, "os.PathLike[str]"]

#: The only escape sequence an asset may contain: SGR with numeric params.
SGR_RE = re.compile(r"\x1b\[([0-9;]*)m")

_MAX_ERRORS = 50
_GZIP_MAGIC = b"\x1f\x8b"


@dataclass(frozen=True)
class Limits:
    """Resource caps that protect against hostile or accidental huge assets."""

    max_bytes: int = 20 * 1024 * 1024  # file size, and decompressed size for gzip
    max_frames: int = 2000
    max_width: int = 500
    max_height: int = 200
    max_delay: float = 100.0
    max_fps: float = 240.0


DEFAULT_LIMITS = Limits()


@dataclass(frozen=True)
class Frame:
    lines: List[str]
    delay: float = 1.0


@dataclass(frozen=True)
class Asset:
    fps: float
    width: int
    color_mode: str
    frames: List[Frame] = field(default_factory=list)
    version: int = SUPPORTED_VERSION

    @property
    def height(self) -> int:
        return len(self.frames[0].lines) if self.frames else 0


class AssetError(ValueError):
    """Raised when an asset cannot be read or fails validation."""

    def __init__(self, errors: Union[str, List[str]]):
        self.errors: List[str] = [errors] if isinstance(errors, str) else list(errors)
        super().__init__("\n".join(self.errors))


# --------------------------------------------------------------------------
# text helpers
# --------------------------------------------------------------------------


def strip_sgr(s: str) -> str:
    """Remove SGR colour sequences from *s*."""
    return SGR_RE.sub("", s)


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def visible_width(s: str) -> int:
    """Number of terminal columns *s* occupies once SGR codes are removed."""
    text = strip_sgr(s)
    if text.isascii():
        return len(text)
    return sum(_char_width(c) for c in text)


def _check_line(line: str) -> Optional[str]:
    """Return an error message for the first unsafe thing in *line*, else None."""
    for m in SGR_RE.finditer(line):
        params = m.group(1)
        if len(params) > 64:
            return "SGR sequence is too long"
        for p in params.split(";"):
            if p and int(p) > 255:
                return f"SGR parameter out of range: {p}"
    rest = strip_sgr(line)
    for ch in rest:
        o = ord(ch)
        if ch == "\x1b":
            return (
                "disallowed escape sequence (only SGR colour codes 'ESC[...m' are allowed; "
                "cursor movement, screen clear, OSC etc. are rejected)"
            )
        if o < 0x20 or o == 0x7F or 0x80 <= o <= 0x9F:
            return f"disallowed control character U+{o:04X}"
        cat = unicodedata.category(ch)
        if cat in ("Cf", "Zl", "Zp", "Cs", "Co", "Cn"):
            return f"disallowed invisible/unassigned character U+{o:04X}"
    return None


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_data(data: Any, limits: Limits = DEFAULT_LIMITS) -> List[str]:
    """Validate a parsed asset. Returns a list of messages; empty means valid."""
    errors: List[str] = []

    def err(msg: str) -> None:
        if len(errors) < _MAX_ERRORS:
            errors.append(msg)
        elif len(errors) == _MAX_ERRORS:
            errors.append("... too many errors, further messages suppressed")

    if not isinstance(data, dict):
        return ["asset must be a JSON object"]

    version = data.get("version")
    if "version" not in data:
        err("missing field 'version'")
    elif isinstance(version, bool) or not isinstance(version, int):
        err(f"'version' must be an integer, got {type(version).__name__}")
    elif version != SUPPORTED_VERSION:
        err(f"unsupported version {version} (this library reads version {SUPPORTED_VERSION})")

    fps: Any = data.get("fps")
    if "fps" not in data:
        err("missing field 'fps'")
    elif not _is_number(fps):
        err("'fps' must be a number")
    elif not 0 < fps <= limits.max_fps:
        err(f"'fps' must be in (0, {limits.max_fps:g}], got {fps}")

    width = data.get("width")
    width_ok = False
    if "width" not in data:
        err("missing field 'width'")
    elif isinstance(width, bool) or not isinstance(width, int):
        err("'width' must be an integer")
    elif not 1 <= width <= limits.max_width:
        err(f"'width' must be in [1, {limits.max_width}], got {width}")
    else:
        width_ok = True

    color_mode = data.get("color_mode")
    if "color_mode" not in data:
        err("missing field 'color_mode'")
    elif color_mode not in COLOR_MODES:
        err(f"'color_mode' must be one of {list(COLOR_MODES)}, got {color_mode!r}")

    frames = data.get("frames")
    if "frames" not in data:
        err("missing field 'frames'")
        return errors
    if not isinstance(frames, list):
        err("'frames' must be a list")
        return errors
    if not frames:
        err("'frames' must contain at least one frame")
        return errors
    if len(frames) > limits.max_frames:
        err(f"too many frames: {len(frames)} (limit {limits.max_frames})")
        return errors

    height: Optional[int] = None
    for fi, frame in enumerate(frames, start=1):
        if not isinstance(frame, dict):
            err(f"frame {fi}: must be an object")
            continue
        if "delay" in frame:
            d = frame["delay"]
            if not _is_number(d):
                err(f"frame {fi}: 'delay' must be a number")
            elif not 0 < d <= limits.max_delay:
                err(f"frame {fi}: 'delay' must be in (0, {limits.max_delay:g}], got {d}")
        lines = frame.get("lines")
        if not isinstance(lines, list):
            err(f"frame {fi}: 'lines' must be a list")
            continue
        if not lines:
            err(f"frame {fi}: 'lines' must not be empty")
            continue
        if len(lines) > limits.max_height:
            err(f"frame {fi}: too many lines: {len(lines)} (limit {limits.max_height})")
            continue
        if height is None:
            height = len(lines)
        elif len(lines) != height:
            err(f"frame {fi}: has {len(lines)} lines, expected {height} (same as frame 1)")
        for li, line in enumerate(lines, start=1):
            if not isinstance(line, str):
                err(f"frame {fi}, line {li}: must be a string")
                continue
            problem = _check_line(line)
            if problem:
                err(f"frame {fi}, line {li}: {problem}")
                continue
            if color_mode == "none" and SGR_RE.search(line):
                err(f"frame {fi}, line {li}: colour codes present but color_mode is 'none'")
            if width_ok:
                w = visible_width(line)
                if w != width:
                    err(f"frame {fi}, line {li}: visible width {w} != declared width {width}")
    return errors


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------


def _read_limited(path: PathLike, limits: Limits) -> bytes:
    try:
        size = os.path.getsize(path)
        if size > limits.max_bytes:
            raise AssetError(f"file is too large: {size} bytes (limit {limits.max_bytes})")
        with open(path, "rb") as fh:
            raw = fh.read(limits.max_bytes + 1)
    except OSError as exc:
        raise AssetError(f"cannot read {os.fspath(path)!r}: {exc.strerror or exc}") from exc
    if len(raw) > limits.max_bytes:
        raise AssetError(f"file is too large (limit {limits.max_bytes} bytes)")
    return raw


def _gunzip_limited(raw: bytes, limit: int) -> bytes:
    # wbits=31 -> gzip container; max_length guards against decompression bombs.
    d = zlib.decompressobj(31)
    try:
        out = d.decompress(raw, limit + 1)
    except zlib.error as exc:
        raise AssetError(f"corrupt gzip data: {exc}") from exc
    if len(out) > limit or d.unconsumed_tail:
        raise AssetError(f"decompressed asset exceeds limit of {limit} bytes")
    return out


_LITERAL_ESC_RE = re.compile(r"(?:\\x1[bB]|\\033|\\e|\\u001[bB])\[")


def _frames_from_text(text: str) -> Dict[str, Any]:
    """Lenient import of plain ANSI text: frames are separated by form feeds."""
    text = _LITERAL_ESC_RE.sub("\x1b[", text).replace("\r\n", "\n")
    chunks = [c for c in text.split("\f") if c.strip("\n") != ""]
    return _data_from_frame_lines([c.strip("\n").split("\n") for c in chunks])


def _data_from_frame_lines(frames: List[List[str]]) -> Dict[str, Any]:
    width = max((visible_width(ln) for f in frames for ln in f), default=1) or 1
    height = max((len(f) for f in frames), default=1)
    out_frames = []
    for f in frames:
        padded = [ln + " " * (width - visible_width(ln)) for ln in f]
        padded += [" " * width] * (height - len(padded))
        out_frames.append({"lines": padded})
    colored = any(SGR_RE.search(ln) for f in out_frames for ln in f["lines"])
    return {
        "version": SUPPORTED_VERSION,
        "fps": 12,
        "width": width,
        "color_mode": "8bit" if colored else "none",
        "frames": out_frames,
    }


def _normalise_foreign(obj: Any) -> Any:
    """Accept a bare JSON list of frames (strings with newlines, or lists of lines)."""
    if not isinstance(obj, list):
        return obj
    frames: List[List[str]] = []
    for item in obj:
        if isinstance(item, str):
            frames.append(_LITERAL_ESC_RE.sub("\x1b[", item).split("\n"))
        elif isinstance(item, list) and all(isinstance(x, str) for x in item):
            frames.append([_LITERAL_ESC_RE.sub("\x1b[", x) for x in item])
        else:
            return obj  # let the validator report it
    return _data_from_frame_lines(frames) if frames else obj


def parse_asset(raw: bytes, limits: Limits = DEFAULT_LIMITS, *, lenient: bool = True) -> Asset:
    """Turn raw bytes into a validated :class:`Asset`.

    Accepted inputs: native JSON, gzip-compressed JSON (detected by magic bytes,
    not by file name), UTF-8 with BOM, and - when *lenient* - a bare JSON list of
    frames or plain ANSI text with frames separated by form feeds (``\\f``).
    Whatever the source, the result passes the same validator.
    """
    if raw[:2] == _GZIP_MAGIC:
        raw = _gunzip_limited(raw, limits.max_bytes)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AssetError(f"asset is not valid UTF-8: {exc}") from exc

    stripped = text.lstrip()
    data: Any
    if stripped[:1] in ("{", "["):
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, RecursionError) as exc:
            if isinstance(exc, json.JSONDecodeError):
                raise AssetError(
                    f"invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
                ) from exc
            raise AssetError("invalid JSON: nesting too deep") from exc
        if lenient:
            data = _normalise_foreign(data)
    elif lenient and stripped:
        data = _frames_from_text(text)
    else:
        raise AssetError("asset is empty or not JSON")

    errors = validate_data(data, limits)
    if errors:
        raise AssetError(errors)
    return _build(data)


def _build(data: Dict[str, Any]) -> Asset:
    return Asset(
        version=int(data["version"]),
        fps=float(data["fps"]),
        width=int(data["width"]),
        color_mode=str(data["color_mode"]),
        frames=[
            Frame(lines=list(f["lines"]), delay=float(f.get("delay", 1)))
            for f in data["frames"]
        ],
    )


def load_asset(path: PathLike, limits: Limits = DEFAULT_LIMITS, *, lenient: bool = True) -> Asset:
    """Read, sanitise and validate an asset file. Raises :class:`AssetError`."""
    return parse_asset(_read_limited(path, limits), limits, lenient=lenient)


def validate_asset(
    source: Union[PathLike, Dict[str, Any]],
    limits: Limits = DEFAULT_LIMITS,
    *,
    lenient: bool = True,
) -> List[str]:
    """Validate an asset (parsed dict or file path). Returns error messages; ``[]`` = valid."""
    if isinstance(source, dict):
        return validate_data(source, limits)
    try:
        load_asset(source, limits, lenient=lenient)
    except AssetError as exc:
        return exc.errors
    return []


# --------------------------------------------------------------------------
# writing
# --------------------------------------------------------------------------


def asset_to_dict(asset: Asset) -> Dict[str, Any]:
    frames = []
    for f in asset.frames:
        item: Dict[str, Any] = {}
        if f.delay != 1:
            item["delay"] = int(f.delay) if float(f.delay).is_integer() else round(f.delay, 3)
        item["lines"] = list(f.lines)
        frames.append(item)
    fps = int(asset.fps) if float(asset.fps).is_integer() else asset.fps
    return {
        "version": asset.version,
        "fps": fps,
        "width": asset.width,
        "color_mode": asset.color_mode,
        "frames": frames,
    }


def save_asset(
    asset: Asset,
    path: PathLike,
    *,
    indent: Optional[int] = None,
    compress: Optional[bool] = None,
) -> int:
    """Validate and write *asset*; returns the number of bytes written.

    ``compress=None`` gzips when the file name ends in ``.gz``.
    """
    data = asset_to_dict(asset)
    errors = validate_data(data, Limits(max_frames=10**9, max_width=10**6, max_height=10**6))
    if errors:
        raise AssetError(errors)
    payload = json.dumps(data, ensure_ascii=False, indent=indent, separators=(",", ":")
                         if indent is None else None).encode("utf-8")
    if compress is None:
        compress = os.fspath(path).lower().endswith(".gz")
    if compress:
        payload = gzip.compress(payload, compresslevel=9, mtime=0)
    with open(path, "wb") as fh:
        fh.write(payload)
    return len(payload)
