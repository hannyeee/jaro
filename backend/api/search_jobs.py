"""Submit and poll asynchronous single and multi-image searches."""

import json
import logging
import os
import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from backend.api.font_search import (
    MultiSearchResult,
    SearchResult,
    normalize_search_glyph,
    normalize_search_glyphs,
    read_search_images,
)
from backend.search.font_search import CaptureError, open_search_image
from backend.search.job_store import JobStore, job_root

router = APIRouter(prefix="/api/search/jobs")
logger = logging.getLogger(__name__)
UNAVAILABLE = "검색 작업을 저장하거나 조회할 수 없어요. 잠시 후 다시 시도해 주세요."
SUBMIT_ERRORS = {
    404: {"description": "Asynchronous search is disabled"},
    413: {"description": "Image size limit exceeded"},
    415: {"description": "Unsupported image format"},
    422: {"description": "Invalid form or image"},
    503: {"description": "Search job storage is unavailable"},
}


class JobAccepted(BaseModel):
    job_id: str
    status: Literal["queued"] = "queued"


class JobError(BaseModel):
    code: str
    message: str
    status_code: int


class JobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "processing", "succeeded", "failed"]
    result: MultiSearchResult | SearchResult | None = None
    error: JobError | None = None


@lru_cache(maxsize=1)
def open_store(root: Path):
    return JobStore(root)


def configured_store():
    if not os.getenv("JARO_KAFKA_BOOTSTRAP_SERVERS"):
        raise HTTPException(404, "비동기 검색이 설정되지 않았어요.")
    try:
        return open_store(job_root())
    except (OSError, sqlite3.Error) as error:
        logger.exception("Could not initialize search job storage")
        raise HTTPException(503, UNAVAILABLE) from error


Store = Annotated[JobStore, Depends(configured_store)]


def submit(store, images, glyphs, *, multi=False):
    raw_images = list(read_search_images(images, multi=multi))
    for raw in raw_images:
        try:
            with open_search_image(raw):
                pass
        except CaptureError as error:
            # Multi-image search can skip an unusable crop and use the other images.
            if not multi or error.status_code != 422:
                raise HTTPException(error.status_code, str(error)) from error
    try:
        job_id = store.enqueue("multi" if multi else "single", raw_images, glyphs)
    except (OSError, sqlite3.Error) as error:
        logger.exception("Could not enqueue search job")
        raise HTTPException(503, UNAVAILABLE) from error
    return JobAccepted(job_id=job_id)


@router.post("", status_code=202, response_model=JobAccepted, responses=SUBMIT_ERRORS)
def create_job(store: Store, image: Annotated[UploadFile, File()], glyph: Annotated[str | None, Form()] = None):
    return submit(store, [image], [normalize_search_glyph(glyph)])


@router.post("/multi", status_code=202, response_model=JobAccepted, responses=SUBMIT_ERRORS)
def create_multi_job(store: Store, image: Annotated[list[UploadFile], File()], glyph: Annotated[list[str], Form()]):
    return submit(store, image, normalize_search_glyphs(image, glyph), multi=True)


@router.get(
    "/{job_id}", response_model=JobStatus, response_model_exclude_none=True,
    responses={404: {"description": "Search job not found"}, 503: {"description": "Search job storage is unavailable"}},
)
def get_job(job_id: UUID, response: Response, store: Store):
    try:
        job = store.status(job_id.hex)
    except sqlite3.Error as error:
        logger.exception("Could not query search job storage")
        raise HTTPException(503, UNAVAILABLE) from error
    if job is None:
        raise HTTPException(404, "검색 작업을 찾을 수 없어요.", headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "result": json.loads(job["result"]) if job["result"] else None,
        "error": json.loads(job["error"]) if job["error"] else None,
    }
