import asyncio
import io
import threading
import time

import pytest

from asciilibx import Loader, player
from asciilibx.format import Asset, AssetError, Frame
from conftest import FakeTTY

ASSET = Asset(
    fps=200,
    width=3,
    color_mode="8bit",
    frames=[
        Frame(["\x1b[38;5;196mA\x1b[0m  ", "  B"], 1.0),
        Frame(["\x1b[38;5;46mC\x1b[0m  ", "  D"], 1.0),
    ],
)


@pytest.fixture(autouse=True)
def fixed_terminal(monkeypatch):
    monkeypatch.setattr(player, "terminal_size", lambda: (80, 24))


A_MARK = "\x1b[38;5;196mA"   # frame 1, unambiguous (plain "A" also occurs in ESC[1A)
C_MARK = "\x1b[38;5;46mC"    # frame 2


def loader_threads():
    return [t for t in threading.enumerate() if t.name == "asciilibx-loader"]


def wait_for(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


def test_frames_are_written_and_thread_terminates(tty):
    with Loader(ASSET, stream=tty):
        assert wait_for(lambda: "C" in tty.getvalue() and "A" in tty.getvalue())
        assert len(loader_threads()) == 1
    out = tty.getvalue()
    assert not loader_threads()
    assert out.startswith("\x1b[?25l")            # cursor hidden first
    assert out.endswith("\x1b[0m\x1b[?25h")       # colour reset + cursor shown last
    assert "\x1b[38;5;196mA" in out                # colour passes through
    assert "\x1b[1A" in out                        # 2-line frame -> cursor up N-1 = 1
    assert "\b" not in out and "\x1b[2J" not in out
    assert "\r" in out


def test_multiline_frame_is_printed_then_cursor_moves_up(tty):
    with Loader(ASSET, stream=tty):
        wait_for(lambda: "\x1b[1A" in tty.getvalue())
    body = tty.getvalue().split("\x1b[?25l", 1)[1]
    first = body.split("\x1b[1A", 1)[0]
    assert first.count("\n") == 1 and "A" in first and "B" in first


def test_region_is_cleared_on_exit(tty):
    with Loader(ASSET, stream=tty):
        wait_for(lambda: "\x1b[1A" in tty.getvalue())
    tail = tty.getvalue()[-60:]
    assert "\r   \n\r   \x1b[1A\r" in tail            # two blank 3-wide lines, back at top


def test_non_tty_prints_nothing_and_starts_no_thread():
    buf = io.StringIO()
    with Loader(ASSET, stream=buf):
        assert not loader_threads()
    assert buf.getvalue() == ""


def test_non_tty_static_fallback_prints_one_plain_frame():
    buf = io.StringIO()
    with Loader(ASSET, stream=buf, static_fallback=True):
        pass
    assert buf.getvalue() == "A  \n  B\n"             # first frame, no ANSI at all


def test_default_stream_is_stderr(capsys):
    with Loader(ASSET):
        pass
    cap = capsys.readouterr()
    assert cap.out == "" and cap.err == ""            # captured stderr is not a tty


def test_dumb_terminal_does_not_animate(tty, monkeypatch):
    monkeypatch.setenv("TERM", "dumb")
    with Loader(ASSET, stream=tty):
        assert not loader_threads()
    assert tty.getvalue() == ""


def test_no_color_env_strips_sgr(tty, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    with Loader(ASSET, stream=tty):
        wait_for(lambda: "C" in tty.getvalue())
    assert "38;5" not in tty.getvalue() and "A" in tty.getvalue()


def test_color_mode_none_override(tty):
    with Loader(ASSET, stream=tty, color_mode="none"):
        wait_for(lambda: "A" in tty.getvalue())
    assert "38;5" not in tty.getvalue()


def test_decorator_keeps_metadata_returns_result_and_passes_args(tty):
    @Loader(ASSET, stream=tty)
    def work(a, b=2):
        """docstring"""
        time.sleep(0.03)
        return a + b

    assert work.__name__ == "work" and work.__doc__ == "docstring"
    assert work(1, b=5) == 6
    assert work(1) == 3                                # decorator is reusable
    assert not loader_threads()
    assert tty.getvalue().count("\x1b[?25l") == 2 == tty.getvalue().count("\x1b[?25h")


def test_exception_restores_terminal_and_propagates(tty):
    @Loader(ASSET, stream=tty)
    def boom():
        time.sleep(0.03)
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        boom()
    assert not loader_threads()
    assert tty.getvalue().endswith("\x1b[0m\x1b[?25h")


def test_keyboard_interrupt_restores_terminal(tty):
    with pytest.raises(KeyboardInterrupt):
        with Loader(ASSET, stream=tty):
            wait_for(lambda: "A" in tty.getvalue())
            raise KeyboardInterrupt
    assert not loader_threads() and tty.getvalue().endswith("\x1b[?25h")


def test_loop_true_repeats_frames(tty):
    with Loader(ASSET, stream=tty):
        assert wait_for(lambda: tty.getvalue().count(A_MARK) >= 3)


def test_loop_false_plays_once_and_holds_last_frame(tty):
    with Loader(ASSET, stream=tty, loop=False):
        assert wait_for(lambda: "C" in tty.getvalue())
        time.sleep(0.05)
        assert tty.getvalue().count(A_MARK) == 1 and tty.getvalue().count(C_MARK) == 1
        assert len(loader_threads()) == 1               # still holding, not finished
    assert not loader_threads()


def test_fps_override_changes_speed(tty):
    slow = FakeTTY()
    with Loader(ASSET, stream=slow, fps_override=5):
        time.sleep(0.25)
    with Loader(ASSET, stream=tty, fps_override=500):
        time.sleep(0.25)
    assert tty.getvalue().count(A_MARK) > slow.getvalue().count(A_MARK) * 5


def test_frame_delay_multiplier(tty):
    asset = Asset(fps=100, width=1, color_mode="none",
                  frames=[Frame(["a"], 1.0), Frame(["b"], 10.0)])   # b is held 10x longer
    with Loader(asset, stream=tty):
        time.sleep(0.3)
    out = tty.getvalue()
    assert out.count("a") > 2 and out.count("a") < 8 and out.count("b") >= 1


def test_narrow_terminal_crops_instead_of_wrapping(tty, monkeypatch):
    monkeypatch.setattr(player, "terminal_size", lambda: (3, 24))   # 2 usable columns
    with Loader(ASSET, stream=tty):
        wait_for(lambda: "\x1b[1A" in tty.getvalue())
    from asciilibx.format import strip_sgr
    body = strip_sgr(tty.getvalue().split("\x1b[?25l", 1)[1])
    segments = body.replace("\x1b[?25h", "").replace("\x1b[1A", "").replace("\n", "\r").split("\r")
    assert any(segments) and all(len(seg) <= 2 for seg in segments)   # 3 cols - 1 spare


def test_short_terminal_crops_rows(tty, monkeypatch):
    monkeypatch.setattr(player, "terminal_size", lambda: (80, 2))   # 1 usable row
    with Loader(ASSET, stream=tty):
        wait_for(lambda: "A" in tty.getvalue())
    assert "B" not in tty.getvalue() and "\x1b[1A" not in tty.getvalue()


def test_start_twice_raises(tty):
    ld = Loader(ASSET, stream=tty)
    ld.start()
    try:
        with pytest.raises(RuntimeError):
            ld.start()
    finally:
        ld.stop()
    ld.stop()                                           # stop() is idempotent


def test_loader_is_restartable(tty):
    ld = Loader(ASSET, stream=tty)
    for _ in range(2):
        with ld:
            wait_for(lambda: "A" in tty.getvalue())
    assert tty.getvalue().count("\x1b[?25h") == 2


def test_broken_stream_does_not_crash_the_app():
    class Broken(FakeTTY):
        n = 0

        def write(self, s):
            Broken.n += 1
            if Broken.n > 2:
                raise BrokenPipeError
            return super().write(s)

    with Loader(ASSET, stream=Broken()):
        time.sleep(0.05)
    assert not loader_threads()


def test_async_function_decorator(tty):
    @Loader(ASSET, stream=tty)
    async def coro(x):
        await asyncio.sleep(0.03)
        return x * 2

    assert asyncio.run(coro(21)) == 42
    assert tty.getvalue().startswith("\x1b[?25l") and not loader_threads()


def test_atexit_hook_is_registered_only_while_running(tty, monkeypatch):
    reg, unreg = [], []
    monkeypatch.setattr(player.atexit, "register", lambda f: reg.append(f))
    monkeypatch.setattr(player.atexit, "unregister", lambda f: unreg.append(f))
    with Loader(ASSET, stream=tty):
        assert len(reg) == 1 and not unreg
    assert len(unreg) == 1


def test_constructor_validation(tmp_path):
    with pytest.raises(ValueError):
        Loader(ASSET, color_mode="24bit")
    with pytest.raises(ValueError):
        Loader(ASSET, fps_override=0)
    with pytest.raises(AssetError):
        Loader(tmp_path / "missing.ascii")
