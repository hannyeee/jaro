"""Store search evaluations; retain an image only with explicit consent."""

import json
import os
from hashlib import sha256
from io import BytesIO
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError

router = APIRouter(prefix="/api")
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
ALLOWED = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}


@router.post("/search/feedback", status_code=201)
def submit_search_feedback(
    reason: str = Form(),
    image: UploadFile | None = File(default=None),
    consent: bool = Form(default=False),
    recognized_text: str = Form(default=""),
    suggested_family: str = Form(default=""),
    candidate_id: str = Form(default=""),
    similarity: float | None = Form(default=None),
):
    ratings = {"matched", "similar", "different"}
    failures = {"unreadable", "unindexed", "low_similarity", "no_match"}
    if reason not in ratings | failures:
        raise HTTPException(422, "평가 유형이 올바르지 않아요.")
    if reason in failures and not consent:
        raise HTTPException(422, "이미지와 분석 정보 저장에 동의해 주세요.")
    if reason in ratings and (len(candidate_id) != 64 or any(char not in "0123456789abcdef" for char in candidate_id)):
        raise HTTPException(422, "평가할 서체가 올바르지 않아요.")
    if similarity is not None and not 0 <= similarity <= 1:
        raise HTTPException(422, "유사도 값이 올바르지 않아요.")
    requested_family = suggested_family.strip() if reason == 'different' or reason in failures else ''
    if len(recognized_text) > 64 or len(requested_family) > 120:
        raise HTTPException(422, "입력한 정보가 너무 길어요.")
    raw = None
    extension = None
    if consent:
        if image is None:
            raise HTTPException(422, "저장할 이미지를 선택해 주세요.")
        raw = image.file.read(MAX_IMAGE_BYTES + 1)
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "이미지는 10 MB 이하여야 해요.")
        try:
            with Image.open(BytesIO(raw)) as decoded:
                if decoded.format not in ALLOWED:
                    raise HTTPException(415, "PNG, JPG, WebP 이미지를 선택해 주세요.")
                if decoded.width * decoded.height > MAX_IMAGE_PIXELS or getattr(decoded, "is_animated", False):
                    raise HTTPException(422, "정지 이미지 한 장을 선택해 주세요.")
                extension = ALLOWED[decoded.format]
                decoded.verify()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
            raise HTTPException(415, "이미지를 읽을 수 없어요.") from error

    root = Path(os.environ.get("KINGSEJONG_FEEDBACK_DIR", "/var/lib/jaro/search-feedback"))
    folder = root / datetime.now(timezone.utc).strftime("%Y/%m/%d")
    identifier = uuid4().hex
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        image_path = None
        if raw is not None:
            image_path = folder / f"{identifier}{extension}"
            with image_path.open("xb") as output:
                output.write(raw)
            os.chmod(image_path, 0o600)
        metadata = {
            "id": identifier,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "reason": reason,
            "recognized_text": recognized_text if consent else None,
            "suggested_family": requested_family,
            "candidate_id": candidate_id or None,
            "similarity": similarity,
            "consent": consent,
            "image_sha256": sha256(raw).hexdigest() if raw else None,
            "image_file": image_path.name if image_path else None,
        }
        with (folder / f"{identifier}.json").open("x", encoding="utf-8") as output:
            json.dump(metadata, output, ensure_ascii=False)
        os.chmod(folder / f"{identifier}.json", 0o600)
    except OSError as error:
        if 'image_path' in locals() and image_path is not None:
            image_path.unlink(missing_ok=True)
        raise HTTPException(503, "개선 사례를 저장할 수 없어요. 잠시 후 다시 시도해 주세요.") from error
    if requested_family:
        return {
            "id": identifier,
            "message": "서체 수집 요청이 접수됐어요. 공식 배포처와 이용 조건을 확인할게요.",
        }
    return {"id": identifier, "message": "개선 사례가 접수됐어요."}
