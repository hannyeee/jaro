# Spark 초기 서체 인덱스

크롤러의 `data/fonts/sources.csv`와 원본 TTF·OTF를 입력으로 사용합니다. 기본 글자 목록은 [자주 쓰는 음절 34개](common_glyphs.txt)입니다. 폰트에 해당 글자가 있는지 확인한 뒤 32×32 회색조 이미지로 정규화해 0~1 범위의 픽셀값 1,024개를 Parquet에 저장합니다.

## 로컬에서 실행

Python 3.10 이상과 Java 17 이상이 필요합니다. Java 실행 경로를 `PATH` 또는 `JAVA_HOME`에 설정하고 프로젝트 루트에서 실행합니다. Windows의 로컬 파일 시스템을 사용할 때는 Spark의 Hadoop 버전과 맞는 Windows 네이티브 라이브러리를 준비하고 HADOOP_HOME 및 PATH를 설정합니다.

```powershell
python -m pip install -r batch/requirements.txt
python batch/build_index.py --glyph 가 --limit 3 --output data/index/smoke-ga
python batch/build_index.py
```

두 번째 배치는 `data/index/initial`에 기본 글자 전체를 색인합니다. `--glyph 한`은 한 음절을, `--glyphs-file <파일>`은 공백이나 줄바꿈으로 구분한 UTF-8 음절 목록을 색인합니다. 기존 인덱스를 확장할 때는 새 폴더로 먼저 생성하고 기존 `initial`을 백업한 뒤 새 폴더를 `initial`로 바꿉니다. `--manifest`는 수집 CSV의 위치이고 `--fonts-root`는 CSV의 `file` 열에 있는 상대 경로의 기준 폴더입니다.

## YARN에서 실행

YARN의 Spark 버전과 맞는 PySpark를 사용하고 작업 노드의 Python 환경에 Pillow와 FreeType(freetype-py)를 설치합니다. 드라이버에서 읽을 CSV 경로와 작업 노드에서 읽을 HDFS 폰트 경로를 지정합니다.

```bash
spark-submit --master yarn --deploy-mode client batch/build_index.py \
  --manifest data/fonts/sources.csv \
  --fonts-root hdfs:///kingsejong/fonts \
  --output hdfs:///kingsejong/index/initial
```

## 출력 형식

| 필드 | 값 |
|---|---|
| `font_id` | 원본 폰트 파일의 SHA-256. 수집 CSV의 `sha256`으로 서체명과 스타일을 연결합니다. |
| `glyph` | 색인한 한글 음절 |
| `feature` | 32×32 행 우선 회색조 픽셀값. 배경은 0, 글자는 1에 가깝습니다. |
| `feature_version` | `gray32-v1` |

폰트에 글자가 없으면 해당 행을 건너뜁니다. 다운로드 파일의 해시가 목록과 다르거나 입력 파일을 읽지 못하면 작업을 실패로 처리합니다. 배치는 요청한 글자 수, 입력 폰트 수, 생성한 특징 행 수를 출력합니다. `glyph_features.py`의 `normalize_mask`는 검색 단계에서도 같은 형태의 글자 마스크를 정규화하는 데 사용할 수 있습니다.

## Spark 스트리밍으로 신규 서체 추가

초기 인덱스를 한 번 만든 뒤 같은 PC에서 스트리밍을 실행합니다. 로컬 Spark의 Java와 Python 설정은 위 실행 방법과 같습니다.

```powershell
python -m pip install -r batch/requirements.txt
python batch/stream_index.py
```

별도 터미널에서 검토한 공식 출처 목록을 크롤러에 전달합니다. 크롤러가 폰트, 라이선스, `sources.csv`를 저장하면 `data/fonts/registrations`에 SHA-256을 키로 하는 등록 JSON을 발행합니다.

```powershell
python crawl/collect.py download crawl/sources.example.json
```

예제 서체가 이미 색인돼 있으면 중복으로 기록됩니다. 현재 대기 중인 등록만 처리하고 종료하려면 `python batch/stream_index.py --available-now`를 실행합니다. 등록 JSON을 복구할 때는 `python crawl/collect.py enqueue`로 현재 수집 목록에서 빠진 등록을 다시 발행할 수 있습니다.

스트리밍은 초기 인덱스에 들어 있는 모든 글자와 특징 버전을 사용합니다. 각 폰트에서 아직 색인되지 않은 글자만 처리합니다. 초기 글자 목록을 변경한 경우 새 스트리밍 체크포인트 경로를 지정합니다. 파일 형식과 내용의 SHA-256을 확인한 뒤 배치와 동일한 함수로 32×32 픽셀 벡터를 만듭니다. 중복 등록, 깨진 입력, 누락 파일, 해시 불일치, 글자 미지원은 `data/index/updates/<커밋 ID>/results.jsonl`에서 상태로 확인할 수 있습니다. 잘못된 등록을 수정하려면 새 파일명으로 등록 이벤트를 발행합니다. 등록 파일에는 `version`(1), `file`(폰트 폴더 기준 상대 경로), `sha256`이 필요합니다.

초기 Parquet와 신규 Parquet를 함께 조회하려면 아래 함수를 사용합니다. 스트리밍은 `data/index/updates`에 완료된 증분을 저장하고, `data/index/stream-checkpoint`에서 진행 지점을 이어갑니다.

```python
from batch.index_store import read_search_index

index = read_search_index(spark)
```
