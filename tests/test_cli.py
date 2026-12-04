import json
import os
import subprocess
import sys

import pytest

from asciilibx import cli
from conftest import make_data

SRC = os.path.join(os.path.dirname(__file__), "..", "src")


def test_validate_ok_and_exit_codes(tmp_path, capsys):
    p = tmp_path / "ok.ascii"
    p.write_text(json.dumps(make_data()))
    assert cli.main(["validate", str(p)]) == 0
    assert "OK" in capsys.readouterr().out

    bad = tmp_path / "bad.ascii"
    bad.write_text(json.dumps(make_data(lines=["a\x1b[2Jb "], width=3)))
    assert cli.main(["validate", str(bad)]) == 1
    err = capsys.readouterr().err
    assert "INVALID" in err and "frame 1, line 1" in err


def test_validate_missing_file(tmp_path, capsys):
    assert cli.main(["validate", str(tmp_path / "nope")]) == 1


def test_generate_prints_stats_on_stdout_progress_on_stderr(tmp_path, capsys):
    PIL = pytest.importorskip("PIL.Image")
    src = tmp_path / "in.png"
    PIL.new("RGBA", (20, 20), (255, 255, 255, 255)).save(src)
    out = tmp_path / "o.ascii"
    assert cli.main(["generate", str(src), "-o", str(out), "--width", "10", "--fps", "8"]) == 0
    stdout = capsys.readouterr().out
    assert "1 frame(s)" in stdout and "10x5" in stdout and f"{out.stat().st_size:,} bytes" in stdout
    assert json.loads(out.read_text())["fps"] == 8
    assert cli.main(["validate", str(out)]) == 0


def test_generate_gzip_dither_charset_none(tmp_path):
    PIL = pytest.importorskip("PIL.Image")
    src = tmp_path / "in.png"
    PIL.new("RGB", (20, 20), (120, 120, 120)).save(src)
    out = tmp_path / "o.ascii"
    assert cli.main(["generate", str(src), "-o", str(out), "--width", "8", "--gzip", "--dither",
                     "--color", "none", "--charset", ".#"]) == 0
    assert out.read_bytes()[:2] == b"\x1f\x8b"
    assert cli.main(["validate", str(out)]) == 0


def test_generate_errors_are_clean(tmp_path, capsys):
    pytest.importorskip("PIL")
    junk = tmp_path / "junk.png"
    junk.write_bytes(b"not an image")
    assert cli.main(["generate", str(junk), "-o", str(tmp_path / "o")]) == 1
    assert "error:" in capsys.readouterr().err
    assert cli.main(["generate", str(tmp_path / "missing.png"), "-o", str(tmp_path / "o")]) == 1


def test_play_non_tty_is_quiet_and_quick(tmp_path, capsys):
    p = tmp_path / "ok.ascii"
    p.write_text(json.dumps(make_data(lines=["abc"], color_mode="none")))
    assert cli.main(["play", str(p), "--once"]) == 0
    assert capsys.readouterr().out == ""


def test_play_bad_asset(tmp_path, capsys):
    p = tmp_path / "bad.ascii"
    p.write_text("{")
    assert cli.main(["play", str(p)]) == 1


def test_parser_requires_command_and_argv_is_explicit():
    with pytest.raises(SystemExit):
        cli.main([])
    with pytest.raises(SystemExit):
        cli.main(["--version"])


def test_python_dash_m_entry_point(tmp_path):
    p = tmp_path / "ok.ascii"
    p.write_text(json.dumps(make_data()))
    r = subprocess.run([sys.executable, "-m", "asciilibx", "validate", str(p)],
                       capture_output=True, text=True, env={**os.environ, "PYTHONPATH": SRC})
    assert r.returncode == 0 and "OK" in r.stdout
