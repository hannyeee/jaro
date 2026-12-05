# 글꼴 검색 정확도 평가

Spark가 같은 원본 TTF·OTF에서 만든 검색 인덱스를 사용합니다. 평가 입력은 Chromium에서 원본 폰트를 직접 불러와 별도로 생성합니다. 밝은 배경 PNG, 어두운 배경 PNG, 작은 JPEG로 글자 크기와 저장 형식을 바꿉니다. 이미지에는 한글 한 글자와 단순한 배경이 들어 있습니다.

프로젝트 루트에서 실행합니다. 기본 데이터 폴더 `data`에 원본 폰트, `fonts/sources.csv`, 초기 Parquet이 필요합니다. YARN 배치 결과를 평가하려면 해당 파일을 같은 구조로 로컬에 복사합니다. [초기 인덱스 준비](./batch-indexing.md)

```powershell
python -m pip install -r evaluation/requirements.txt
python -m playwright install chromium
python -m evaluation.font_search_accuracy --output data/evaluation/glyph50
```

PC에 설치된 Chrome을 쓰려면 `--chrome <chrome.exe 경로>`를 지정합니다. 기본 데이터 경로는 `data`이며 다른 데이터는 `--data`로 지정합니다. 실행마다 새 출력 경로를 사용합니다.

평가는 서비스와 같은 이미지 전처리와 후보 정렬 순서인 획 겹침 유사도, 평균제곱거리, SHA-256을 적용합니다. 가족별로 후보 하나를 남기고, 각 음절과 이미지 조건의 첫 유효 샘플에서 서비스 검색 함수와 평가기의 후보 순서가 일치하는지 확인합니다.

- **가족 Top-1·Top-3**는 정답 서체 가족이 1위 또는 상위 3개에 있는 비율입니다.
- **굵기 Top-1·Top-3**는 같은 후보 안에서 정답 가족과 CSV에 기록된 스타일이 모두 일치하는 비율입니다.
- 색인에 정답 폰트와 글자 조합이 있는 경우를 평가합니다. 브라우저 렌더링이나 이미지 전처리가 실패한 경우도 해당 조합의 오답으로 포함하며 상태를 기록합니다.
- `summary.json`은 전체와 여러 스타일을 가진 가족만의 결과를 기록합니다. `by-family.csv`, `by-family-style.csv`, `by-style.csv`, `by-glyph.csv`, `by-profile.csv`는 그룹별 결과입니다. `predictions.csv`와 `captures/`에서 개별 사례를 확인할 수 있습니다.

세 이미지 조건은 기준선 검증용입니다. 실제 서비스에서 받는 사진, 복잡한 배경, 또는 등록되지 않은 서체의 성능을 측정하려면 별도의 정답 데이터가 필요합니다.

2026년 12월 4일 기준선은 폰트 118개, 가족 101개, 음절 34개의 캡처 12,036건에서 가족 Top-1 72.75%, Top-3 80.47%였습니다. 작은 JPEG에서 가족 Top-1은 28.04%, Top-3는 41.48%였습니다.
