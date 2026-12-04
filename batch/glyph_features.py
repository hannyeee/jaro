"""Shared pixel normalization and reference-glyph rendering."""

import freetype
from PIL import Image

FEATURE_VERSION = "gray32-v1"
FEATURE_SIZE = 32
RENDER_SIZE = 128


def normalize_mask(mask: Image.Image) -> list[float] | None:
    """Normalize a light-on-dark grayscale glyph mask for pixel comparison."""
    if mask.mode != "L":
        raise ValueError("Expected an L-mode grayscale mask")
    box = mask.getbbox()
    if box is None:
        return None

    cropped = mask.crop(box)
    scale = FEATURE_SIZE / max(cropped.size)
    size = tuple(max(1, round(side * scale)) for side in cropped.size)
    resized = cropped.resize(size, Image.Resampling.LANCZOS)
    canvas = Image.new("L", (FEATURE_SIZE, FEATURE_SIZE))
    canvas.paste(resized, tuple((FEATURE_SIZE - side) // 2 for side in size))
    return [pixel / 255.0 for pixel in canvas.tobytes()]


def render_feature(font_bytes: bytes, glyph: str) -> list[float] | None:
    """Render an actual cmap entry, skipping fonts without the requested glyph."""
    face = freetype.Face.from_bytes(font_bytes)
    glyph_index = face.get_char_index(ord(glyph))
    if not glyph_index:
        return None

    face.set_pixel_sizes(0, RENDER_SIZE)
    # Some source fonts have broken TrueType hints. Render their outlines directly.
    face.load_glyph(glyph_index, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING)
    bitmap = face.glyph.bitmap
    if not bitmap.width or not bitmap.rows:
        return None
    if bitmap.pixel_mode != freetype.FT_PIXEL_MODE_GRAY:
        raise ValueError(f"Expected a grayscale glyph bitmap: {face.family_name!r}")
    mask = Image.frombytes(
        "L", (bitmap.width, bitmap.rows), bytes(bitmap.buffer), "raw", "L", bitmap.pitch, 1
    )
    return normalize_mask(mask)
