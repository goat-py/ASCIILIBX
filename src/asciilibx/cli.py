"""Command line interface: ``python -m asciilibx {generate,validate,play}``.

``argv`` is parsed only inside :func:`main`; importing this module does nothing.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Optional, Sequence

from . import __version__
from .format import AssetError, load_asset, validate_asset
from .generator import DEFAULT_CHARSET, generate_to_file
from .player import Loader


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="asciilibx", description="ASCII loaders: generate, validate and play assets."
    )
    p.add_argument("--version", action="version", version=f"asciilibx {__version__}")
    sub = p.add_subparsers(dest="command", required=True, metavar="{generate,validate,play}")

    g = sub.add_parser("generate", help="convert an image/GIF/APNG into a .ascii asset")
    g.add_argument("input", help="PNG, JPG, GIF or APNG file")
    g.add_argument("-o", "--output", required=True, help="output file (a .gz suffix gzips it)")
    g.add_argument("--width", type=int, default=80, help="width in characters (default 80)")
    g.add_argument("--fps", type=float, default=12, help="asset frame rate (default 12)")
    g.add_argument("--charset", default=DEFAULT_CHARSET, help="characters, dark to light")
    g.add_argument("--color", choices=["8bit", "none"], default="8bit", help="color mode")
    g.add_argument("--dither", action="store_true", help="Floyd-Steinberg dithering")
    g.add_argument("--gzip", action="store_true", help="gzip the output")
    g.add_argument("--cell-aspect", type=float, default=0.5, help="cell width/height (0.5)")
    g.add_argument("--no-progress", action="store_true", help="hide the progress bar")

    v = sub.add_parser("validate", help="check an asset; exit code 0 = valid, 1 = invalid")
    v.add_argument("file")

    pl = sub.add_parser("play", help="play an asset (debugging)")
    pl.add_argument("file")
    pl.add_argument("--seconds", type=float, default=None, help="stop after N seconds")
    pl.add_argument("--once", action="store_true", help="play a single pass")
    pl.add_argument("--fps", type=float, default=None, help="override the frame rate")
    pl.add_argument("--color", choices=["8bit", "none"], default=None)
    return p


def _cmd_generate(a: argparse.Namespace) -> int:
    try:
        stats = generate_to_file(
            a.input,
            a.output,
            compress=True if a.gzip else None,
            width=a.width,
            fps=a.fps,
            charset=a.charset,
            color_mode=a.color,
            dither=a.dither,
            cell_aspect=a.cell_aspect,
            progress=not a.no_progress,
        )
    except ImportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, AssetError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - Pillow raises UnidentifiedImageError etc.
        print(f"error: cannot convert {a.input!r}: {exc}", file=sys.stderr)
        return 1
    print(
        f"{a.output}: {stats['frames']} frame(s), {stats['width']}x{stats['height']} chars, "
        f"{stats['bytes']:,} bytes"
    )
    return 0


def _cmd_validate(a: argparse.Namespace) -> int:
    errors = validate_asset(a.file)
    if errors:
        print(f"{a.file}: INVALID ({len(errors)} problem(s))", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    asset = load_asset(a.file)
    print(
        f"{a.file}: OK - {len(asset.frames)} frame(s), {asset.width}x{asset.height}, "
        f"{asset.fps:g} fps, color_mode={asset.color_mode}"
    )
    return 0


def _cmd_play(a: argparse.Namespace) -> int:
    try:
        loader = Loader(
            a.file, loop=not a.once, fps_override=a.fps, color_mode=a.color,
            static_fallback=True,
        )
    except AssetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    asset = loader.asset
    if a.seconds is not None:
        duration = a.seconds
    else:
        duration = sum(f.delay for f in asset.frames) / loader.fps
        if not a.once:
            duration = max(duration, 5.0)
    try:
        with loader:
            time.sleep(max(0.0, duration))
    except KeyboardInterrupt:
        return 130
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        return _cmd_generate(args)
    if args.command == "validate":
        return _cmd_validate(args)
    return _cmd_play(args)
