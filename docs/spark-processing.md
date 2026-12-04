# Spark 배치, 스트리밍, 이미지 검색

| 단계 | 실행 방식 |
|---|---|
| 눈누 조회와 Samba 저장 | Python 크롤러를 하루 한 번 실행합니다. HTTP 요청 간격, 라이선스 검증, ZIP 해제, 재시도 상태는 수집기가 담당합니다. |
| Samba에서 HDFS 원본 저장 | 수신 작업이 폰트와 등록 JSON을 검증하고 해시별 경로에 원본을 저장합니다. 스트리밍 입력으로 넘길 때는 HDFS 원본 저장이 끝난 뒤 등록 이벤트를 별도 HDFS 디렉터리에 발행합니다. |
| 기존 전체 폰트 색인 | Spark 배치가 확정된 목록 전체를 읽어 초기 Parquet를 만듭니다. 전체 재색인과 특징 버전 변경에도 같은 배치를 사용합니다. |
| 신규 폰트 색인 | `kingsejong-font-stream`이 HDFS 등록 파일을 15초 주기로 읽습니다. `foreachBatch`에서 SHA-256으로 원본을 확인하고 표준화해 증분 Parquet를 공개합니다. |
| 서체 정보 저장 | 서체명, 스타일, 배포처, 원본 해시를 색인과 함께 연결합니다. 운영 서버에서는 서체 목록 동기화가 별도로 실행됩니다. |
| 사용자 이미지 검색 | FastAPI가 이미지 특징을 만들고 Spark Connect를 통해 HDFS의 초기·증분 Parquet를 조회합니다. API가 유사도를 계산해 응답합니다. |
| 정확도 측정 | 정답이 있는 이미지 묶음을 배치로 평가해 Top-1·Top-3 정확도를 구합니다. 사용자 피드백이 쌓이면 검색 운영 지표를 집계하는 스트림을 추가할 수 있습니다. |

## HDFS 증분 스트리밍

1. Samba 수신기가 5분마다 HDFS의 해시별 경로에 원본을 저장합니다. 원본과 메타데이터가 준비되면 같은 HDFS에서 임시 파일을 `/kingsejong/fonts/stream-registrations/<SHA-256>.json`으로 이동해 완성된 등록 JSON만 보이게 합니다.
2. Structured Streaming은 신규 등록 JSON을 읽습니다. 마이크로배치에서 초기 인덱스와 이미 완료된 증분의 해시를 제외하고 기존 글자 렌더링과 32×32 정규화 코드를 재사용합니다.
3. 해시별 임시 디렉터리에 Parquet를 쓰고 성공 마커를 확인한 뒤 최종 공개 디렉터리로 이동합니다. HDFS 체크포인트와 해시별 출력 경로를 사용해 재시작 시 같은 입력을 안전하게 재처리합니다.
4. Samba cron은 원본 저장과 등록 발행까지 담당합니다. 스트림은 증분 Parquet가 공개된 뒤 서비스 동기화용 메타데이터를 공개합니다.

`batch/stream_index.py`는 로컬용입니다. 운영에서는 `deploy/ingest_font_registrations.py`가 기존 수신 cron의 `ingest.py`로 실행되고, `batch/stream_hdfs_fonts.py`는 YARN에서 계속 실행합니다. 체크포인트는 HDFS의 `/kingsejong/index/font-stream-checkpoint-v1`에 저장합니다.

## 검색 API 환경 변수

- `KINGSEJONG_SPARK_CONNECT`는 Spark Connect 주소입니다. 운영 서버에서는 인증된 SSH 포트 포워딩을 통해 루프백 주소로 접근합니다.
- `KINGSEJONG_HDFS_INITIAL`은 초기 Parquet 디렉터리의 HDFS URI입니다.
- `KINGSEJONG_HDFS_UPDATES`는 공개 증분 디렉터리의 상위 HDFS URI입니다. 증분이 준비되기 전에는 생략할 수 있습니다.
- Connect 사용 환경에 `requirements-connect.txt`를 설치합니다. 로컬 개발에서는 Spark Connect 환경 변수를 생략하면 로컬 Parquet를 조회합니다.
