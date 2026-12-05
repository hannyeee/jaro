"""HTTP contract for the local Hangul font search."""

import logging
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from pyarrow import ArrowException

from backend.search.font_search import (
    CaptureError,
    MAX_IMAGE_BYTES,
    UnindexedGlyph,
    capture_feature,
    search_font_matches,
    search_multi_font_matches,
)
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
    try:
        glyph = normalize_glyph(glyph) if glyph and glyph.strip() else None
    except ValueError as error:
        raise HTTPException(422, "이미지 속 한글 한 글자를 입력해 주세요.") from error
    raw = image.file.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "이미지는 10 MB 이하여야 해요.")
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
    if len(image) != len(glyph) or not 1 <= len(image) <= MAX_SEARCH_GLYPHS:
        raise HTTPException(422, f"이미지와 글자를 최대 {MAX_SEARCH_GLYPHS}쌍으로 보내 주세요.")
    try:
        glyphs = [normalize_glyph(value) for value in glyph]
    except ValueError as error:
        raise HTTPException(422, "이미지마다 한글 한 글자를 입력해 주세요.") from error

    captures = []
    remaining = MAX_IMAGE_BYTES
    for upload, char in zip(image, glyphs):
        raw = upload.file.read(remaining + 1)
        remaining -= len(raw)
        if remaining < 0:
            raise HTTPException(413, "이미지의 합계는 10 MB 이하여야 해요.")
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
