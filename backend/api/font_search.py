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
)
from batch.glyph_features import normalize_glyph

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)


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
