# Spark 초기 인덱싱과 신규 서체 스트리밍

수집기가 만든 `sources.csv`와 TTF·OTF 파일을 입력으로 사용합니다. 폰트마다 기본 목록에서 `가`, `한` 등 50개 글자를 렌더링합니다. 폰트에 들어 있는 글자를 32×32로 정규화해 0~1 범위의 회색조 픽셀 1,024개를 Parquet에 저장합니다. [서체 수집](./font-collection.md) · [검색에 사용하는 글자 목록](../batch/common_glyphs.txt)

이 목록이 글자를 지정해서 검색할 수 있는 범위를 정합니다. 예를 들어 `한`을 검색하면 서체마다 저장된 `한`의 모양을 비교합니다. 초기 34자에 여러 글자 OCR 검색을 추가하면서 `되`, `해`, `했` 등 16자가 더해졌습니다. 목록을 넓히면 검색 가능한 글자가 늘고, 처음 색인할 작업량과 글자를 자동으로 고를 때의 비교량도 함께 늘어납니다.

## 로컬에서 실행

PySpark 4.1 실행에 Python 3.10 이상과 Java 17 이상이 필요합니다. Java는 `PATH` 또는 `JAVA_HOME`에 설정합니다. Windows의 로컬 파일 시스템을 사용할 때는 Spark의 Hadoop 버전에 맞는 Windows 네이티브 라이브러리를 준비하고 `HADOOP_HOME`과 `PATH`를 설정합니다.

프로젝트 루트에서 실행합니다.

```powershell
python -m pip install -r batch/requirements.txt
python batch/build_index.py --glyph 가 --limit 3 --output data/index/smoke-ga
python batch/build_index.py
```

첫 색인 명령은 폰트 3개까지 확인하고, 마지막 명령은 기본 음절 목록으로 `data/index/initial`을 생성합니다. `--glyphs-file <파일>`로 UTF-8 음절 목록을 지정할 수 있습니다. 재색인할 때는 `--output`을 새 경로로 지정합니다.

## YARN에서 실행

`master01`의 `test` 계정으로 `192.168.0.191`에 접속합니다. 마스터에서 수집했거나 복사한 `data/fonts/sources.csv`와 `data/fonts/collected/`를 준비합니다. 수집기의 CSV는 `collected/<SHA-256>/font.ttf`처럼 `data/fonts/` 기준의 상대 경로를 씁니다. HDFS에서도 `/jaro/fonts/` 아래에 동일한 상대 경로로 원본을 둡니다. [서버 구성과 배포 경로](./server-deployment.md#경로와-실행-시점)

아래 업로드 명령은 HDFS의 `collected/`에 처음 파일을 채울 때 사용합니다.

```bash
cd /opt/jaro
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export HADOOP_CONF_DIR=/etc/hadoop
export PATH=/opt/hadoop/bin:$PATH

hdfs dfs -put data/fonts/collected/* /jaro/fonts/collected/
```

같은 셸에서 색인을 제출합니다. YARN의 공통 Python 환경과 JAR 묶음은 마스터의 Spark 기본 설정에 들어 있습니다.

```bash
HDFS=$(hdfs getconf -confKey fs.defaultFS)
INDEX_OUT="$HDFS/jaro/index/$(date +%Y%m%d%H%M%S)"

/opt/spark/bin/spark-submit --master yarn --deploy-mode client \
  --driver-memory 768m --executor-memory 768m \
  --num-executors 2 --executor-cores 3 \
  batch/build_index.py \
  --manifest data/fonts/sources.csv \
  --fonts-root "$HDFS/jaro/fonts" \
  --output "$INDEX_OUT"

hdfs dfs -ls "$INDEX_OUT"
```

`_SUCCESS`와 `part-*.parquet`을 확인한 뒤 사용한 CSV와 결과를 함께 반영합니다. [서비스 반영 순서](./server-deployment.md#첫-전체-색인과-서비스-반영)

## 출력 형식

| 필드 | 값 |
| --- | --- |
| `font_id` | 폰트 원본의 SHA-256. CSV의 `sha256`으로 서체 가족·스타일과 연결합니다. |
| `glyph` | 색인한 한글 음절 |
| `feature` | 행 우선 32×32 픽셀값. 배경은 0, 글자는 1에 가깝습니다. |
| `feature_version` | `gray32-v1` |

폰트에 없는 글자는 건너뜁니다. 입력을 읽지 못하거나 파일의 SHA-256이 목록과 다르면 배치가 실패합니다.

## 로컬 증분 인덱싱

초기 인덱스를 준비한 PC에서 프로젝트 루트 기준으로 실행합니다.

```powershell
python batch/stream_index.py
```

수집기가 `data/fonts/registrations/`에 발행한 JSON을 읽고 초기 인덱스의 음절 목록으로 신규 서체를 색인합니다. 누락된 등록은 `python crawl/collect.py enqueue`로 다시 발행할 수 있습니다. 현재 대기 중인 등록만 처리하고 끝내려면 `python batch/stream_index.py --available-now`를 실행합니다.

증분은 `data/index/updates/<커밋 ID>/features/`에 저장되며, 같은 커밋 폴더의 `results.jsonl`에서 중복이나 해시 불일치 등 처리 결과를 확인할 수 있습니다. 초기 인덱스의 음절 목록을 변경하면 새 `--checkpoint` 경로를 지정합니다. 기본 체크포인트는 `data/index/stream-checkpoint/`입니다.
