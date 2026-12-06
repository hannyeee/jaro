# 페이지 단위 서체 검색 평가

브라우저가 자른 글자와 정답 위치에서 자른 글자를 고정해 같은 입력으로 순위를 비교합니다. 평가 이미지와 색인 사본은 로컬 `data/evaluation/`에 둡니다.

## 평가 입력 고정

프로젝트 루트에서 평가 의존성을 설치하고 별도 터미널에서 프론트엔드의 `npm run dev`를 실행합니다.

```powershell
python -m pip install -r evaluation/requirements.txt
python -m evaluation.page_accuracy freeze --root data --suite data/evaluation/page-v1 --chrome "C:/Program Files/Google/Chrome/Application/chrome.exe" --font <카탈로그-SHA256>
```

`--font`를 반복하면 정답 서체가 정해진 책 본문형, 포스터형, 화면형 이미지를 서체마다 생성합니다. `--calibrate <SHA256>`로 지정한 가족의 이미지는 기준 보정에 쓰고 나머지는 검증에 둡니다. 실제 캡처도 `--pages <JSON>`으로 추가합니다. 각 행에는 `image`, `font_id`, `profile`(book/poster/screen), `fold`(calibration/holdout)를 넣습니다. 글자 위치를 확인했다면 `oracle`에 `glyph`와 `box`(왼쪽, 위, 오른쪽, 아래)를 기록합니다.

## 같은 입력에서 비교

```powershell
python -m evaluation.page_accuracy score --suite data/evaluation/page-v1 --baseline data --expanded data/evaluation/page-candidate-v1 --output data/evaluation/page-v1/report.json
```

- 색인 경로는 각각 `fonts/sources.csv`, `index/initial/`, 필요하면 `index/updates/`가 있는 별도 디렉터리입니다. 확장 색인은 기존 색인 사본에 검토된 새 폰트만 같은 특징 버전과 같은 음절 범위로 추가합니다.
- `--exclude-baseline`과 `--exclude-expanded`에 특정 가족을 지정하면 미등록 사례를 재현할 수 있습니다.
- 각 색인에서 평균과 중앙값 집계를 비교합니다. 미지원 글자는 비교 수에 포함하지 않고, 특정 서체에만 없는 글자는 그 서체 점수에 0으로 반영합니다.
- 보정 데이터에서만 최고 점수와 1·2위 점수차 기준을 고릅니다. 기준을 그대로 유지한 채 별도 검증 데이터와 확장 색인에 적용합니다.
- Top-1·Top-3는 전체 건수와 함께 해석하고, 정답 등록률과 미등록 결과를 받아들인 건수를 별도로 봅니다. 실제 캡처에 수동 글자 위치를 입력하지 않았다면 순위 오류와 OCR 오류를 구분할 수 없는 건을 따로 표시합니다.

## 글자별·줄별 지지도

기존 평가 세트에 OCR 줄 번호가 없다면 `annotate-lines`를 실행합니다. 원본과 잘라낸 글자 이미지의 SHA-256이 기존 기록과 일치하는지 확인한 뒤 줄 번호만 별도 파일에 기록합니다.

```powershell
python -m evaluation.page_accuracy annotate-lines --suite data/evaluation/page-v1 --chrome "C:/Program Files/Google/Chrome/Application/chrome.exe" --output data/evaluation/page-v1/ocr-lines.json
python -m evaluation.page_accuracy score --suite data/evaluation/page-v1 --lines data/evaluation/page-v1/ocr-lines.json --baseline data --output data/evaluation/page-v1/report-line-support.json
```

각 글자와 줄에서 최고 점수와 0.04 이내인 서체 가족을 지지 후보로 집계합니다. 새 실험 점수는 평균 유사도 70%, 글자 지지 비율 15%, 줄 지지 비율 15%를 합합니다. 페이지별 지지 수와 입력 유형별 Top-1·Top-3, 미등록 서체 오판을 보고서에 남깁니다. 수동 정답 영역을 추가할 때 줄 번호가 알려져 있으면 각 `oracle` 항목에 정수 `line`을 붙입니다.

## 상위 후보 고해상도 재비교

글자 표본은 기존의 최대 16개를 그대로 씁니다. 먼저 현재 32×32 색인으로 서체 가족을 정렬한 뒤, 상위 8가족의 대표 스타일만 원본 폰트에서 64×64로 다시 렌더링합니다. OCR 영역도 원본에서 같은 크기로 정규화하므로, 기존 32×32 벡터의 확대를 비교하지 않습니다. 원본 폰트의 SHA-256이 색인과 맞지 않으면 평가를 중단합니다.

```powershell
python -m evaluation.page_accuracy score --suite data/evaluation/page-v1 --baseline data --highres 64 --shortlist 8 --output data/evaluation/page-v1/report-highres64.json
```

실험은 로컬 Parquet을 읽기만 합니다. 운영 API와 Spark 색인은 기존 32×32 특징을 사용합니다. 미등록 서체 오판은 각 방식의 보정 데이터에서 선택한 보류 기준을 적용한 뒤 비교합니다.

### 큰 본문에만 고해상도 적용

위 명령에 `--selective-highres`를 추가합니다. 이미지 가로/세로 비율이 1.1 이하이고, OCR이 최소 4줄을 골랐으며 글자 영역 높이 중앙값이 32픽셀 이상일 때만 상위 후보를 64×64로 다시 비교합니다. 나머지 입력은 32×32 순위를 그대로 사용합니다. 평가용 책·화면·포스터 분류는 이 결정에 쓰지 않습니다. 보고서에는 실제 선택된 해상도, 줄 수, 글자 높이와 입력 유형별 적중·오판을 기록합니다. 기존 세트에는 `--lines`로 확인된 줄 번호를 넘기면 됩니다.

## 원본 수집과 색인 공개

원본 대량 수집은 검토된 공식 배포 URL 목록을 기준으로 `raw-staging`에 저장합니다. 제작사, 라이선스, 원본 해시를 함께 남기고, 운영 등록 폴더와는 별도로 보관합니다. 기존 수집기의 카탈로그와 상태 파일을 유지하면 다음 실행에서 중복을 건너뛰고 실패 항목을 이어 처리할 수 있습니다. 눈누는 허용된 상세·검색 페이지에서 후보를 찾는 데 쓰고, 파일은 배포처에서 받습니다.

매일 발견된 미보유 항목은 대기 목록에 모두 넣되, 다운로드는 배포처별 요청 간격과 남은 디스크 공간을 고려해 나누어 실행합니다. 후보를 검토한 뒤 별도 색인에서 결과를 평가하고, 통과한 묶음을 운영 등록 폴더로 옮깁니다.

마스터에 수집 코드와 함께 `stage-reviewed-fonts.sh`를 배치하면 `sh stage-reviewed-fonts.sh sources.body.json 25`로 검토 목록의 미보유 원본을 한 묶음씩 받습니다. 이 명령은 운영 HDFS 목록과 대조하고 Samba의 남은 용량을 확인합니다. 같은 목록을 다시 실행하면 다음 미보유 파일을 처리합니다. 신규 후보 발견 일정과 목록 갱신은 별도로 관리합니다.
