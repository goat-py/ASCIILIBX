"""Generate an asset from a (synthetic) GIF and play it while "work" runs.

    python examples/demo_decorator.py            # needs: pip install asciilibx[generator]
"""

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from make_sample_gif import make_spinner_gif  # noqa: E402

from asciilibx import Loader, generate_to_file  # noqa: E402

tmp = tempfile.mkdtemp(prefix="asciilibx-demo-")
gif, asset = os.path.join(tmp, "spinner.gif"), os.path.join(tmp, "spinner.ascii")

make_spinner_gif(gif)
stats = generate_to_file(gif, asset, width=28, fps=14, progress=True)
print(f"generated {stats['frames']} frames, {stats['bytes']:,} bytes")


@Loader(asset)  # decorator form: plays until the function returns
def main() -> str:
    time.sleep(4)  # pretend to load models / connect to a database
    return "ready"


print("start-up:", main())

with Loader(asset, loop=False):  # context-manager form
    time.sleep(1.2)
print("done")
