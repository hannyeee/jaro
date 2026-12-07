# 글자로 (Jaro)

한글 이미지에서 글자를 읽고 등록된 글꼴의 모양과 비교해, 이름을 모르는 서체를 찾는 웹 서비스입니다. 이 README는 애플리케이션 구조뿐 아니라 원본 수집, 품질 확인, 색인 배포, 검색 평가와 운영 점검까지 데이터 흐름 순서로 설명합니다.

## 1. 프로젝트 개요

| 항목 | 내용 |
| --- | --- |
| 목적 | 한글 이미지에서 닮은 서체 가족을 검색하고 후보별 미리보기와 공식 배포처를 제공합니다. |
| 개발 기간 | 2026년 12월 4일~6일 |
| 검색 범위 | 공통 52자 특징 색인, 요청당 최대 16자 비교, 상위 3개 서체 가족 반환 |
| 처리 구성 | Vue·FastAPI, Spark Connect, Hadoop HDFS·YARN |
| 운영 구성 기준 | 2026년 12월 5~6일 배포 문서 및 평가 기록 |

## 2. 해결하려는 문제

이미지에서 마음에 드는 글꼴을 발견해도 이름이 기억나지 않거나 획 모양을 말로 설명하기 어려울 수 있습니다. 사용자는 이미지를 올리거나 글자를 직접 입력해 후보 서체 가족을 확인할 수 있습니다.

## 3. 주요 기능

| 기능 | 동작 |
| --- | --- |
| 이미지 OCR | 브라우저의 Tesseract.js가 한글을 읽고 글자 영역을 분리합니다. 겹친 글자 영역도 보정합니다. |
| 여러 글자 검색 | 색인된 공통 52자 중 비교 가능한 글자를 최대 16자까지 검색합니다. |
| 서체 후보 | 가족별 가장 가까운 스타일을 골라 최대 3개 가족을 표시합니다. |
| 결과 확인 | 후보별 글자 모양 미리보기, 모양 유사도, 공식 배포처 링크를 제공합니다. |
| 직접 입력 | OCR 결과가 맞지 않으면 이미지의 한글을 직접 입력해 검색할 수 있습니다. |
| 결과 피드백 | 일치·유사·불일치 평가와 선택적 이미지 제공을 지원합니다. 이미지 저장은 별도 동의가 필요합니다. |

## 4. 시스템 아키텍처

배포 문서에 기록된 운영 구성은 4대 VM입니다. 아래 그림은 각 컴퓨터에 배치된 프로그램과 서버 간 주요 연결을 나타냅니다.

![Jaro 운영 시스템 아키텍처: service01, master01, worker01, worker02의 네 서버와 설치 프로그램 및 데이터 흐름](docs/assets/jaro-system-architecture.svg)

