# 로컬 글꼴 검색

프로젝트 루트에서 초기 Parquet과 해당 서체 목록을 준비합니다. 기본 위치는 `data/index/initial`과 `data/fonts/sources.csv`입니다. 스트리밍 결과가 있으면 완료된 증분이 있는 `data/index/updates`도 조회합니다. YARN 배치 결과를 사용하려면 Parquet과 해당 CSV를 같은 구조로 복사합니다. [인덱스 준비](./batch-indexing.md) · [VMware 배포 경로](./server-deployment.md#프로젝트-코드와-폰트-배포)

```powershell
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

별도 터미널에서 Vue를 실행합니다.

```powershell
cd frontend
npm ci
npm run dev
```

Vite가 출력한 주소에서 배경이 단순한 한글 한 글자 캡처를 올리고, 이미지 속 글자를 입력한 뒤 **글꼴 검색**을 누릅니다. Vite는 `/api/` 요청을 로컬 FastAPI의 `127.0.0.1:8000`으로 전달합니다. 기본 배치는 음절 34개를 색인하고, 검색은 닮은 서체 가족을 최대 3개 표시합니다. [기본 음절 목록](../batch/common_glyphs.txt)

## API

`POST /api/search`에 `multipart/form-data`로 `image` 파일과 `glyph` 값을 전달합니다. `glyph`에 인덱스에 포함된 한글 음절 한 글자를 전달합니다. API에서 생략할 때의 기본값은 `가`입니다. PNG, JPG, WebP 단일 이미지를 받으며 최대 10 MiB, 2,500만 픽셀까지 지원합니다.

응답은 `glyph`와 `candidates`입니다. 후보는 `font_id`, `family`, `style`, `rank`, `distance`, `preview_url`, `source_url`을 포함합니다. `distance`는 32×32 픽셀의 평균제곱거리이며 작을수록 가깝습니다. `preview_url`은 후보 벡터에서 만든 PNG 데이터 URL이고 `source_url`은 서체의 공식 배포처입니다.

| HTTP 응답 | 의미 |
|---|---|
| 200 | 서체 가족별로 가장 가까운 굵기를 선택한 후보 목록 |
| 413 | 파일 크기 또는 이미지 픽셀 수 초과 |
| 415 | 지원 이미지 형식이 아님 |
| 422 | 잘못된 입력, 글자 영역을 찾을 수 없는 이미지 또는 지원하지 않는 글자 |
| 503 | 로컬 인덱스나 수집 목록을 읽을 수 없음 |

```powershell
curl.exe -F "image=@C:\경로\한.png" --form-string "glyph=한" http://127.0.0.1:8000/api/search
```
