import io
import os

from asciilibx import terminal as T
from asciilibx.format import visible_width


def test_cursor_up():
    assert T.cursor_up(3) == "\x1b[3A"
    assert T.cursor_up(0) == "" and T.cursor_up(-2) == ""


def test_is_tty(tty):
    assert T.is_tty(tty)
    assert not T.is_tty(io.StringIO())
    closed = io.StringIO()
    closed.close()
    assert not T.is_tty(closed)


def test_color_enabled(tty, monkeypatch):
    assert T.color_enabled("8bit", tty)
    assert not T.color_enabled("none", tty)
    assert not T.color_enabled("8bit", io.StringIO())  # not a tty
    monkeypatch.setenv("NO_COLOR", "1")
    assert not T.color_enabled("8bit", tty)
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert not T.color_enabled("8bit", tty) and not T.can_animate(tty)


def test_empty_no_color_is_ignored(tty, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "")  # per no-color.org, empty means unset
    assert T.color_enabled("8bit", tty)


def test_enable_vt_is_idempotent_and_only_calls_system_on_windows(monkeypatch):
    calls = []
    monkeypatch.setattr(T, "_vt_enabled", False)
    monkeypatch.setattr(T.os, "system", lambda c: calls.append(c))
    monkeypatch.setattr(T.os, "name", "nt")
    T.enable_vt()
    T.enable_vt()
    assert calls == [""]
    monkeypatch.setattr(T, "_vt_enabled", False)
    monkeypatch.setattr(T.os, "name", "posix")
    T.enable_vt()
    assert calls == [""]


def test_crop_line_keeps_sgr_intact():
    line = "\x1b[38;5;196mabc\x1b[38;5;46mdef\x1b[0m"
    cut = T.crop_line(line, 4)
    assert visible_width(cut) == 4
    assert cut == "\x1b[38;5;196mabc\x1b[38;5;46md" + T.RESET
    assert T.crop_line(line, 10) == line
    assert T.crop_line(line, 0) == ""


def test_crop_line_wide_chars():
    assert visible_width(T.crop_line("日本語", 5)) == 4


def test_terminal_size_fallback(monkeypatch):
    monkeypatch.setattr(T.shutil, "get_terminal_size", lambda fb: os.terminal_size(fb))
    assert T.terminal_size((70, 20)) == (70, 20)


def test_import_has_no_side_effects():
    import subprocess
    import sys

    code = ("import sys, os; calls=[]; os.system=lambda c: calls.append(c); "
            "import asciilibx, asciilibx.cli, asciilibx.player; "
            "assert not calls; assert 'PIL' not in sys.modules, 'Pillow imported eagerly'")
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": src})
    assert r.returncode == 0, r.stderr
    assert r.stdout == "" and r.stderr == ""
