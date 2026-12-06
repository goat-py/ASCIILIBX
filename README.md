# ASCIILIBX
![demo](1204.gif)


Library of ASCII-art **loading screens** for Python entry points, with a built-in **generator** that turns
PNG / JPG / GIF / APNG into a compact, colour (8-bit) ASCII asset, and a tiny **player** that
plays it in the background while your code works.

* Player: pure standard library, no runtime dependencies, no import-time side effects.
* Generator: needs [Pillow](https://python-pillow.org) (optional extra).
* Python 3.9+, Windows cmd / Windows Terminal, zsh/bash on Linux and macOS.

## Installation

```bash
pip install asciilibx                # player + CLI (validate / play)
pip install "asciilibx[generator]"   # + Pillow, needed for generating assets
```

The import name is `asciilibx`.

## Quick start

```python
from asciilibx import Loader

with Loader("spinner.ascii"):
    connect_to_database()
```

### As a decorator

```python
from asciilibx import Loader

@Loader("spinner.ascii")          # animates until main() returns (or raises)
def main():
    load_models()
    return "ready"

if __name__ == "__main__":
    print(main())                 # the function's return value passes through
```

`functools.wraps` is applied, async functions are supported, and the terminal is restored
(cursor visible, colours reset, loader wiped) on normal return, exceptions and Ctrl+C.

## Generate an asset from an image or GIF

```bash
python -m asciilibx generate input.gif -o spinner.ascii --width 60 --fps 12
# spinner.ascii: 16 frame(s), 60x30 chars, 54,229 bytes

python -m asciilibx validate spinner.ascii      # exit code 0 = valid, 1 = invalid
python -m asciilibx play spinner.ascii          # quick look while developing
```

or from Python:

```python
from asciilibx import generate, save_asset

asset = generate("input.gif", width=60, fps=12, dither=True)
save_asset(asset, "spinner.ascii.gz")        # a .gz suffix gzips the file
```

`generate` accepts a path, an open binary file or a `PIL.Image`. A progress bar is drawn on
**stderr** (never stdout) for multi-frame input when stderr is a terminal.

How the conversion works, per pixel:

1. RGBA is read; `alpha < 128` is background (a space, no colour).
2. Luminance `L = 0.2126 R + 0.7152 G + 0.0722 B`, applied directly to the sRGB values (no gamma
   linearisation, which is not noticeable at character resolution).
3. Character = `charset[int(L / 255 * (len(charset) - 1))]`, dark to light. Default charset
   `" .:-=+*#%@"`; any length works.
4. Colour = nearest xterm-256 entry (6x6x6 cube + 24 greys, the 16 system colours are never
   used because users can redefine them), emitted as `ESC[38;5;Nm`.
5. Whitespace is never wrapped in colour codes, and a colour code is only emitted when the colour
   changes along a line. In `8bit` mode each line ends with `ESC[0m`.
6. Height is `round(src_h * width / src_w * cell_aspect)` with `cell_aspect=0.5`, compensating for
   character cells being about twice as tall as wide.

GIF/APNG: frame disposal and per-frame transparency are applied (via Pillow's compositing), so
frames don't leave ghosts behind. Frame delays come from the file, with anything below 20 ms
clamped to 20 ms, and are stored as a multiplier of `1/fps`.

Optional Floyd-Steinberg dithering (`--dither` / `dither=True`) spreads luminance error across
neighbouring cells, which helps gradients with short charsets.

## Parameters

### `Loader(asset, *, loop=True, fps_override=None, color_mode=None, stream=None, static_fallback=False)`

| Parameter | Default | Meaning |
|---|---|---|
| `asset` | required | Path to a `.ascii` file (plain or gzip) or an `Asset` object. |
| `loop` | `True` | Repeat while the wrapped code runs. `False` plays once and holds the last frame. |
| `fps_override` | `None` | Play at this frame rate instead of the asset's `fps`. |
| `color_mode` | `None` | `"8bit"` / `"none"`; `None` follows the asset. Colour is also dropped when the stream is not a TTY or `NO_COLOR` is set. |
| `stream` | `sys.stderr` | Where to draw. Use `sys.stdout` if you prefer. |
| `static_fallback` | `False` | When not animating (non-TTY), print the first frame once instead of nothing. |

### `generate(src, *, width=80, fps=12, charset=" .:-=+*#%@", color_mode="8bit", dither=False, cell_aspect=0.5, progress=False, max_frames=2000)`

| Parameter | Meaning |
|---|---|
| `width` | Output width in characters (1-500). |
| `fps` | Base frame rate stored in the asset. |
| `charset` | Characters from dark to light; each must be printable and one column wide. |
| `color_mode` | `"8bit"` or `"none"`. |
| `dither` | Floyd-Steinberg dithering of luminance. |
| `cell_aspect` | Cell width / height, used for the aspect compensation. |
| `progress` | `True` draws a bar on stderr; a callable receives `(done, total)`. |

### CLI

```
python -m asciilibx generate INPUT -o OUT [--width N] [--fps N] [--charset S]
                                   [--color {8bit,none}] [--dither] [--gzip]
                                   [--cell-aspect X] [--no-progress]
python -m asciilibx validate FILE
python -m asciilibx play FILE [--seconds N] [--once] [--fps N] [--color {8bit,none}]
```

## Asset format (`.ascii`, version 1)

```json
{
  "version": 1,
  "fps": 12,
  "width": 80,
  "color_mode": "8bit",
  "frames": [
    {"delay": 1, "lines": ["\u001b[38;5;196m@@\u001b[0m  ", "..."]}
  ]
}
```

* `delay` is optional (default 1): a multiplier on `1/fps`; integers or floats, `0 < delay <= 100`.
* Every frame has the same number of lines, and every line has exactly `width` visible columns.
* `color_mode: "none"` assets must not contain any colour codes.

Other tools' frames can be loaded too. Besides this JSON, the loader accepts gzip-compressed
files (detected by magic bytes, whatever the file name), UTF-8 with BOM, a bare JSON list of
frames (strings with `\n`, or lists of lines), and plain ANSI text with frames separated by form
feeds. Literal `\033[` / `\x1b[` / `\e[` text is converted to real colour sequences. Imported
frames are padded to equal width and go through the **same** validator as native assets.
Pass `lenient=False` to `load_asset` to accept only the native format.

## Asset security

An `.ascii` file is printed to your terminal, and terminals are programmable: escape sequences can
move the cursor, clear the screen, change the window title, and on some terminals do far worse. An
asset downloaded from somewhere should therefore be treated as untrusted input. The validator
(run on every load, and by `validate`) enforces:

* **Only SGR colour sequences** (`ESC[` digits and `;` `m`, parameters 0-255) are allowed.
  Cursor movement, screen clear, OSC (titles, hyperlinks, clipboard), DCS, bare `ESC`, C1 control
  characters (e.g. `0x9B`), `\r`, `\n`, `\b`, BEL, NUL and every other control character are
  rejected.
* Invisible/format Unicode characters (bidi overrides such as U+202E, zero-width and line
  separators) are rejected.
* Size caps against resource abuse: 20 MB file (also applied to the *decompressed* size of gzip
  files, so a gzip bomb is rejected), 2000 frames, 500 columns, 200 lines. Override with
  `asciilibx.format.Limits`.
* Errors say where: `frame 3, line 7: disallowed escape sequence ...`.

The player only ever receives validated data and emits its own control sequences (hide/show
cursor, cursor up). What this does *not* protect against: the content of the art itself (it can
still be offensive or misleading), and terminal bugs in how SGR sequences themselves are handled.

## Terminal behaviour and limitations

* **No TTY** (pipes, CI, `> file`): nothing is animated and nothing is written (or one plain frame
  with `static_fallback=True`), so logs stay clean. Because the default stream is **stderr**,
  `python app.py > out.txt` still shows the loader on your terminal.
* **`NO_COLOR`** set (non-empty), `TERM=dumb`, or `color_mode="none"`: colour is stripped;
  `TERM=dumb` additionally disables animation.
* **Things your code prints while the loader runs share the terminal** and will interleave with
  the animation. Print after the loader stops, or log to a file.
* **Narrow / short terminals:** frames are cropped (never wrapped) to fit, keeping a spare column
  and row, and re-fitted if the terminal is resized.
* **zsh / bash on Linux & macOS:** any modern terminal emulator works (xterm, GNOME Terminal,
  iTerm2, kitty, ...), including inside tmux/screen.
* **Windows:** VT processing is switched on once at start (`os.system("")`) and needs
  Windows 10 or later. **Windows Terminal** is recommended. The classic **cmd.exe** console works,
  but use a TrueType font such as Consolas or Cascadia Mono so the glyphs line up, and expect
  slightly slower redraws on big frames. Wide (CJK) glyphs count as two columns. This library's
  Windows paths were reviewed but not run on a real Windows console by the author of this
  initial version, so please report problems.
* **Ctrl+C / exceptions:** the loader's `finally` stops the thread (`Event.set()` + `join()`),
  wipes the animation, resets colours and shows the cursor; an `atexit` hook covers abnormal
  exits while a loader is running.

## Roadmap

* A switch for light terminal backgrounds (invert luminance mapping / reversed charset).
* Frame de-duplication and delta encoding for smaller files.
* Background-colour (half-block) rendering for double vertical resolution.
* Rework luminance and resolution

## Why i wrote asciilibx?

As an ML engineer I spend a lot of time waiting on terminal jobs: loading
models, preprocessing datasets, restoring checkpoints. In those moments the
terminal is usually either silent and looks frozen, or flooded with scrolling
log lines. Neither is pleasant to stare at.

Most of my projects are terminal-based, so I built asciilibx for myself first:
a small animation plays while the slow work runs, and I send the real logs to a file with logging, so nothing is lost. I'm sharing it for anyone who wants their CLI tools
to feel a bit more polished.



## Development

```bash
pip install -e ".[dev]"
pytest
ruff check . && mypy
```

## License

MIT, see [LICENSE](LICENSE).
