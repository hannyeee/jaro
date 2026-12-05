# 로컬 글꼴 검색

프로젝트 루트에서 `data/index/initial/`에 초기 Parquet을, `data/fonts/sources.csv`에 해당 서체 목록을 준비합니다. 완료된 로컬 증분이 있으면 `data/index/updates/`도 조회합니다. [인덱스 준비](./batch-indexing.md)

```powershell
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

별도 터미널에서 Vue를 실행합니다.

```powershell
cd frontend
npm ci
npm run dev
```

Vite가 출력한 주소에서 배경이 단순한 한글 캡처를 올리면 검색이 시작됩니다. 브라우저가 이미지에서 인덱스에 저장된 글자를 여러 개 찾으면 최대 16개를 함께 검색합니다. 글자를 지정해 다시 검색하려면 글자를 입력하고 **글꼴 검색**을 누릅니다. Vite는 `/api/` 요청을 로컬 FastAPI로 전달합니다. [검색에 사용하는 글자 목록](../batch/common_glyphs.txt)

**샘플로 체험하기**는 단풍샘물 Regular로 렌더링한 `가` PNG를 일반 이미지와 같은 경로로 검색합니다. 체험 결과를 확인하려면 로컬 색인에도 단풍샘물이 포함되어 있어야 합니다. [단풍샘물 원본 배포처](https://github.com/sawalk/MapleSaemmul)

## API

`POST /api/search`는 `multipart/form-data`로 `image` 파일과 선택적인 `glyph` 값을 받습니다. `glyph`를 지정하면 그 한글 음절을 검색합니다. 생략하면 가장 높은 순위를 받은 후보의 음절을 선택합니다. PNG, JPEG, WebP 정지 이미지 한 장을 받으며 최대 10 MiB, 2,500만 픽셀까지 지원합니다.

응답은 `glyph`와 `candidates`입니다. 후보는 `font_id`, `family`, `style`, `rank`, `similarity`, `distance`, `preview_url`, `source_url`을 포함합니다. `similarity`는 32×32 글자 마스크에서 각 픽셀의 작은 값들을 더한 뒤 큰 값들의 합으로 나눈 0~1 사이의 획 겹침 점수입니다. 이 값이 높은 후보를 우선하고, 점수가 같으면 기존 평균제곱거리인 `distance`가 작은 후보를 우선합니다. 화면은 `similarity`를 **모양 유사도 %**로 표시합니다. `preview_url`은 후보 벡터에서 만든 PNG 데이터 URL이고 `source_url`은 서체의 공식 배포처입니다.

| HTTP 응답 | 의미 |
|---|---|
| 200 | 서체 가족별로 가장 가까운 굵기를 선택한 후보 목록 |
| 413 | 파일 크기 또는 이미지 픽셀 수 초과 |
| 415 | 지원 이미지 형식이 아님 |
| 422 | 잘못된 입력, 글자 영역을 찾을 수 없는 이미지 또는 지원하지 않는 글자 |
| 503 | 로컬 인덱스나 수집 목록을 읽을 수 없음 |

`POST /api/search/multi`는 반복되는 `image`와 `glyph` 필드를 같은 순서로 받아 한 번에 최대 16쌍을 비교합니다. 이미지 합계 한도는 10 MiB입니다. 비교 가능한 모든 서체를 음절별로 채점한 뒤, 서체별로 평균 유사도를 구하고 최종 상위 세 가족을 반환합니다. 일부 음절이 폰트에 없으면 해당 음절은 0점으로 계산하고, 유사도가 같으면 비교할 수 있었던 음절의 평균 거리가 작은 서체를 우선합니다. 응답의 `compared_glyphs`는 실제 비교에 사용한 글자 수이며, 각 후보의 `compared_glyphs`는 그 후보의 색인에서 비교할 수 있었던 글자 수입니다.

```powershell
curl.exe -F "image=@C:\경로\한.png" --form-string "glyph=한" http://127.0.0.1:8000/api/search
```
