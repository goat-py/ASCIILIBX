import gzip
import json

import pytest

from asciilibx.format import (
    Asset,
    AssetError,
    Frame,
    Limits,
    load_asset,
    save_asset,
    strip_sgr,
    validate_asset,
    validate_data,
    visible_width,
)
from conftest import make_data


def test_valid_asset_passes():
    assert validate_asset(make_data()) == []


def test_visible_width_ignores_sgr():
    assert visible_width("\x1b[38;5;1mab\x1b[0m c") == 4
    assert strip_sgr("\x1b[1;31mX\x1b[0m") == "X"


def test_broken_json(tmp_path):
    p = tmp_path / "bad.ascii"
    p.write_text('{"version": 1, ', encoding="utf-8")
    errors = validate_asset(p)
    assert len(errors) == 1 and "invalid JSON" in errors[0] and "line 1" in errors[0]


def test_missing_file_is_reported(tmp_path):
    assert "cannot read" in validate_asset(tmp_path / "nope.ascii")[0]


@pytest.mark.parametrize("version", [0, 2, "1", None, 1.5, True])
def test_wrong_version(version):
    errors = validate_asset(make_data(version=version))
    assert any("version" in e for e in errors)


@pytest.mark.parametrize(
    "field,value",
    [("fps", "12"), ("fps", 0), ("fps", -1), ("fps", float("inf")), ("width", "3"),
     ("width", 0), ("width", True), ("color_mode", "24bit"), ("frames", {}), ("frames", [])],
)
def test_field_type_errors(field, value):
    d = make_data()
    d[field] = value
    assert any(field in e for e in validate_asset(d))


def test_missing_fields_and_non_object():
    assert validate_asset({}) and all("missing" in e for e in validate_asset({}))
    assert validate_data([1, 2]) == ["asset must be a JSON object"]


INJECTIONS = {
    "cursor up": "\x1b[2A",
    "cursor position": "\x1b[10;10H",
    "clear screen": "\x1b[2J",
    "erase line": "\x1b[2K",
    "hide cursor": "\x1b[?25l",
    "OSC title (BEL)": "\x1b]0;pwned\x07",
    "OSC title (ST)": "\x1b]0;pwned\x1b\\",
    "DCS": "\x1bPq\x1b\\",
    "bare ESC": "\x1b",
    "C1 CSI": "\x9b2J",
    "carriage return": "\r",
    "backspace": "\b",
    "bell": "\x07",
    "newline in a line": "\n",
    "NUL": "\x00",
    "bidi override": "‮",
    "SGR with sub-CSI intermediate": "\x1b[1;2 m",
    "SGR colon params": "\x1b[38:5:196m",
}


@pytest.mark.parametrize("name", list(INJECTIONS))
def test_ansi_injection_rejected(name):
    line = "a" + INJECTIONS[name] + "b"
    d = make_data(lines=[line], width=2)
    errors = validate_asset(d)
    assert errors, f"{name} must be rejected"
    assert errors[0].startswith("frame 1, line 1:")


def test_sgr_is_allowed():
    line = "\x1b[0m\x1b[1;38;5;196m#\x1b[m\x1b[48;5;21m \x1b[0m"
    assert validate_asset(make_data(lines=[line], width=2)) == []


def test_sgr_param_out_of_range():
    assert validate_asset(make_data(lines=["\x1b[38;5;99999mx  "], width=3))


def test_width_mismatch_has_frame_and_line_numbers():
    d = make_data(lines=["abc", "ab", "abcd"], width=3)
    d["frames"].append({"lines": ["abc", "abc", "ab "]})
    errors = validate_asset(d)
    assert "frame 1, line 2: visible width 2 != declared width 3" in errors
    assert "frame 1, line 3: visible width 4 != declared width 3" in errors
    assert not any(e.startswith("frame 2") for e in errors)


def test_line_count_mismatch():
    d = make_data(lines=["abc", "abc"])
    d["frames"].append({"lines": ["abc"]})
    assert any(e.startswith("frame 2: has 1 lines, expected 2") for e in validate_asset(d))


def test_wide_chars_count_two_columns():
    assert visible_width("日本") == 4
    assert validate_asset(make_data(lines=["日a"], width=3)) == []


def test_color_none_rejects_sgr():
    d = make_data(lines=["\x1b[31mab\x1b[0m"], width=2, color_mode="none")
    assert any("color_mode is 'none'" in e for e in validate_asset(d))


@pytest.mark.parametrize("delay,ok", [(1, True), (0.5, True), (2.5, True), (0, False),
                                      (-1, False), ("1", False), (1000, False), (True, False)])
def test_delay(delay, ok):
    d = make_data()
    d["frames"][0]["delay"] = delay
    assert (validate_asset(d) == []) is ok


def test_limits():
    d = make_data()
    d["frames"] = d["frames"] * 3
    assert validate_asset(d, Limits(max_frames=2))
    assert validate_asset(make_data(width=600, lines=["a" * 600]))  # > max_width 500


def test_error_list_is_capped():
    d = make_data(lines=["x"] * 200, width=3)
    errors = validate_asset(d, Limits(max_height=500))
    assert len(errors) <= 52 and "suppressed" in errors[-1]


# ------------------------------------------------------------- reading other formats


