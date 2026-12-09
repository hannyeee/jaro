"""HTTP contract for the local Hangul font search."""

import csv
import logging
import os
import re
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import urlsplit, urlunsplit
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from fastapi.responses import Response
from PIL import Image, ImageDraw, ImageFont
from pyarrow import ArrowException
from backend.search.connect_index import connect_session

from backend.search.font_search import (
    CaptureError,
    DATA_ROOT,
    MAX_IMAGE_BYTES,
    UnindexedGlyph,
    capture_feature,
    search_font_matches,
    search_multi_font_matches,
)
import freetype
from batch.glyph_features import normalize_glyph

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)
MAX_SEARCH_GLYPHS = 16


class Candidate(BaseModel):
    font_id: str
    family: str
    style: str
    rank: int
    similarity: float = Field(ge=0, le=1, description="Weighted overlap of the glyph masks.")
    distance: float
    preview_url: str
    source_url: str


class SearchResult(BaseModel):
    glyph: str
    candidates: list[Candidate]


class MultiCandidate(Candidate):
    glyph: str
    compared_glyphs: int


class MultiSearchResult(BaseModel):
    glyph: str
    compared_glyphs: int
    candidates: list[MultiCandidate]


@router.post("/search", response_model=SearchResult, responses={
    413: {"description": "Image exceeds the size limit"},
    415: {"description": "Unsupported image format"},
    422: {"description": "Invalid input or unsupported glyph"},
    503: {"description": "The font index or source catalog is unavailable"},
})
def search(image: Annotated[UploadFile, File()], glyph: Annotated[str | None, Form()] = None):
    glyph = normalize_search_glyph(glyph)
    return search_image(next(read_search_images([image])), glyph)


def normalize_search_glyph(glyph):
    try:
        return normalize_glyph(glyph) if glyph and glyph.strip() else None
    except ValueError as error:
        raise HTTPException(422, "이미지 속 한글 한 글자를 입력해 주세요.") from error


def search_image(raw, glyph):
    try:
        feature = capture_feature(raw)
    except CaptureError as error:
        raise HTTPException(error.status_code, str(error)) from error
    try:
        selected_glyph, results = search_font_matches(feature, glyph)
    except UnindexedGlyph as error:
        message = (f"‘{glyph}’는 아직 검색 인덱스에 없어요." if glyph
                   else "검색할 수 있는 한글 글자 인덱스를 찾지 못했어요.")
        raise HTTPException(422, message) from error
    except (OSError, ArrowException, KeyError, TypeError, ValueError) as error:
        logger.warning("Could not query the font index", exc_info=True)
        raise HTTPException(503, "글꼴 인덱스를 읽을 수 없어요.") from error
    return {"glyph": selected_glyph, "candidates": results}


@router.post("/search/multi", response_model=MultiSearchResult, responses={
    413: {"description": "Combined images exceed the size limit"},
    415: {"description": "Unsupported image format"},
    422: {"description": "Invalid pairs or no searchable glyph"},
    503: {"description": "The font index or source catalog is unavailable"},
})
def search_multi(image: Annotated[list[UploadFile], File()], glyph: Annotated[list[str], Form()]):
    glyphs = normalize_search_glyphs(image, glyph)
    return search_images(read_search_images(image, multi=True), glyphs)


def normalize_search_glyphs(images, glyphs):
    if len(images) != len(glyphs) or not 1 <= len(images) <= MAX_SEARCH_GLYPHS:
        raise HTTPException(422, f"이미지와 글자를 최대 {MAX_SEARCH_GLYPHS}쌍으로 보내 주세요.")
    try:
        return [normalize_glyph(value) for value in glyphs]
    except ValueError as error:
        raise HTTPException(422, "이미지마다 한글 한 글자를 입력해 주세요.") from error


def read_search_images(images, *, multi=False):
    remaining = MAX_IMAGE_BYTES
    for upload in images:
        raw = upload.file.read(remaining + 1)
        remaining -= len(raw)
        if remaining < 0:
            message = "이미지의 합계는 10 MB 이하여야 해요." if multi else "이미지는 10 MB 이하여야 해요."
            raise HTTPException(413, message)
        yield raw


