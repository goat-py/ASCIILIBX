import time

import pytest

pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from asciilibx import Loader, generate, load_asset, player, save_asset, validate_asset  # noqa: E402
from asciilibx.format import strip_sgr  # noqa: E402
from conftest import FakeTTY  # noqa: E402


@pytest.mark.parametrize("name", ["rt.ascii", "rt.ascii.gz"])
def test_generate_save_load_play(tmp_path, monkeypatch, name):
    monkeypatch.setattr(player, "terminal_size", lambda: (80, 24))
    frames = [Image.new("RGBA", (16, 16), (255, 40 * i, 0, 255)) for i in range(4)]
    gif = tmp_path / "in.gif"
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=50, loop=0)

    asset = generate(gif, width=16, fps=20)
    path = tmp_path / name
    size = save_asset(asset, path)
    assert size == path.stat().st_size and validate_asset(path) == []

    loaded = load_asset(path)
    assert loaded == asset

    out = FakeTTY()
    with Loader(path, stream=out):
        deadline = time.monotonic() + 2
        while out.getvalue().count("\x1b[7A") < 6 and time.monotonic() < deadline:
            time.sleep(0.01)
    text = out.getvalue()
    # 16 px wide -> 8 rows, so each redraw moves up 7 lines; both frames' colours show up
    assert text.count("\x1b[7A") >= 6
    assert "\x1b[38;5;196m" in text and text.endswith("\x1b[?25h")
    assert {len(strip_sgr(l)) for l in loaded.frames[0].lines} == {16}
