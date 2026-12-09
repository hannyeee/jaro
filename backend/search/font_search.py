"""Search the local Spark index using the same grayscale mask normalization."""

from base64 import b64encode
from collections import defaultdict
from contextlib import contextmanager
import csv
from io import BytesIO
import os
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError
import pyarrow.parquet as parquet
from backend.search.connect_index import read_connect_rows

from batch.glyph_features import FEATURE_SIZE, FEATURE_VERSION, normalize_mask
from batch.index_store import index_paths

DATA_ROOT = Path(__file__).resolve().parents[2] / "data"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000


class CaptureError(ValueError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class UnindexedGlyph(ValueError):
    pass


def background_level(image: Image.Image) -> int:
    width, height = image.size
    edges = ((0, 0, width, 1), (0, height - 1, width, height),
             (0, 0, 1, height), (width - 1, 0, width, height))
    return int(median(pixel for edge in edges for pixel in image.crop(edge).tobytes()))


@contextmanager
def open_search_image(raw):
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format not in {"PNG", "JPEG", "WEBP"}:
                raise CaptureError(415, "PNG, JPG, WebP 이미지를 선택해 주세요.")
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise CaptureError(413, "이미지는 2,500만 픽셀 이하여야 해요.")
            if getattr(image, "is_animated", False):
                raise CaptureError(422, "정지 이미지 한 장을 선택해 주세요.")
            yield image
    except Image.DecompressionBombError as error:
        raise CaptureError(413, "이미지는 2,500만 픽셀 이하여야 해요.") from error
    except UnidentifiedImageError as error:
        raise CaptureError(415, "PNG, JPG, WebP 이미지를 선택해 주세요.") from error
    except OSError as error:
        raise CaptureError(422, "이미지를 읽을 수 없어요.") from error


def capture_feature(raw: bytes, *, feature_size: int = FEATURE_SIZE) -> list[float]:
    with open_search_image(raw) as image:
        rgba = ImageOps.exif_transpose(image).convert("RGBA")

    alpha = rgba.getchannel("A")
    if background_level(alpha) <= 8:
        mask = alpha
    else:
        background = Image.new("RGBA", rgba.size, "white")
        gray = Image.alpha_composite(background, rgba).convert("L")
        mask = ImageChops.difference(gray, Image.new("L", gray.size, background_level(gray)))

    peak = mask.getextrema()[1]
    if peak < 12:
        raise CaptureError(422, "배경과 글자가 뚜렷한 ‘가’ 캡처를 올려 주세요.")
    noise_floor = max(7, round(peak * 0.07))
    mask = mask.point([round(255 * i / peak) if noise_floor <= i <= peak else 0 for i in range(256)])
    feature = normalize_mask(mask, feature_size=feature_size)
    if feature is None:
        raise CaptureError(422, "이미지에서 글자 영역을 찾을 수 없어요.")
    return feature


def preview_url(feature: list[float]) -> str:
    pixels = bytes(255 - round(value * 255) for value in feature)
    image = Image.frombytes("L", (FEATURE_SIZE, FEATURE_SIZE), pixels)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + b64encode(buffer.getvalue()).decode("ascii")


def search_fonts(feature: list[float], glyph: str, root: Path = DATA_ROOT):
    return search_font_matches(feature, glyph, root)[1]


def read_local_rows(root, glyph, published_font_ids):
    initial = root / "index" / "initial"
    initial_files = sorted(initial.glob("*.parquet"))
    if not initial_files:
        raise ValueError("The initial index is empty or missing")
    paths = index_paths(initial, root / "index" / "updates")
    shards = initial_files + [
        file for path in paths[1:] for file in sorted(Path(path).glob("*.parquet"))
    ]
    filters = [
        ("feature_version", "=", FEATURE_VERSION),
        ("font_id", "in", list(published_font_ids)),
    ]
    if isinstance(glyph, list):
        filters.append(("glyph", "in", glyph))
    elif glyph is not None:
        filters.append(("glyph", "=", glyph))
    rows = parquet.read_table(
        shards,
        columns=["font_id", "glyph", "feature"],
        filters=filters,
    )
    return rows.to_pylist()


def search_data(root: Path, glyph: str | list[str] | None):
    with (root / "fonts" / "sources.csv").open(encoding="utf-8-sig", newline="") as file:
        sources = {row["sha256"]: row for row in csv.DictReader(file)}
    endpoint = os.environ.get("KINGSEJONG_SPARK_CONNECT")
    rows = (read_connect_rows(endpoint, glyph, FEATURE_VERSION, sources)
            if endpoint else read_local_rows(root, glyph, sources))
    return sources, rows


def compare_masks(feature, vector):
    if len(vector) != len(feature) or any(not 0 <= value <= 1 for value in vector):
        raise ValueError("Invalid index feature")
    overlap = sum(map(min, feature, vector))
    union = sum(map(max, feature, vector))
    similarity = overlap / union if union else 0.0
    distance = sum((sample - indexed) ** 2 for sample, indexed in zip(feature, vector)) / len(vector)
    return similarity, distance


def publisher_url(source):
    link = source["publisher_url"]
    parts = urlsplit(link)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Invalid publisher URL in sources.csv")
    return link


def search_font_matches(feature: list[float], glyph: str | None, root: Path = DATA_ROOT):
    sources, rows = search_data(root, glyph)
    ranked = []
    for row in rows:
        vector = row["feature"]
        source = sources[row["font_id"]]
        similarity, distance = compare_masks(feature, vector)
        ranked.append((similarity, distance, row["font_id"], row["glyph"], source, vector, publisher_url(source)))

    if not ranked:
        raise UnindexedGlyph(glyph)
    ranked.sort(key=lambda row: (-row[0], row[1], row[2], row[3]))
    selected_glyph = glyph if glyph is not None else ranked[0][3]
    families = set()
    results = []
    for similarity, distance, font_id, indexed_glyph, source, vector, link in ranked:
        if indexed_glyph != selected_glyph:
            continue
        family = source["family"]
        if family in families:
            continue
        families.add(family)
        results.append(dict(
            font_id=font_id, family=family, style=source["style"], rank=len(results) + 1,
            similarity=similarity, distance=distance,
            preview_url=preview_url(vector), source_url=link,
        ))
        if len(results) == 3:
            break
    return selected_glyph, results


def search_multi_font_matches(captures: list[tuple[str, list[float]]], root: Path = DATA_ROOT):
    glyphs = list(dict.fromkeys(glyph for glyph, _ in captures))
    sources, rows = search_data(root, glyphs)
    indexed = defaultdict(dict)
    for row in rows:
        indexed[row["glyph"]].setdefault(row["font_id"], row["feature"])

    comparable = [(glyph, feature) for glyph, feature in captures if glyph in indexed]
    if not comparable:
        raise UnindexedGlyph()

    comparisons = defaultdict(list)
    for glyph, feature in comparable:
        for font_id, vector in indexed[glyph].items():
            similarity, distance = compare_masks(feature, vector)
            comparisons[font_id].append((similarity, distance, glyph, vector))

    total = len(comparable)
    ranked = []
    for font_id, scores in comparisons.items():
        similarity = sum(score[0] for score in scores) / total
        distance = sum(score[1] for score in scores) / len(scores)
        best = max(scores, key=lambda score: (score[0], -score[1]))
        ranked.append((similarity, distance, font_id, len(scores), best))
    ranked.sort(key=lambda row: (-row[0], row[1], row[2]))

    families = set()
    results = []
    for similarity, distance, font_id, compared_glyphs, (_, _, glyph, vector) in ranked:
        source = sources[font_id]
        family = source["family"]
        if family in families:
            continue
        families.add(family)
        results.append(dict(
            font_id=font_id, family=family, style=source["style"], rank=len(results) + 1,
            similarity=similarity, distance=distance, glyph=glyph, compared_glyphs=compared_glyphs,
            preview_url=preview_url(vector), source_url=publisher_url(source),
        ))
        if len(results) == 3:
            break
    return "".join(glyph for glyph, _ in comparable), total, results
