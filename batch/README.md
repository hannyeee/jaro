# Spark 초기 서체 인덱스

크롤러의 `data/fonts/sources.csv`와 원본 TTF·OTF를 입력으로 사용합니다. 기본 글자는 `가`입니다. 폰트에 해당 글자가 있는지 확인한 뒤 32×32 회색조 이미지로 정규화해 0~1 범위의 픽셀값 1,024개를 Parquet에 저장합니다.

## 로컬에서 실행

Python 3.10 이상과 Java 17 이상이 필요합니다. Java 실행 경로를 `PATH` 또는 `JAVA_HOME`에 설정하고 프로젝트 루트에서 실행합니다. Windows의 로컬 파일 시스템을 사용할 때는 Spark의 Hadoop 버전과 맞는 Windows 네이티브 라이브러리를 준비하고 HADOOP_HOME 및 PATH를 설정합니다.

```powershell
python -m pip install -r batch/requirements.txt
python batch/build_index.py --glyph 가 --limit 3 --output data/index/smoke-ga
python batch/build_index.py --glyph 가
```

두 번째 배치는 기본 경로인 `data/index/initial`에 전체 목록의 인덱스를 씁니다. 다른 글자나 다시 실행하는 경우 `--output`으로 새 경로를 지정합니다. `--manifest`는 수집 CSV의 위치이고 `--fonts-root`는 CSV의 `file` 열에 있는 상대 경로의 기준 폴더입니다.

## YARN에서 실행

YARN의 Spark 버전과 맞는 PySpark를 사용하고 작업 노드의 Python 환경에 Pillow와 FreeType(freetype-py)를 설치합니다. 드라이버에서 읽을 CSV 경로와 작업 노드에서 읽을 HDFS 폰트 경로를 지정합니다.

```bash
spark-submit --master yarn --deploy-mode client batch/build_index.py \
  --manifest data/fonts/sources.csv \
  --fonts-root hdfs:///kingsejong/fonts \
  --glyph 가 --output hdfs:///kingsejong/index/initial
```

## 출력 형식

| 필드 | 값 |
|---|---|
| `font_id` | 원본 폰트 파일의 SHA-256. 수집 CSV의 `sha256`으로 서체명과 스타일을 연결합니다. |
| `glyph` | 색인한 한글 음절 |
| `feature` | 32×32 행 우선 회색조 픽셀값. 배경은 0, 글자는 1에 가깝습니다. |
| `feature_version` | `gray32-v1` |

폰트에 글자가 없으면 해당 행을 건너뜁니다. 다운로드 파일의 해시가 목록과 다르거나 입력 파일을 읽지 못하면 작업을 실패로 처리합니다. 배치는 처리한 폰트 수를 출력합니다. `glyph_features.py`의 `normalize_mask`는 검색 단계에서도 같은 형태의 글자 마스크를 정규화하는 데 사용할 수 있습니다.
