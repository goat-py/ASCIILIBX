"""Create a small synthetic spinner GIF (no binary assets are stored in the repo).

    python examples/make_sample_gif.py spinner.gif
"""

import math
import sys

from PIL import Image, ImageDraw


def make_spinner_gif(path: str, frames: int = 16, size: int = 96) -> None:
    images = []
    for i in range(frames):
        im = Image.new("RGBA", (size, size), (0, 0, 0, 0))  # transparent background
        d = ImageDraw.Draw(im)
        m = size * 0.12
        d.ellipse((m, m, size - m, size - m), outline=(70, 70, 90, 255), width=max(2, size // 20))
        a = 2 * math.pi * i / frames
        cx = size / 2 + (size / 2 - m) * math.cos(a)
        cy = size / 2 + (size / 2 - m) * math.sin(a)
        r = size * 0.09
        hue = (255, int(90 + 160 * i / frames), 60 + int(150 * (1 - i / frames)), 255)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=hue)
        images.append(im)
    images[0].save(path, save_all=True, append_images=images[1:], duration=70, loop=0, disposal=2)


if __name__ == "__main__":
    make_spinner_gif(sys.argv[1] if len(sys.argv) > 1 else "spinner.gif")