실제 서버 네 대를 각각 그리고 서버별 IP와 역할을 표시했습니다. 제품 로고 아트워크는 [Simple Icons](https://github.com/simple-icons/simple-icons)의 [CC0 라이선스](https://github.com/simple-icons/simple-icons/blob/develop/LICENSE.md)를 따릅니다. 제품명과 상표는 각 권리자에게 있습니다.

| 서버 | CPU / 메모리 / 디스크 | 설치·실행 구성요소 | 책임 |
| --- | --- | --- | --- |
| service01 · 192.168.0.182 | 1 vCPU / 2 GiB / 30 GiB | Nginx, Vue 빌드, FastAPI, SSH 터널, 목록 동기화 timer | 웹 진입점과 API, Spark Connect 연결, 검색 카탈로그 제공 |
| master01 · 192.168.0.183 | 2 vCPU / 4 GiB / 30 GiB | Hadoop HDFS NameNode, YARN ResourceManager, Samba, Spark Connect, 수집·색인 서비스 | 등록 수신, HDFS 네임스페이스 관리, 작업 제출과 스트리밍 관리 |
| worker01 · 192.168.0.184 | 4 vCPU / 6 GiB / 40 GiB | HDFS DataNode, YARN NodeManager, Spark Executor 실행 환경 | HDFS 블록 저장과 YARN 작업 실행 |
| worker02 · 192.168.0.185 | 4 vCPU / 6 GiB / 40 GiB | HDFS DataNode, YARN NodeManager, Spark Executor 실행 환경 | HDFS 블록 저장과 YARN 작업 실행 |

서버 사양과 프로그램은 배포 문서에 기록된 값입니다. 검색 요청을 처리하는 Spark Connect는 master01에서 local[2]로 실행됩니다. 초기·증분 색인 작업은 YARN에 제출되며, YARN ResourceManager가 worker의 NodeManager에 Executor를 배정합니다. 별도 Spark Standalone Master/Worker 데몬은 배포 구성에 없습니다. HDFS 복제 계수 2는 설정값이며, 개별 파일의 실제 블록 위치는 파일별로 확인해야 합니다. [서버 구성과 배포](docs/server-deployment.md)

## 5. 데이터 수집과 색인

### 파이프라인

| 단계 | 실행 위치·주기 | 입력 → 출력 | 처리 및 공개 조건 |
| --- | --- | --- | --- |
| 운영 폰트 수집 | master01 · 매일 04:15 KST 예약 | 공식 배포처 → Samba 공유 | 이름·제작사·라이선스를 확인합니다. 네이버 수집 작업은 최대 20개 검색 페이지를 확인하고 하루 최대 1개 신규 폰트를 등록하도록 구성돼 있습니다. |
| 후보 스테이징 | master01 · 매일 06:00 KST 예약 설정 | 승인된 후보 목록 → /srv/jaro/raw-staging | 하루 최대 20파일을 별도 보관합니다. 검토 전에는 운영 HDFS와 검색 색인에 자동 반영하지 않습니다. |
| 등록·HDFS 수신 | Samba → master01 · 5분 timer | 폰트·목록·라이선스·등록 JSON → HDFS 원본과 등록 이벤트 | 파일과 목록을 저장한 뒤 등록 JSON을 마지막에 발행합니다. 폰트 SHA-256을 식별자로 사용합니다. |
| 증분 색인 | master01 · Structured Streaming 15초 감시 | HDFS 등록 이벤트 → YARN worker → 증분 Parquet | 폰트에 실제 포함된 공통 52자를 32×32 특징으로 만들고 완료 여부를 기록합니다. |
| 초기 전체 색인 | master01에서 수동 Spark 배치 제출 | HDFS 원본·목록 → 초기 Parquet | 신규 폰트 스트리밍과 별도 작업입니다. 새 출력 경로에서 만든 뒤 결과를 확인하고 서비스 설정에 반영합니다. |
| 검색 목록 동기화 | service01 · 1분 timer | 완료 메타데이터 → 로컬 sources.csv | 색인 완료 자료만 API가 참조하는 이름·스타일·배포처 목록에 반영합니다. |

예약이 설치돼 있다는 사실과 정기 실행이 성공했다는 사실은 구분합니다. 2026년 12월 6일 기준 배포 기록에서는 스테이징 예약의 정기 성공을 확인하지 못했습니다. 운영 수집의 최신 실행 로그와 실제 신규 등록 수도 배포 전 점검이 필요합니다.

### 데이터 계약과 HDFS 경로

색인의 한 행은 폰트 파일과 한글 음절의 조합입니다. 원본 파일의 SHA-256을 카탈로그와 색인에서 함께 사용해 이름이 같거나 스타일이 다른 폰트를 구분합니다.

| 데이터 | 단위·주요 필드 | 경로 |
| --- | --- | --- |
| 폰트 목록 | 폰트 파일별 family, style, SHA-256, 상대 경로, 출처·라이선스 메타데이터 | HDFS <code>/jaro/fonts/sources.csv</code> |
| 폰트 원본 | SHA-256별 TTF 또는 OTF | HDFS <code>/jaro/fonts/collected/&lt;SHA-256&gt;/font.ttf</code> 또는 <code>font.otf</code> |
| 등록 이벤트 | SHA-256별 등록 JSON | HDFS <code>/jaro/fonts/registrations/&lt;SHA-256&gt;.json</code> |
| 초기 특징 색인 | <code>font_id</code>, <code>glyph</code>, <code>feature</code>, <code>feature_version</code> | HDFS <code>/jaro/index/initial-20261206-glyph52/</code> |
| 증분 특징 색인 | 신규 <code>font_id</code>·<code>glyph</code> 행과 처리 결과 | HDFS <code>/jaro/index/updates/&lt;SHA-256&gt;/</code> |
| 스트리밍 체크포인트 | Structured Streaming 진행 상태 | HDFS <code>/jaro/index/checkpoint/</code> |
| 검색 카탈로그 | 완료된 폰트의 API 조회용 목록 | service01 <code>/opt/jaro/data/fonts/sources.csv</code> |

현재 특징 버전은 <code>gray32-v1</code>입니다. 32×32 회색조 픽셀 1,024개를 0~1 범위의 배열로 저장하며, 공통 음절 목록은 [batch/common_glyphs.txt](batch/common_glyphs.txt)에서 관리합니다. 목록에는 52자가 있으며 손과 씨를 포함합니다. 폰트에서 지원하지 않는 음절은 색인에서 건너뜁니다.

### 데이터 품질과 중복 처리

- 원본 SHA-256을 등록 키로 사용해 중복 등록을 건너뜁니다. 색인기가 원본을 읽을 때에도 등록된 해시와 파일 내용을 확인합니다.
- 폰트 이름·제작사·공식 배포처·라이선스를 수집 목록에 기록합니다. 후보 발견 사이트와 실제 파일 배포처는 구분합니다.
- 증분 색인은 이미 완료한 폰트·음절 조합을 다시 쓰지 않습니다. 출력 완료 여부와 처리 결과를 기록한 뒤 검색 목록에 공개합니다.
- 미검토 스테이징 데이터는 운영 수신 경로와 분리합니다.
- HDFS 복제 계수 2는 기본 설정으로 확인된 값입니다. 이 README는 파일별 블록 분포나 복제 상태를 실측했다고 주장하지 않습니다.

[수집 절차](docs/font-collection.md) · [초기·증분 색인 절차](docs/batch-indexing.md)

## 6. 데이터 현황과 검색 평가

### 데이터 스냅샷

2026년 12월 7일 KST 기준 운영 검색 카탈로그에는 **폰트 파일 203개 · 서체 가족 127개**가 있습니다. 눈누 추가 승인에서 새로 등록한 51파일은 모두 HDFS 증분 색인과 운영 검색 카탈로그에서 확인했습니다.

2026년 12월 7일 KST 기준 RAW에는 TTF·OTF 원본 77파일이 있습니다. 눈누 상세 페이지 1,132개를 모두 수집했고, 그중 제작사 공식 다운로드와 라이선스를 확인한 12페이지를 추가 승인했습니다. 나머지 1,120페이지는 공식 출처와 라이선스 검토 대기입니다.

아래 표는 2026년 12월 6일 KST 수집 및 운영 비교 기록입니다.

| 범위 | 수치 | 해석 |
| --- | ---: | --- |
| 운영 검색 카탈로그 | 131개 폰트 파일 · 111개 서체 가족 | service01의 sources.csv에서 확인한 고유 파일과 가족 수 |
| 스테이징 저장 원본 | TTF·OTF 24파일 | master01의 <code>raw-staging/collected/</code> 실측 |
| 스테이징 목록 | 24행 | <code>raw-staging/sources.csv</code>의 헤더 제외 행 수 |
| 눈누 사이트맵 | 1,245페이지 | 후보 상세 페이지 수이며 저장된 폰트 수가 아닙니다. |
| 운영 목록과 매칭된 페이지 | 106페이지 | inventory 결과의 production 수 |
| 운영 목록 미매칭 후보 | 1,139페이지 | <code>noonnu-unmatched.csv</code>의 행 수 |
| 스테이징 후보 페이지 | 5페이지 | 후보 페이지 분류값이며 저장된 폰트 수가 아닙니다. |
| 추가 검토 필요 | 1,134페이지 | inventory 결과의 <code>review_required</code> 수 |

스테이징 원본 24파일 중 6개는 기존 운영 등록과 SHA-256이 같았고, 나머지 18개는 이후 운영에 등록했습니다. 눈누 후보 페이지 집계는 [2026년 12월 6일 배포 기록](https://github.com/hannyeee/jaro/blob/f14e0deaf14a341246a15fb45c72206db941b032/docs/server-deployment.md#마스터-일일-폰트-수집)에 남아 있습니다.

52자 전환 때 초기 색인을 새 경로에 생성하고, 기존 증분 색인 121개에는 누락된 손·씨 행을 보충했습니다. 12월 5일 등록 흐름 검증 기록의 50자 결과는 전환 전 확인이며 현재 52자 범위의 완료 증거로 해석하지 않습니다.

### 정확도 평가

12월 4일의 34자 기준선과 12월 6일의 52자 평가는 폰트·가족 수와 음절 범위가 다릅니다. 아래 수치를 직접적인 개선율로 비교하지 않습니다.

| 평가 기록 | 폰트 / 가족 | 음절 | 캡처 수 | 가족 Top-1 | 가족 Top-3 | 작은 JPEG Top-1 / Top-3 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2026-12-04 기준선 | 118 / 101 | 34 | 12,036 | 72.75% | 80.47% | 28.04% / 41.48% |
| 2026-12-06 평가 | 131 / 111 | 52 | 20,436 | 73.73% | 83.47% | 34.00% / 50.73% |

12월 6일 평가의 전체 굵기 Top-1은 71.10%, Top-3는 78.06%였습니다. 밝은 PNG·어두운 PNG·작은 JPEG 조건별 6,812건을 생성해 평가했습니다. 렌더링·전처리 실패는 0건이었고 52자×3개 이미지 조건의 156개 확인 지점에서 평가기와 검색 함수의 후보 순서가 일치했습니다.

이 평가는 원본 폰트로 만든 단일 글자·단순 배경 이미지의 색인 순위 평가입니다. 실제 사진 OCR 누락률, 여러 줄 이미지 검색, 미등록 서체 오판율은 측정하지 않았습니다. 실제 서비스 데이터와 같은 조건으로 비교하려면 라벨이 있는 사진·복수 줄·미등록 서체 검증 세트가 필요합니다. [평가 조건과 결과](docs/font-search-evaluation.md)

## 7. 사용자 검색과 점수

### 요청 흐름

1. 브라우저에서 이미지를 OCR 처리하고 글자 영역을 분리합니다. 색인 대상 52자 가운데 비교 가능한 글자를 최대 16개 선택합니다.
2. Vue가 단일 검색은 <code>/api/search</code>, 여러 글자 검색은 <code>/api/search/multi</code>로 FastAPI에 보냅니다.
3. FastAPI가 이미지를 색인 특징과 같은 크기로 정규화하고, Spark Connect 또는 로컬 Parquet에서 같은 음절의 특징을 읽습니다.
4. API가 서체별 특징을 비교하고 SHA-256으로 카탈로그의 가족명·스타일·배포처를 연결합니다.
5. 가족별 대표 스타일을 남겨 최대 3개 후보를 반환합니다. Vue는 미리보기와 공식 배포처 링크를 보여줍니다.

### 점수 해석

모양 유사도는 두 32×32 특징 배열의 픽셀별 작은 값의 합을 큰 값의 합으로 나눈 획 겹침 점수입니다. 값이 클수록 모양이 더 많이 겹칩니다. 여러 글자를 검색하면 글자별 유사도를 평균 내며, 특정 폰트에 없는 검색 음절은 그 폰트 점수에 0으로 반영합니다. 유사도가 같으면 평균제곱거리 <code>distance</code>가 작은 후보가 앞섭니다.

화면의 유사도 백분율은 **확률이나 정답 신뢰도**가 아니라 픽셀 모양 겹침을 표시한 값입니다. 현재 35% 기준은 약한 결과에 피드백 안내를 표시하는 UI 기준입니다. 미등록 서체를 판정해 후보를 자동 보류하는 운영 임계값으로 검증되거나 적용된 값은 아닙니다. [검색 API와 피드백 저장](docs/local-font-search.md) · [피드백 수집과 보관](docs/search-feedback.md)

## 8. 로컬 실행과 운영 점검

### 요구사항과 데이터 준비

| 구성 | 요구사항 |
| --- | --- |
| Python API | 프로젝트 의존성 설치 가능 환경 |
| Vue 개발 서버 | Node.js <code>^20.19.0 || &gt;=22.12.0</code> |
| 로컬 Spark 색인 생성 | Python 3.10 이상, Java 17 이상, PySpark 4.1 계열 |
| 검색 데이터 | 초기 Parquet, 같은 SHA-256을 가진 <code>fonts/sources.csv</code>, 선택적인 <code>index/updates</code> |

검색 데이터는 프로젝트 루트의 <code>data/index/initial</code>, <code>data/fonts/sources.csv</code>, 선택적인 <code>data/index/updates</code> 경로에 준비합니다. 데이터 준비와 초기 색인은 [배치 색인 문서](docs/batch-indexing.md)를 따릅니다.

### API와 웹 실행

프로젝트 루트에서 FastAPI를 실행합니다.

~~~powershell
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
~~~

별도 터미널에서 Vue를 실행합니다.

~~~powershell
cd frontend
npm ci
npm run dev
~~~

Vite 개발 서버가 <code>/api/</code> 요청을 로컬 FastAPI로 전달합니다. API 요청의 예시는 다음과 같습니다.

~~~powershell
curl.exe -F "image=@C:\경로\한.png" --form-string "glyph=한" http://127.0.0.1:8000/api/search
~~~

로컬 환경에는 검색용 초기 색인과 대응하는 폰트 목록이 필요합니다. 색인이 없으면 API를 실행해도 결과를 검색할 수 없습니다. [로컬 검색 실행·API 상세](docs/local-font-search.md)

### 배포 후 점검

운영 반영 시 서비스 프로세스가 active인지, 예약 타이머가 등록됐는지, YARN 노드가 응답하는지, HDFS에 <code>sources.csv</code>와 색인 <code>_SUCCESS</code>가 있는지, 브라우저 이미지 요청이 기대한 <code>font_id</code>를 반환하는지 각각 확인합니다. 예약 설정만으로 수집 성공을 판단하지 않습니다. 명령과 로그 위치는 [운영 배포·점검 절차](docs/server-deployment.md)를 참고합니다.

## 9. 저장소 구성

| 경로 | 책임 |
| --- | --- |
| frontend/ | Vue 웹 화면, 브라우저 OCR, 글자 영역 분리와 후보 표시 |
| backend/ | FastAPI, 이미지 특징 추출, 로컬·Spark Connect 색인 조회, 점수 계산, 피드백 API |
| crawl/ | 공식 배포처와 라이선스 확인, 폰트 수집, 후보 목록과 상태 관리 |
| batch/ | 공통 글자 목록, 특징 생성, 초기 배치와 증분 스트리밍 색인 |
| deploy/ | Samba 등록 수신, HDFS 반영, 카탈로그 동기화, systemd·배포 설정 |
| evaluation/ | 단일 글자·페이지 평가, 보정·검증 분할, 순위·보류 기준 분석 |
| docs/ | 설치·수집·배포·색인·검색·평가 운영 문서 |

## 10. 한계와 다음 작업

- 공식 배포처와 라이선스를 확인한 폰트 데이터를 지속해서 확장합니다.
- 실제 사진과 여러 줄 이미지를 모아 OCR 누락률, 가족 Top-1·Top-3, 글자·줄 지지도와 입력 유형별 오류를 측정합니다.
- 미등록 서체 정답 세트를 별도로 만들고, 기준 조정용 데이터와 최종 검증용 데이터를 분리해 오판율과 등록 서체 순위 유지율을 보고합니다.
- 현재 API에 미등록 서체 자동 보류 정책은 없습니다. 오프라인 평가 코드는 보정·검증 분할을 지원하지만, 운영 적용 전 별도 검증 결과와 승인 절차가 필요합니다.
- 52자 평가를 고정된 폰트·이미지·음절 집합으로 다시 실행해 34자 과거 기준선과 비교 가능한 결과를 만듭니다.
- 04:15 운영 수집과 06:00 스테이징 예약의 최근 실행 로그, 실제 신규 등록 수, HDFS 반영 및 검색 목록 반영을 대조합니다.
- 사용자 피드백 이미지의 보관 기간·검토·삭제 절차를 정합니다. 현재 문서에는 자동 만료·삭제 작업이 기록돼 있지 않습니다.

## 11. 관련 문서

- [서버 구성과 배포·운영 점검](docs/server-deployment.md)
- [Spark 초기 색인과 신규 서체 스트리밍](docs/batch-indexing.md)
- [공식 폰트 수집·라이선스·스테이징](docs/font-collection.md)
- [로컬 실행과 검색 API](docs/local-font-search.md)
- [검색 정확도 평가](docs/font-search-evaluation.md)
- [검색 실패 피드백과 보관](docs/search-feedback.md)
- [공통 52자 목록](batch/common_glyphs.txt)
