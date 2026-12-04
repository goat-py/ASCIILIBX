import io
import warnings

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from asciilibx.format import validate_data  # noqa: E402
from asciilibx.generator import generate, generate_to_file, luminance, rgb_to_xterm256  # noqa: E402

RESET = "\x1b[0m"


def fg(n):
    return f"\x1b[38;5;{n}m"


@pytest.mark.parametrize(
    "rgb,expected",
    [((0, 0, 0), 16), ((255, 255, 255), 231), ((255, 0, 0), 196), ((0, 255, 0), 46),
     ((0, 0, 255), 21), ((255, 255, 0), 226), ((128, 128, 128), 244), ((8, 8, 8), 232),
     ((238, 238, 238), 255), ((95, 135, 175), 67), ((100, 100, 100), 241)],
)
def test_rgb_to_xterm256(rgb, expected):
    assert rgb_to_xterm256(*rgb) == expected


def test_rgb_to_xterm256_range_and_clamping():
    for r in range(0, 256, 15):
        for g in range(0, 256, 15):
            for b in range(0, 256, 15):
                assert 16 <= rgb_to_xterm256(r, g, b) <= 255
    assert rgb_to_xterm256(-5, 300, 0) == rgb_to_xterm256(0, 255, 0)


def test_white_maps_to_last_char_exactly():
    # regression: 0.2126+0.7152+0.0722 != 1.0 in floating point
    a = generate(solid((255, 255, 255, 255), (1, 1)), width=1, cell_aspect=1, color_mode="none")
    assert a.frames[0].lines == ["@"]


def test_luminance_weights():
    assert luminance(255, 255, 255) == pytest.approx(255)
    assert luminance(0, 255, 0) > luminance(255, 0, 0) > luminance(0, 0, 255)


def solid(color, size=(4, 4)):
    return Image.new("RGBA", size, color)


def test_synthetic_4x4_known_colors():
    # columns: black | white | red | transparent
    cols = [(0, 0, 0, 255), (255, 255, 255, 255), (255, 0, 0, 255), (0, 255, 0, 0)]
    im = Image.new("RGBA", (4, 4))
    for y in range(4):
        for x in range(4):
            im.putpixel((x, y), cols[x])
    asset = generate(im, width=4, cell_aspect=1.0)
    assert asset.width == 4 and len(asset.frames) == 1
    # black -> ' ' (index 0, whitespace, no ANSI); white -> '@' (index 9);
    # red: L=54.2 -> int(54.2/255*9)=1 -> '.'; transparent -> ' ' with no colour
    expected = " " + fg(231) + "@" + fg(196) + "." + " " + RESET
    assert asset.frames[0].lines == [expected] * 4
    assert validate_data({"version": 1, "fps": 12, "width": 4, "color_mode": "8bit",
                          "frames": [{"lines": asset.frames[0].lines}]}) == []


def test_charset_index_formula_and_custom_charset():
    for v, ch in [(0, "a"), (127, "a"), (128, "b"), (254, "b"), (255, "c")]:
        a = generate(solid((v, v, v, 255), (1, 1)), width=1, cell_aspect=1, charset="abc",
                     color_mode="none")
        # L = v (weights sum to 1); index = int(v/255*2)
        assert a.frames[0].lines == [ch], v


def test_single_char_charset_and_unicode_charset():
    a = generate(solid((200, 10, 10, 255), (2, 1)), width=2, cell_aspect=1, charset="█",
                 color_mode="none")
    assert a.frames[0].lines == ["██"]


@pytest.mark.parametrize("bad", ["", "a\x1bb", "a\nb", "日本"])
def test_bad_charset(bad):
    with pytest.raises(ValueError):
        generate(solid((1, 1, 1, 255)), charset=bad)


def test_whitespace_is_not_wrapped_and_colour_not_repeated():
    im = Image.new("RGBA", (5, 1), (255, 0, 0, 255))
    im.putpixel((2, 1 - 1), (0, 0, 0, 255))  # black pixel -> space in the middle
    a = generate(im, width=5, cell_aspect=1)
    (line,) = a.frames[0].lines
    assert line == fg(196) + ".." + " " + ".." + RESET  # one SGR for the run, space bare


def test_color_none_has_no_escapes():
    a = generate(solid((255, 255, 255, 255)), width=4, color_mode="none")
    assert all("\x1b" not in ln for ln in a.frames[0].lines) and a.color_mode == "none"


def test_aspect_ratio_compensation():
    im = Image.new("RGBA", (100, 100), (255, 255, 255, 255))
    assert generate(im, width=40).height == 20          # square image -> half as many rows
    assert generate(im, width=40, cell_aspect=1.0).height == 40
    wide = Image.new("RGBA", (200, 50), (255, 255, 255, 255))
    assert generate(wide, width=80).height == 10
    assert generate(Image.new("RGBA", (500, 1)), width=10).height == 1  # never 0 rows


def test_all_lines_have_declared_width():
    from asciilibx.format import visible_width

    a = generate(Image.linear_gradient("L").convert("RGBA"), width=33)
    assert {visible_width(ln) for f in a.frames for ln in f.lines} == {33}


