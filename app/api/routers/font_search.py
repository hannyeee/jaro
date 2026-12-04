"""HTTP contract for the local Hangul font search."""

import logging
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from pyarrow import ArrowException

from app.core.font_search import CaptureError, MAX_IMAGE_BYTES, capture_feature, search_fonts

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)


class Candidate(BaseModel):
    font_id: str
    family: str
    style: str
    rank: int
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
    503: {"description": "The local index or source catalog is unavailable"},
})
def search(image: Annotated[UploadFile, File()], glyph: Annotated[str, Form()] = "가"):
    if glyph != "가":
        raise HTTPException(422, "현재 ‘가’ 한 글자만 검색할 수 있어요.")
    raw = image.file.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "이미지는 10 MB 이하여야 해요.")
    try:
        feature = capture_feature(raw)
    except CaptureError as error:
        raise HTTPException(error.status_code, str(error)) from error
    try:
        results = search_fonts(feature, glyph)
    except (OSError, ArrowException, KeyError, TypeError, ValueError) as error:
        logger.warning("Could not query the local font index", exc_info=True)
        raise HTTPException(503, "로컬 글꼴 인덱스를 읽을 수 없어요.") from error
    return {"glyph": glyph, "candidates": results}