def test_gzip_detected_by_magic_not_name(tmp_path):
    p = tmp_path / "plain_name.ascii"
    p.write_bytes(gzip.compress(json.dumps(make_data()).encode()))
    assert load_asset(p).width == 3


def test_gzip_bomb_rejected(tmp_path):
    p = tmp_path / "bomb.ascii"
    p.write_bytes(gzip.compress(b" " * (5 * 1024 * 1024)))
    with pytest.raises(AssetError, match="exceeds limit"):
        load_asset(p, Limits(max_bytes=1024 * 1024))


def test_file_size_limit(tmp_path):
    p = tmp_path / "big.ascii"
    p.write_text(json.dumps(make_data()) + " " * 4096)
    with pytest.raises(AssetError, match="too large"):
        load_asset(p, Limits(max_bytes=1024))


def test_corrupt_gzip(tmp_path):
    p = tmp_path / "c.ascii"
    p.write_bytes(b"\x1f\x8b" + b"garbage")
    with pytest.raises(AssetError, match="gzip"):
        load_asset(p)


def test_utf8_bom(tmp_path):
    p = tmp_path / "bom.ascii"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps(make_data()).encode())
    assert load_asset(p).frames[0].lines


def test_not_utf8(tmp_path):
    p = tmp_path / "x.ascii"
    p.write_bytes(b'{"a": "\xff\xfe"}')
    with pytest.raises(AssetError, match="UTF-8"):
        load_asset(p)


def test_foreign_plain_text_frames_are_padded_and_sanitised(tmp_path):
    p = tmp_path / "frames.txt"
    p.write_text("ab\nc\n\fxyz\nq", encoding="utf-8")
    a = load_asset(p)
    assert a.width == 3 and [f.lines for f in a.frames] == [["ab ", "c  "], ["xyz", "q  "]]
    assert a.color_mode == "none"


def test_foreign_text_with_literal_escape_text_and_injection(tmp_path):
    p = tmp_path / "f.txt"
    p.write_text("\\033[31mR\\033[0m\n", encoding="utf-8")  # literal backslash-033 text
    a = load_asset(p)
    assert a.color_mode == "8bit" and a.frames[0].lines[0].startswith("\x1b[31m")
    q = tmp_path / "evil.txt"
    q.write_text("ab\x1b[2Jcd\n", encoding="utf-8")  # real ESC: must still be rejected
    with pytest.raises(AssetError):
        load_asset(q)


def test_foreign_json_list_of_frames(tmp_path):
    p = tmp_path / "list.json"
    p.write_text(json.dumps(["ab\ncd", ["ef", "gh"]]))
    a = load_asset(p)
    assert len(a.frames) == 2 and a.frames[1].lines == ["ef", "gh"]


def test_strict_mode_rejects_foreign(tmp_path):
    p = tmp_path / "f.txt"
    p.write_text("ab\ncd")
    with pytest.raises(AssetError):
        load_asset(p, lenient=False)


def test_save_load_roundtrip_and_gzip(tmp_path):
    a = Asset(fps=10, width=2, color_mode="none",
              frames=[Frame(["ab"], 1.0), Frame(["cd"], 2.5)])
    for name in ("x.ascii", "x.ascii.gz"):
        n = save_asset(a, tmp_path / name)
        assert n == (tmp_path / name).stat().st_size
        b = load_asset(tmp_path / name)
        assert b == a
    assert (tmp_path / "x.ascii.gz").read_bytes()[:2] == b"\x1f\x8b"


def test_save_refuses_invalid_asset(tmp_path):
    bad = Asset(fps=10, width=2, color_mode="none", frames=[Frame(["a\x1b[2J"], 1.0)])
    with pytest.raises(AssetError):
        save_asset(bad, tmp_path / "bad.ascii")
    assert not (tmp_path / "bad.ascii").exists()


def test_fuzz_accepted_lines_contain_only_text_and_sgr():
    """Property test: whatever the validator accepts cannot hold anything but SGR escapes."""
    import random
    import unicodedata

    from asciilibx.format import SGR_RE, validate_data

    rng = random.Random(1234)
    frags = ["\x1b", "[", "]", "P", "\\", "2", "J", "A", "m", ";", "0", "38", "5", "196", "?",
             "\x07", "\x9b", "\x9d", "\r", "\n", "\b", "\x00", "\x7f", "‮", "​",
             " ", "﻿", " ", "a", "#", "é", "日", "\x1b[31m", "\x1b[0m", "\x1b]0;x\x07",
             "\x1b[2J", "\x1b[1A", "\x1b(0", "\x1bc", "\x1b[?1049h", "\x1b[6n"]
    accepted = 0
    for _ in range(8000):
        line = "".join(rng.choice(frags) for _ in range(rng.randint(1, 8)))
        data = {"version": 1, "fps": 1, "width": 1, "color_mode": "8bit",
                "frames": [{"lines": [line]}]}
        if [e for e in validate_data(data) if "visible width" not in e]:
            continue
        accepted += 1
        assert line.count("\x1b") == len(SGR_RE.findall(line)), repr(line)
        for ch in SGR_RE.sub("", line):
            assert ord(ch) >= 0x20 and not 0x7F <= ord(ch) <= 0x9F, repr(line)
            assert unicodedata.category(ch) not in ("Cf", "Zl", "Zp", "Cc"), repr(line)
    assert accepted > 100  # the fuzzer really exercises the accept path
