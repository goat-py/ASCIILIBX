import io

import pytest


class FakeTTY(io.StringIO):
    """In-memory stream that claims to be a terminal."""

    def isatty(self) -> bool:  # noqa: D401
        return True


@pytest.fixture
def tty():
    return FakeTTY()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    yield


def make_data(lines=None, width=3, color_mode="8bit", **extra):
    lines = lines if lines is not None else ["\x1b[38;5;196m#\x1b[0m  "]
    d = {
        "version": 1,
        "fps": 12,
        "width": width,
        "color_mode": color_mode,
        "frames": [{"lines": lines}],
    }
    d.update(extra)
    return d


@pytest.fixture
def small_asset_path(tmp_path):
    import json

    p = tmp_path / "a.ascii"
    data = make_data(
        lines=["\x1b[38;5;196m#\x1b[0m  ", "  \x1b[38;5;46m@\x1b[0m"], width=3
    )
    data["frames"].append({"delay": 2, "lines": ["   ", "###"]})
    p.write_text(json.dumps(data), encoding="utf-8")
    return p