def search_images(images, glyphs):
    captures = []
    for raw, char in zip(images, glyphs, strict=True):
        try:
            captures.append((char, capture_feature(raw)))
        except CaptureError as error:
            if error.status_code != 422:
                raise HTTPException(error.status_code, str(error)) from error
    if not captures:
        raise HTTPException(422, "비교할 수 있는 한글 글자 영역을 찾지 못했어요.")
    try:
        selected, total, results = search_multi_font_matches(captures)
    except UnindexedGlyph as error:
        raise HTTPException(422, "검색할 수 있는 한글 글자 인덱스를 찾지 못했어요.") from error
    except (OSError, ArrowException, KeyError, TypeError, ValueError) as error:
        logger.warning("Could not query the font index", exc_info=True)
        raise HTTPException(503, "글꼴 인덱스를 읽을 수 없어요.") from error
    return {"glyph": selected, "compared_glyphs": total, "candidates": results}


@router.get("/search/preview/{font_id}", response_class=Response)
def candidate_preview(font_id: str, text: str, lines: Literal["1", "2"] = "2"):
    if (
        not re.fullmatch(r"[a-f0-9]{64}", font_id)
        or len(text) > 64
        or not re.fullmatch(r"[가-힣 .,?]+(?:\n[가-힣 .,?]+)?", text)
        or not all(line.strip() for line in text.splitlines())
        or (lines == "1" and "\n" in text)
    ):
        raise HTTPException(422, "Invalid font preview")
    font_root = DATA_ROOT / "fonts"
    try:
        with (font_root / "sources.csv").open(encoding="utf-8-sig", newline="") as catalog:
            source = next((row for row in csv.DictReader(catalog) if row["sha256"] == font_id), None)
        if source is None:
            raise HTTPException(404, "Font preview unavailable")
        relative = PurePosixPath(source["file"] or f"collected/{font_id}/font.ttf")
        if relative.is_absolute() or ".." in relative.parts or any(char in str(relative) for char in "\\*?[]{}%#"):
            raise HTTPException(404, "Font preview unavailable")
        endpoint = os.getenv("KINGSEJONG_SPARK_CONNECT")
        if endpoint:
            initial = urlsplit(os.environ["KINGSEJONG_HDFS_INITIAL"])
            root = PurePosixPath(initial.path).parent.parent / "fonts"
            uri = urlunsplit((initial.scheme, initial.netloc, str(root / relative), "", ""))
            row = connect_session(endpoint).read.format("binaryFile").load(uri).where("length <= 33554432").select("content").first()
            raw = bytes(row.content) if row else b""
        else:
            path = (font_root / relative).resolve()
            if not path.is_relative_to(font_root.resolve()):
                raise HTTPException(404, "Font preview unavailable")
            with path.open("rb") as file:
                raw = file.read(33554433)
        if not raw or len(raw) > 33554432 or sha256(raw).hexdigest() != font_id:
            raise HTTPException(404, "Font preview unavailable")
        coverage = freetype.Face.from_bytes(raw)
        if any(not char.isspace() and not coverage.get_char_index(ord(char)) for char in set(text)):
            raise HTTPException(404, "Font does not support the preview text")
        face = ImageFont.truetype(BytesIO(raw), 64)
        rendered_text = text
        if lines == "2" and "\n" not in text and len(text) > 24 and " " in text:
            midpoint = len(text) // 2
            split_at = min((i for i, char in enumerate(text) if char == " "), key=lambda i: abs(i - midpoint))
            rendered_text = text[:split_at] + "\n" + text[split_at + 1:]
        measure = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
        left, top, right, bottom = measure.multiline_textbbox((0, 0), rendered_text, font=face, spacing=12)
        canvas = Image.new("RGBA", (right - left + 16, bottom - top + 16))
        ImageDraw.Draw(canvas).multiline_text((8 - left, 8 - top), rendered_text, font=face, spacing=12, fill="#1e3f2b")
        output = BytesIO()
        canvas.save(output, format="PNG")
    except HTTPException:
        raise
    except Exception:
        logger.warning("Could not render candidate preview", exc_info=True)
        raise HTTPException(404, "Font preview unavailable") from None
    return Response(output.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})
