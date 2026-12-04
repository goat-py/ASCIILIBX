"""asciilibx - ASCII-art loading animations for Python entry points.

Public API::

    from asciilibx import Loader, generate, validate_asset

Importing this package has no side effects (no terminal writes, no argv parsing,
no Pillow import).
"""

from .format import Asset, AssetError, Frame, load_asset, save_asset, validate_asset
from .generator import generate, generate_to_file, rgb_to_xterm256
from .player import Loader

__version__ = "0.1.0"

__all__ = [
    "Loader",
    "generate",
    "generate_to_file",
    "validate_asset",
    "load_asset",
    "save_asset",
    "rgb_to_xterm256",
    "Asset",
    "Frame",
    "AssetError",
    "__version__",
]
