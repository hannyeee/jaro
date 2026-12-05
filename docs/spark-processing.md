# Spark 배치, 스트리밍, 이미지 검색

실행 서버, 스케줄, HDFS 경로, 배포 명령 또는 검증 절차가 바뀌면 해당 변경과 함께 이 문서도 갱신합니다. 운영에서 확인한 결과와 로컬에서만 확인한 결과를 구분해 기록합니다.

| 단계 | 언제 | 어디서 | 결과 |
|---|---|---|---|
| 초기 전체 색인 | 최초 구축, 전체 재색인, 특징 버전 변경 시 수동 제출 | `master-01`에서 `batch/build_index.py`를 제출하고 YARN 워커가 실행 | 공통 목록으로 초기 Parquet 생성. 운영 조회 경로는 `kingsejong-api`의 `KINGSEJONG_HDFS_INITIAL`로 확인 |
| 서체 수집과 Samba 등록 | 매일 한국 시간 오전 9시 또는 사용자가 신규 서체를 등록할 때 | `master-01`의 Python 크롤러 또는 팀원 PC에서 `\\192.168.0.183\kingsejong-ingest`에 등록 | `/srv/kingsejong/ingest`에 폰트, 라이선스, `sources.csv` 행, 등록 JSON 저장 |
| Samba에서 HDFS로 전달 | 5분마다 | `master-01`의 `/home/test/kingsejong-ingest/ingest.py` | 원본 해시를 확인하고 HDFS에 원본을 먼저 저장한 뒤 등록 JSON 발행 |
| 신규 폰트 색인 | 15초 간격으로 새 HDFS 등록 확인 | `master-01`의 `kingsejong-font-stream`과 YARN 워커 | 글자를 32×32 회색조 특징으로 변환하고 증분 Parquet 및 체크포인트 커밋 |
| 검색용 서체 정보 동기화 | 1분마다 | `service-01`의 `/home/test/kingsejong-update-pull/pull.py` | 새 서체의 CSV 행과 완료된 증분 사본을 게시 |
| 이미지 검색 | 사용자가 이미지 파일을 첨부할 때 | 브라우저, `service-01`의 FastAPI, `master-01`의 Spark Connect | 브라우저가 여러 글자를 인식하면 개별 영역을 검색하고 공통 후보를 종합. Spark Connect는 HDFS 초기·증분 Parquet를 조회하고 FastAPI는 글자별 특징을 비교 |