def test_dither_changes_output_and_is_deterministic():
    grad = Image.linear_gradient("L").convert("RGBA").rotate(90).resize((64, 8))
    plain = generate(grad, width=32, color_mode="none", cell_aspect=1.0)
    d1 = generate(grad, width=32, color_mode="none", cell_aspect=1.0, dither=True)
    d2 = generate(grad, width=32, color_mode="none", cell_aspect=1.0, dither=True)
    assert d1.frames[0].lines == d2.frames[0].lines
    assert d1.frames[0].lines != plain.frames[0].lines
    # error diffusion preserves average brightness better than truncation
    charset = " .:-=+*#%@"

    def mean_level(a):
        chars = "".join(a.frames[0].lines)
        return sum(charset.index(c) for c in chars) / len(chars)

    target = 4.5  # a mid-grey gradient should average ~ the middle level
    assert abs(mean_level(d1) - target) < abs(mean_level(plain) - target)


def test_flat_image_dither_is_stable():
    a = generate(solid((255, 255, 255, 255)), width=4, color_mode="none", dither=True)
    assert set("".join(a.frames[0].lines)) == {"@"}


def shade(i, size=(4, 4)):
    """Distinct opaque frames (Pillow merges identical consecutive GIF frames)."""
    return solid((40 * i + 40, 40 * i + 40, 40 * i + 40, 255), size)


def make_gif(frames, **kw):
    buf = io.BytesIO()
    frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:], loop=0, **kw)
    buf.seek(0)
    return buf


def block(color, box, size=(8, 8)):
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    im.paste(color, box)
    return im


def test_gif_disposal_and_transparency_no_ghosting():
    gif = make_gif([block((255, 255, 0, 255), (0, 0, 4, 4)),
                    block((0, 255, 0, 255), (4, 4, 8, 8))], duration=[100, 10], disposal=2)
    a = generate(gif, width=8, cell_aspect=1.0, color_mode="none")
    f1, f2 = a.frames
    assert f1.lines[:4] == ["%%%%    "] * 4 and f1.lines[4:] == [" " * 8] * 4
    assert f2.lines[:4] == [" " * 8] * 4          # frame 1's block was disposed
    assert f2.lines[4:] == ["    ****"] * 4


def test_gif_delays_are_clamped_and_scaled():
    gif = make_gif([shade(i) for i in range(3)], duration=[100, 10, 500])
    a = generate(gif, width=4, fps=10)
    assert [f.delay for f in a.frames] == [1.0, 0.2, 5.0]   # 10 ms clamped to 20 ms at 10 fps


def test_gif_progress_callback_and_stderr_only(capsys):
    gif = make_gif([shade(i) for i in range(3)], duration=50)
    seen = []
    generate(gif, width=4, progress=lambda d, t: seen.append((d, t)))
    assert seen == [(1, 3), (2, 3), (3, 3)]
    assert not gif.closed  # caller's file object is left open
    generate(gif, width=4, progress=True)  # stderr is not a TTY under pytest -> silent
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


def test_apng_frames(tmp_path):
    p = tmp_path / "a.png"
    frames = [solid((255, 255, 255, 255), (4, 4)), solid((0, 0, 0, 255), (4, 4))]
    frames[0].save(p, save_all=True, append_images=frames[1:], duration=[200, 100], loop=0)
    a = generate(p, width=4, fps=10, color_mode="none")
    assert len(a.frames) == 2 and [f.delay for f in a.frames] == [2.0, 1.0]
    assert a.frames[0].lines[0] == "@@@@" and a.frames[1].lines[0] == "    "


def test_jpeg_and_png_files(tmp_path):
    Image.new("RGB", (20, 10), (255, 0, 0)).save(tmp_path / "a.jpg")
    Image.new("RGBA", (20, 10), (255, 0, 0, 255)).save(tmp_path / "a.png")
    for n in ("a.jpg", "a.png"):
        a = generate(tmp_path / n, width=10)
        assert len(a.frames) == 1 and a.height == 3 or a.height == 2


def test_param_validation():
    im = solid((1, 1, 1, 255))
    for kw in ({"width": 0}, {"width": 501}, {"fps": 0}, {"color_mode": "rgb"},
               {"cell_aspect": 0}):
        with pytest.raises(ValueError):
            generate(im, **kw)


def test_too_many_frames_refused():
    gif = make_gif([shade(i, (2, 2)) for i in range(3)], duration=50)
    with pytest.raises(ValueError, match="limit"):
        generate(gif, width=2, max_frames=2)


def test_generate_to_file_stats(tmp_path):
    p = tmp_path / "x.png"
    solid((255, 255, 255, 255), (8, 8)).save(p)
    stats = generate_to_file(p, tmp_path / "o.ascii", width=8)
    assert stats == {"frames": 1, "bytes": (tmp_path / "o.ascii").stat().st_size,
                     "width": 8, "height": 4}


def test_no_deprecation_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        generate(solid((10, 200, 30, 255), (6, 6)), width=6)
