"""Shared pixel normalization and reference-glyph rendering."""

from hashlib import sha256
from pathlib import Path, PurePosixPath
import unicodedata

import freetype
from PIL import Image

FEATURE_VERSION = "gray32-v1"
FEATURE_SIZE = 32
RENDER_SIZE = 128
MAX_FONT_BYTES = 64 * 1024 * 1024


def normalize_glyph(value: str) -> str:
    glyph = unicodedata.normalize("NFC", value.strip())
    if len(glyph) != 1 or not 0xAC00 <= ord(glyph) <= 0xD7A3:
        raise ValueError("Expected one Hangul syllable (가–힣)")
    return glyph


def load_glyphs(path: Path) -> list[str]:
    glyphs = list(dict.fromkeys(map(normalize_glyph, path.read_text(encoding="utf-8-sig").split())))
    if not glyphs:
        raise ValueError("The glyph list is empty")
    return glyphs


def normalize_mask(mask: Image.Image, *, feature_size: int = FEATURE_SIZE) -> list[float] | None:
    """Normalize a light-on-dark grayscale glyph mask for pixel comparison."""
    if mask.mode != "L":
        raise ValueError("Expected an L-mode grayscale mask")
    box = mask.getbbox()
    if box is None:
        return None

    cropped = mask.crop(box)
    scale = feature_size / max(cropped.size)
    size = tuple(max(1, round(side * scale)) for side in cropped.size)
    resized = cropped.resize(size, Image.Resampling.LANCZOS)
    canvas = Image.new("L", (feature_size, feature_size))
    canvas.paste(resized, tuple((feature_size - side) // 2 for side in size))
    return [pixel / 255.0 for pixel in canvas.tobytes()]


def render_feature(font_bytes: bytes, glyph: str) -> list[float] | None:
    """Render an actual cmap entry, skipping fonts without the requested glyph."""
    face = freetype.Face.from_bytes(font_bytes)
    face.set_pixel_sizes(0, RENDER_SIZE)
    return render_glyph(face, glyph)


def render_glyphs(font_bytes: bytes, glyphs: list[str], *, feature_size: int = FEATURE_SIZE):
    """Open a font once and reuse the face for each indexed syllable."""
    face = freetype.Face.from_bytes(font_bytes)
    face.set_pixel_sizes(0, max(RENDER_SIZE, feature_size * 4))
    features = []
    for glyph in glyphs:
        feature = render_glyph(face, glyph, feature_size=feature_size)
        if feature is not None:
            features.append((glyph, feature))
    return features


def render_glyph(face, glyph: str, *, feature_size: int = FEATURE_SIZE) -> list[float] | None:
    glyph_index = face.get_char_index(ord(glyph))
    if not glyph_index:
        return None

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
    return normalize_mask(mask, feature_size=feature_size)


def render_registration(candidate, *, fonts_root):
    entry, glyphs = candidate
    digest, filename = entry
    root = Path(fonts_root)
    try:
        path = (root / filename).resolve()
    except RuntimeError:
        return entry, "invalid_path", None
    if not path.is_relative_to(root):
        return entry, "path_outside_fonts", None
    try:
        if not path.is_file():
            return entry, "file_missing", None
        with path.open("rb") as stream:
            raw = stream.read(MAX_FONT_BYTES + 1)
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return entry, "file_missing", None
    if len(raw) > MAX_FONT_BYTES:
        return entry, "file_too_large", None
    allowed = {".ttf": (b"\x00\x01\x00\x00", b"true"), ".otf": (b"OTTO",)}
    if raw[:4] not in allowed[PurePosixPath(filename).suffix.lower()]:
        return entry, "invalid_font", None
    if sha256(raw).hexdigest() != digest:
        return entry, "hash_mismatch", None
    try:
        features = render_glyphs(raw, glyphs)
    except (freetype.FT_Exception, ValueError):
        return entry, "invalid_font", None
    if not features:
        return entry, "glyph_missing", None
    return entry, "indexed", features