서버 주소는 `master-01`이 `192.168.0.183`, `service-01`이 `192.168.0.182`입니다. YARN 워커는 `worker-01`과 `worker-02`입니다. 초기 인덱스를 다시 만들 때는 기존 HDFS 경로를 덮어쓰지 않는 새 출력 디렉터리를 지정합니다. [초기 배치 제출 명령](./batch-indexing.md#yarn에서-실행)

초기 배치와 운영 스트리밍 코드는 [공통 음절 50개](../batch/common_glyphs.txt)를 사용합니다. 34자 인덱스를 확장할 때는 이미 등록된 폰트에 추가 16자만 색인합니다. 기존 초기 인덱스와 추가 결과를 새 초기 경로에 함께 공개한 뒤, Spark Connect가 두 결과를 모두 읽을 수 있는지 확인하고 API의 초기 경로를 전환합니다. 기존 증분 파일과 스트리밍 체크포인트는 재사용합니다.

## HDFS 증분 스트리밍

1. Samba 수신기가 5분마다 HDFS의 해시별 경로에 원본을 저장합니다. 원본과 메타데이터가 준비되면 같은 HDFS에서 임시 파일을 `/kingsejong/fonts/stream-registrations/<SHA-256>.json`으로 이동해 완성된 등록 JSON만 보이게 합니다.
2. 수신기는 초기 목록에 있거나 등록을 이미 발행한 해시를 건너뜁니다. Structured Streaming은 새 JSON을 읽고 기존 글자 렌더링과 32×32 정규화 코드를 재사용합니다. 같은 해시의 완료된 증분이 있으면 다시 쓰지 않습니다.
3. 해시별 임시 디렉터리에 Parquet를 쓰고 성공 마커를 확인한 뒤 최종 공개 디렉터리로 이동합니다. HDFS 체크포인트와 해시별 출력 경로를 사용해 재시작 시 같은 입력을 안전하게 재처리합니다.
4. Samba cron은 원본 저장과 등록 발행까지 담당합니다. 스트림은 증분 Parquet가 공개된 뒤 서비스 동기화용 메타데이터를 공개합니다.

`batch/stream_index.py`는 로컬용입니다. 운영에서는 `deploy/ingest_font_registrations.py`가 기존 수신 cron의 `ingest.py`로 실행되고, `batch/stream_hdfs_fonts.py`는 YARN에서 계속 실행합니다. 체크포인트는 HDFS의 `/kingsejong/index/font-stream-checkpoint-v1`에 저장합니다.

## 팀원이 검증하는 순서

### 1. Samba에 신규 폰트 등록

공식 배포처와 라이선스를 확인한 서체를 [수집 목록 예시](../crawl/sources.example.json) 형식으로 준비합니다. 예를 들어 `master-01`의 `test` 계정에서 검토가 끝난 목록을 `~/approved-fonts.json`으로 저장했다면 아래 명령을 실행합니다. 출력 폴더는 Windows의 Samba 공유와 같은 위치입니다. HDFS의 기존 목록을 함께 전달해 재수집 시 중복 등록을 막습니다.

```bash
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export HADOOP_CONF_DIR=/etc/hadoop

(
  set -e
  baseline=$(mktemp)
  trap 'rm -f "$baseline"' EXIT
  /opt/hadoop/bin/hdfs dfs -cat /kingsejong/fonts/sources.csv > "$baseline"
  runner="$HOME/kingsejong-crawler"
  "$runner/.venv/bin/python" -B "$runner/collect.py" \
    --output /srv/kingsejong/ingest download "$HOME/approved-fonts.json" \
    --baseline "$baseline"
)
```

등록이 끝나면 `sources.csv`의 `sha256`을 아래 `FONT_ID`에 넣습니다. 처음 검증에 사용한 Gothic A1이나 Gugi처럼 이미 등록된 폰트는 아래 조회 명령과 이미지 검색부터 다시 확인할 수 있습니다.

### 2. master-01에서 HDFS와 스트리밍 확인

```bash
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export HADOOP_CONF_DIR=/etc/hadoop
hdfs=/opt/hadoop/bin/hdfs
FONT_ID=c0b1f979979cfc309fb2438fa9464f96173353e0c4842cc7a5919658184ed9d3

systemctl is-active kingsejong-font-stream kingsejong-spark-connect
grep -F "$FONT_ID" ~/kingsejong-ingest/cron.log
"$hdfs" dfs -ls "/kingsejong/fonts/collected/$FONT_ID" \
  "/kingsejong/fonts/stream-registrations/$FONT_ID.json" \
  "/kingsejong/index/updates/$FONT_ID"
journalctl -u kingsejong-font-stream --no-pager | grep -F "indexed $FONT_ID"
"$hdfs" dfs -ls /kingsejong/index/font-stream-checkpoint-v1/commits
```

Gugi 기준으로 원본 파일, 등록 JSON, `part-*.parquet` 1개와 `_SUCCESS`, `Stream batch 1`의 34개 특징 행을 확인합니다. 재시작 검증 시 권한이 있는 담당자가 `sudo systemctl restart kingsejong-font-stream`을 실행한 뒤 같은 로그에서 `Resuming at batch`를 확인합니다. 체크포인트 디렉터리를 유지해야 이전 처리 위치에서 이어집니다.

### 3. service-01과 실제 이미지 검색 확인

`service-01`의 `test` 계정에서 같은 `FONT_ID`를 지정합니다. 업데이트 로그에 게시 기록이 찍히고 검색 목록에서 해시가 한 번만 나오는지 확인합니다. Gothic A1과 Gugi 둘 다 확인하려면 해시를 바꿔 반복합니다.

```bash
FONT_ID=c0b1f979979cfc309fb2438fa9464f96173353e0c4842cc7a5919658184ed9d3
grep -F "$FONT_ID" ~/kingsejong-update-pull/cron.log
grep -Fc "$FONT_ID" /opt/kingsejong/data/fonts/sources.csv
systemctl show kingsejong-api -p Environment
```

팀원 PC에서 해당 폰트 파일을 빈 작업 폴더에 `font.ttf`로 저장합니다. 파일의 SHA-256을 아래 검증 결과와 먼저 대조합니다. Pillow가 설치된 Python 환경에서 아래 PowerShell 명령을 실행하면 검정색 `가` 한 글자를 흰 배경에 렌더링해 실제 검색 API에 올릴 수 있습니다.

```powershell
Get-FileHash -Algorithm SHA256 .\font.ttf
python -c 'from PIL import Image, ImageDraw, ImageFont; image = Image.new("L", (350, 270), 255); ImageDraw.Draw(image).text((80, 32), chr(44032), font=ImageFont.truetype("font.ttf", 173), fill=0); image.save("ga.png")'
$response = curl.exe --fail --silent --show-error `
  -F 'image=@ga.png' --form-string 'glyph=가' `
  'http://192.168.0.182/api/search'
($response | ConvertFrom-Json).candidates | Select-Object rank, family, style, font_id
```

HTTP 200과 응답의 `font_id`를 확인합니다. 같은 이름의 다른 굵기나 파일과 구분하려면 서체명에 더해 원본 SHA-256도 대조합니다. 실제 검색은 HDFS Parquet를 사용하며, 서비스의 로컬 증분 사본은 동기화 확인에 사용할 수 있습니다.

여러 글자는 브라우저에서 한글 OCR이 찾은 좌표로 자릅니다. 인덱스에 있는 음절을 이미지당 최대 6개 비교하며, 더 많은 글자에서 같은 폰트 파일이 후보에 오른 경우를 우선 표시합니다. 지원 목록에 없는 음절이나 OCR이 읽지 못한 영역은 종합 대상에서 빠집니다. API의 `glyph` 필드는 글자별 검색을 위한 한 음절입니다.

## 운영 검증 결과

2026-12-04 한국 시간 기준입니다. 두 폰트의 `가` 이미지를 각각 올려 검색했고, 모두 HTTP 200과 정확한 폰트 ID를 확인했습니다. [Gothic A1 원본 TTF](https://raw.githubusercontent.com/google/fonts/main/ofl/gothica1/GothicA1-Regular.ttf) · [Gugi 원본 TTF](https://raw.githubusercontent.com/google/fonts/main/ofl/gugi/Gugi-Regular.ttf)

| 폰트 | Samba 등록 | HDFS 원본 저장 | 증분 색인 | 실제 검색 |
|---|---|---|---|---|
| Gothic A1 Regular | 22:28:42 | 22:30:15 | 22:30:43, 배치 0, 고유 글자 34개 | `가` 1위 |
| Gugi Regular | 22:53:55 | 22:55:15 | 22:55:42, 배치 1, 고유 글자 34개 | `가` 1위 |

Gothic A1을 처리한 뒤 스트리밍을 재시작했습니다. 로그에서 기존 HDFS 체크포인트의 `logOffset: 0`을 읽고 **배치 1**부터 시작한 것을 확인했습니다. 배치 1에는 Gugi만 들어갔고, Gothic A1의 기존 Parquet SHA-256은 바뀌지 않았습니다. 서비스에는 각 폰트의 Parquet와 검색 목록 행이 각각 1개씩 있었고, 두 폰트 모두 재검색에서 1위를 유지했습니다.

| 폰트 | 원본 SHA-256 및 검색 `font_id` |
|---|---|
| Gothic A1 | `211151bea98098c579610ab1114bb1bfe909057207db561f357b896d076c21ac` |
| Gugi | `c0b1f979979cfc309fb2438fa9464f96173353e0c4842cc7a5919658184ed9d3` |

## 검색 API 환경 변수

- `KINGSEJONG_SPARK_CONNECT`는 Spark Connect 주소입니다. 운영 서버에서는 인증된 SSH 포트 포워딩을 통해 루프백 주소로 접근합니다.
- `KINGSEJONG_HDFS_INITIAL`은 초기 Parquet 디렉터리의 HDFS URI입니다.
- `KINGSEJONG_HDFS_UPDATES`는 공개 증분 디렉터리의 상위 HDFS URI입니다. 증분이 준비되기 전에는 생략할 수 있습니다.
- Connect 사용 환경에 `requirements-connect.txt`를 설치합니다. 로컬 개발에서는 Spark Connect 환경 변수를 생략하면 로컬 Parquet를 조회합니다.

## VM을 켠 뒤 50자 검색 배포

VMware에서 `master-01`, `worker-01`, `worker-02`, `service-01`을 켭니다. PC의 PowerShell에서 배포 스크립트를 서비스 서버로 옮기고 SSH로 접속합니다. 기존 34자 인덱스, HDFS 폰트 원본, 서비스의 Spark Connect SSH 터널이 준비된 환경을 대상으로 합니다.

```powershell
Set-Location C:\kingsejong
scp .\deploy\release-kingsejong.sh test@192.168.0.182:/home/test/release-kingsejong.sh
ssh test@192.168.0.182
```

`service-01`의 `test` 계정에서 아래 한 줄을 실행합니다. `service-01`과 `master-01`의 sudo 비밀번호, 마스터 SSH 인증이 필요하면 터미널에 직접 입력합니다. 마스터 호스트 키는 서비스의 기존 Spark Connect 터널에 고정한 키를 사용합니다.

```bash
bash /home/test/release-kingsejong.sh
```

스크립트는 GitHub `main`의 같은 커밋으로 프런트엔드·API·배치를 준비합니다. 마스터에서 기존 34자의 Parquet를 유지하면서 16자만 추가 색인합니다. 이때 스트리밍은 잠시 멈췄다가 기존 HDFS 체크포인트로 다시 시작합니다. Spark Connect에서 50자와 하나되어 손글씨의 `되` 인덱스를 확인한 뒤 백엔드를 전환하고, 실제 API에 글자 값 없이 `되` 이미지를 보내 1위를 확인합니다. 확인이 끝나면 웹 빌드를 공개합니다. 서비스 전환 중 검증이 실패하면 이전 백엔드 설정과 웹 진입 파일을 복구합니다.

성공 시 콘솔에 표시되는 `Test images and response` 폴더에는 `hana-doe.png`, `hana-multi.png`, `automatic-search.json`이 있습니다. 해당 폴더에서 두 PNG를 PC로 가져와 [서비스 화면](http://192.168.0.182/)에서 시험합니다.

- `hana-doe.png`를 첨부하고 버튼을 누르지 않아도 하나되어 손글씨가 후보에 나오는지 확인합니다.
- `hana-multi.png`를 첨부해 글자별 검색이 끝난 뒤 종합 후보와 일치 글자 수가 표시되는지 확인합니다.
- 여러 글자 이미지에서 인식된 글자 중 하나를 직접 입력하고 **글꼴 검색**을 눌러, 지정한 글자의 검색 결과로 바뀌는지 확인합니다.
