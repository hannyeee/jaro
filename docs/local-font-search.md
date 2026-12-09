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

## Kafka와 SQLite로 비동기 검색

먼저 기존 Parquet·CSV 또는 Spark Connect를 준비합니다. Kafka 브로커에 `jaro.image-uploaded.v1` 토픽을 생성하고, 브로커가 클라이언트에 알려주는 주소에 API·발행기·워커가 접근할 수 있는지 확인합니다. 브로커가 한 대인 개발 환경에서는 파티션과 복제 계수를 각각 1로 시작할 수 있습니다.

아래 명령을 프로젝트 루트의 PowerShell 세 창에서 각각 실행합니다. 세 창 모두 같은 Python 환경을 쓰며, 환경 변수도 각각 설정합니다. 브로커가 다른 호스트에 있으면 `127.0.0.1:9092`를 그 주소로 바꿉니다.

```powershell
python -m pip install -r requirements.txt
$env:JARO_KAFKA_BOOTSTRAP_SERVERS = '127.0.0.1:9092'
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

```powershell
$env:JARO_KAFKA_BOOTSTRAP_SERVERS = '127.0.0.1:9092'
python -m backend.search.job_runner publisher
```

```powershell
$env:JARO_KAFKA_BOOTSTRAP_SERVERS = '127.0.0.1:9092'
python -m backend.search.job_runner worker
```

PyCharm의 **Database → New → Data Source → SQLite**에서 프로젝트의 `data/search-jobs/jobs.sqlite`를 선택합니다. 앱·발행기·워커 중 하나가 저장소를 처음 열 때 DB와 테이블을 생성합니다. `search_jobs`에는 작업 상태, 후보 결과, 오류가 있고 `search_outbox`에는 Kafka 발행 대기와 발행 시각이 있습니다. 업로드는 같은 디렉터리의 `images/`에 임시 파일로 저장하고 검색 성공이나 실패 시 삭제합니다. 발행기는 완료 후 24시간이 지난 작업과 발행 기록을 정리합니다.

배포에서는 API·발행기·워커에 같은 `JARO_KAFKA_BOOTSTRAP_SERVERS`와 `JARO_SEARCH_JOB_DIR`을 설정합니다. `service-01` (`192.168.0.190`)은 Kafka 주소 `192.168.0.181:9092`와 작업 디렉터리 `/var/lib/jaro/search-jobs`를 사용합니다. 세 프로세스를 같은 서비스 계정으로 실행하고 동일한 검색 색인과 카탈로그를 참조하도록 구성합니다. [서버의 Kafka 연결과 색인 이전 상태](./server-deployment.md#서비스-실행과-kafka-연결)

| 요청 | 응답 |
|---|---|
| `POST /api/search/jobs` | 동기 단일 검색과 같은 폼을 받습니다. `202`와 `job_id`, `status: queued`를 반환합니다. |
| `POST /api/search/jobs/multi` | 동기 다중 검색과 같은 폼과 제한을 적용합니다. `202`와 `job_id`, `status: queued`를 반환합니다. |
| `GET /api/search/jobs/{job_id}` | `queued`, `processing`, `succeeded`, `failed` 상태를 반환합니다. 성공에는 동기 검색 형식의 `result`, 실패에는 `error.code`, `error.message`, `error.status_code`가 포함됩니다. 만료됐거나 존재하지 않는 작업에는 `404`를 반환합니다. |

업로드 크기와 폼 오류는 접수할 때 반환합니다. 글자 특징 추출이나 색인 조회 오류는 작업 조회 응답에서 확인할 수 있습니다. 페이지는 상태를 1초마다 조회합니다. Kafka 주소를 설정하지 않은 환경에서는 기존 동기 검색을 사용합니다. [FastAPI OpenAPI](http://127.0.0.1:8000/docs)

```powershell
$jaroJob = curl.exe -fsS -F "image=@frontend/src/assets/sample-maple-saemmul-ga.png" http://127.0.0.1:8000/api/search/jobs | ConvertFrom-Json
curl.exe -fsS "http://127.0.0.1:8000/api/search/jobs/$($jaroJob.job_id)"
```

로컬 Kafka 테스트 브로커와 샘플 Parquet으로 API 및 작업 재전달을 검증할 수 있습니다.

```powershell
python -m pip install httpx
python -m unittest backend.test_search_jobs -v
```
