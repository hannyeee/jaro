# 글자로 서버 구성과 배포

2026-12-09 이전 후 주소입니다. SSH 계정은 `test`입니다. 표의 Hadoop 노드 사양은 이전 배포 기록 기준입니다.

| VM | IP | 역할 | vCPU / RAM / 디스크 |
|---|---|---|---|
| `service-01` | `192.168.0.190` | Nginx, Vue, FastAPI, Kafka 발행기, 검색 워커, SQLite, Spark Connect SSH 터널 | 이전 기록 1 / 2 GiB / 30 GiB |
| `kafka-01` | `192.168.0.181` | Kafka 3.9.2, ZooKeeper, Kafbat UI 1.5.1 | RAM 2 GiB / 가상 디스크 30 GiB |
| `master01` (`master-01`) | `192.168.0.191` | HDFS NameNode, YARN ResourceManager, Samba, Spark Connect, Spark 작업 제출 | 2 / 4 GiB / 30 GiB |
| `worker01` | `192.168.0.192` | HDFS DataNode, YARN NodeManager, Spark Executor | 4 / 6 GiB / 40 GiB |
| `worker02` | `192.168.0.193` | HDFS DataNode, YARN NodeManager, Spark Executor | 4 / 6 GiB / 40 GiB |

Hadoop은 3.5.0, Spark는 4.1.4를 사용합니다. 기본 파일시스템은 `hdfs://master01:8020`이고 HDFS 복제 수는 2입니다. [서비스 웹](http://192.168.0.190/) · [Kafbat UI](http://192.168.0.181:8080/) · [NameNode](http://192.168.0.191:9870/) · [YARN](http://192.168.0.191:8088/)

## 경로와 실행 시점

| 단계 | 실행 위치 및 시점 | 데이터 경로 |
|---|---|---|
| 초기 전체 색인 | `master01`에서 수동으로 Spark 배치 제출, YARN 워커에서 52자 색인 | HDFS `/jaro/fonts/sources.csv`, `/jaro/fonts/collected/` → `/jaro/index/initial-20261206-glyph52/` |
| Samba 등록 | 팀원이 공식 폰트·라이선스·목록·등록 JSON을 올릴 때 | `\\192.168.0.191\jaro-ingest` → `master01`의 `/srv/jaro/` |
| HDFS 수신 | `master01`의 `jaro-font-ingest.timer`, 5분마다 | 원본을 `/jaro/fonts/collected/<SHA-256>/`에 저장한 뒤 `/jaro/fonts/registrations/<SHA-256>.json` 발행 |
| 신규 색인 | `master01`의 `jaro-font-stream`, 15초 간격 | `/jaro/index/updates/<SHA-256>/`에 완료된 Parquet 공개. 체크포인트는 `/jaro/index/checkpoint/` |
| 서체 목록 동기화 | `service01`의 `jaro-catalog-sync.timer`, 1분마다 | 마스터의 `/var/lib/jaro/ingest/`에 공개된 메타데이터를 `/opt/jaro/data/fonts/sources.csv`에 반영 |
| 이미지 검색 | `service-01`에서 요청 접수 후 발행기와 워커가 처리 | SQLite 작업 저장 → `kafka-01` 이벤트 발행 → 워커의 Spark Connect 조회 → SQLite 결과 저장 → Vue 폴링 |

Samba 공유는 등록 JSON을 **파일과 `sources.csv` 저장이 끝난 뒤** 올립니다. 수신기는 SHA-256으로 등록을 구분하고, 스트림은 같은 해시의 `_SUCCESS`가 있으면 Parquet를 다시 쓰지 않습니다. Spark Connect는 `master01`의 `127.0.0.1:15002`에 있고, `service01`에서도 SSH 터널을 통해 로컬 `127.0.0.1:15002`로 접근합니다. 서체 목록 동기화는 별도 제한 키로 완료된 메타데이터만 가져옵니다.

초기 배치와 증분 스트리밍은 `batch/common_glyphs.txt`의 52자를 사용합니다. 52자 전환 때 초기 색인을 새 경로에 생성하고, 이미 완료된 증분 색인 121개에는 `손·씨` 행만 추가했습니다. 스트리밍은 기존 HDFS 체크포인트를 이어서 사용합니다. `service01`의 Spark Connect 설정은 새 초기 색인 경로를 가리킵니다.

## 마스터 일일 폰트 수집

저장소의 `deploy/jaro-font-crawler.cron`은 UTC 19:15(한국 시간 매일 04:15)에 `test` 계정으로 `/opt/jaro/crawl/run-jaro-daily.sh`를 실행하고, 로그를 `/var/lib/jaro/crawl/daily.log`에 추가하도록 설정합니다. 저장소의 일일 스크립트는 HDFS의 현재 서체 목록과 대조해 `crawl/sources.body.json`의 승인 원본을 한 번에 최대 3개 `/srv/jaro`에 저장합니다. 이 경로는 raw-staging이 아니라 기존 Samba 수신 파이프라인입니다.

검토된 여러 제작사의 원본을 별도로 받는 `crawl/run-staging-daily.sh`는 `crawl/sources.staging.json`을 사용하고 한 번에 최대 20개를 `/srv/jaro/raw-staging`에 받습니다. 현재 저장소의 크론 파일에는 이 스크립트 실행 항목이 없습니다. 이 목록도 눈누 전체를 매일 새로 탐색하는 크롤러가 아니라, 공식 배포처를 검토해 미리 적어 둔 목록입니다.

2026-12-06 master01 확인에서 `/etc/cron.d/jaro-font-crawler`는 UTC 19:15에 동작하고, `cron` 서비스도 활성 상태였습니다. `test` 사용자 crontab에는 별도로 UTC 21:00(한국 시간 오전 6시)에 `/home/test/jaro-staging-crawl/run-staging-daily.sh`를 실행하는 항목이 있었습니다. 다만 최근 cron journal에서 staging 스크립트의 예약 실행 기록은 찾지 못했습니다. staging 로그의 세 실행은 UTC 04:29~04:31에 있었고, 2회 성공·1회 실패였습니다. 첫 실패는 완료된 등록 CSV에 `noonnu_url`이 없어 inventory 검사가 중단된 건이고, 다음 두 번은 성공했습니다. 따라서 staging 예약 설정은 있지만 정기 실행 성공은 아직 확인되지 않았습니다.

같은 로그의 `sitemap=1245`는 눈누 후보 페이지 수입니다. 실제 `/srv/jaro/raw-staging`에는 확인 시점 기준 TTF·OTF 파일과 `sources.csv` 행이 각각 24개였습니다. 마지막 inventory 결과는 `production=106`, `unmatched=1139`, `staged_pages=5`, `review_required=1134`였습니다. 이는 1,245개 원본 폰트가 raw-staging에 저장됐다는 뜻이 아닙니다.

운영 확인 시 master01의 `/opt/jaro/crawl/run-jaro-daily.sh`도 `sources.body.json`을 처리하고 있었지만, 저장소 버전과 달리 신규 수 제한이 없었습니다. 최근 로그에는 네이버 수집 1회(최대 1개, 종료 코드 0), 수동 실행 1회(종료 코드 0), 승인 목록 수집 1회(5개 추가, 종료 코드 0)가 기록돼 있었습니다. 이 로그로 오전 4:15에 네이버 수집이 예약 실행된 사실은 확인하지 못했습니다. 따라서 저장소 문서에 남은 “네이버 계열을 매일 최대 1개 등록” 설명은 현재 배포 코드·예약 실행과 일치하는지 추가 정리가 필요합니다.

ZIP 내부 폴더와 중첩 ZIP은 수집기에서 탐색합니다. HDFS에는 `collected/<SHA-256>/font.ttf` 또는 `font.otf`로 원본을 저장합니다. Spark는 실제 등록 경로를 사용하고 읽은 파일의 SHA-256을 확인한 뒤 글자 특징을 정규화합니다.

운영 검증에서 cron과 같은 명령을 마스터에서 한 번 실행해 눈누 후보인 나눔손글씨 마고체를 네이버 공식 배포처에서 받았습니다. 정기 수신과 스트리밍이 HDFS 원본 1개, 등록 JSON 1개, 한글 50자 분량의 증분 Parquet 1개를 만들었습니다. 서비스 목록 동기화 뒤 마고체로 만든 `한` 이미지를 첨부하자 운영 웹에서 마고체 Regular가 1위로 나왔습니다.

### 2026년 12월 7일 운영 검색 카탈로그

2026년 12월 7일 KST에 서비스 서버의 `sources.csv`를 확인한 결과 운영 검색 카탈로그는 SHA-256 기준 고유 폰트 파일 203개 · 서체 가족 127개입니다. 눈누 추가 승인에서 신규 등록한 51파일 전체에 대해 HDFS 증분 색인의 완료 파일과 운영 검색 카탈로그의 해시를 대조했습니다.

## 새 환경에 배치하는 순서

1. 각 VM의 호스트명과 IP를 확인합니다. Hadoop은 `/opt/hadoop/`, Spark는 마스터의 `/opt/spark/`, 워커의 공용 Python 환경은 `/opt/sparkpy/`를 사용합니다. YARN용 JAR는 HDFS `/spark/4.1.4/jars.zip`에 둡니다.
2. 마스터의 `/opt/jaro/data/fonts/`에 승인한 원본과 `sources.csv`를 준비합니다. CSV의 `file`은 HDFS `/jaro/fonts/`에 대한 상대 경로입니다. 최초 구축 시 원본과 CSV를 HDFS에 올리고 [YARN 배치 명령](./batch-indexing.md#yarn에서-실행)으로 초기 Parquet를 생성합니다. 현재 초기 데이터는 단풍샘물 Regular 1종이며, 같은 폰트의 50개 음절로 `_SUCCESS`를 확인했습니다.
3. 마스터의 `/opt/jaro/`에 `batch/`와 `deploy/`를 배치합니다. Samba 설정에 [공유 정의](../deploy/jaro-samba.conf)를 포함하고 `testparm`으로 검사합니다. 관리자가 `sudo smbpasswd -a test`로 공유 인증을 설정합니다. `/srv/jaro/registrations`, `/var/lib/jaro/ingest`, `/var/lib/jaro/connect`를 만들고 해당 서비스 계정이 접근할 수 있도록 합니다. [Spark Connect 서비스](../deploy/jaro-spark-connect.service) · [스트림 서비스](../deploy/jaro-font-stream.service) · [수신 타이머](../deploy/jaro-font-ingest.timer)
4. 서비스 서버의 `/opt/jaro/`에 `backend/`, 공통 `batch/` 모듈, `deploy/`를 배치하고 Python 환경에는 `requirements-connect.txt`를 설치합니다. `test` 계정으로 터널용 `~/.ssh/jaro_connect`와 서체 목록용 `~/.ssh/jaro_catalog`를 따로 만들어 공개키만 마스터에 등록합니다. 마스터의 검증된 SSH 호스트 키는 `/home/test/.ssh/jaro_master_known_hosts`에 둡니다. 터널 키는 서비스 IP에서 마스터의 `127.0.0.1:15002` 포워딩만 허용하고, 목록 키는 `/opt/jaro/deploy/export_font_catalog.py` 강제 명령에 제한합니다. [터널 서비스](../deploy/jaro-connect-tunnel.service) · [목록 동기화 타이머](../deploy/jaro-catalog-sync.timer)
5. 각 VM의 서비스·타이머 파일을 `/etc/systemd/system/`에 설치해 `daemon-reload` 후 활성화합니다. 서비스 서버에서는 [API Connect 설정](../deploy/jaro-api-connect.conf)을 `/etc/systemd/system/jaro-api.service.d/connect.conf`에 설치합니다. 초기 Parquet를 다른 위치에 만들었다면 `KINGSEJONG_HDFS_INITIAL`을 그 경로로 바꿉니다. 웹 파일은 Nginx 사이트 `jaro`의 `/var/www/jaro/`에서 제공합니다.

### 서비스 실행과 Kafka 연결

`service-01`에서 Nginx는 `/api/`를 로컬 FastAPI `127.0.0.1:8001`로 전달합니다. API와 발행기·워커는 `/opt/jaro/search-current`에 연결된 동일 릴리스의 Python 환경과 `/etc/jaro/search-jobs.env`를 사용합니다. 작업 상태, 발행 기록과 업로드 파일은 `/var/lib/jaro/search-jobs`에 저장합니다.

```bash
systemctl is-active nginx jaro-api jaro-connect-tunnel jaro-search@publisher jaro-search@worker
journalctl -u jaro-api -u jaro-search@publisher -u jaro-search@worker -n 60 --no-pager
```

`kafka-01`에서 `zookeeper`, `kafka`, `kafbat-ui`를 실행합니다. ZooKeeper 접속은 `127.0.0.1:2181`, 글자로 발행기와 검색 워커의 Kafka 접속은 `192.168.0.181:9092`를 사용합니다. 토픽과 소비 그룹은 대시보드에서 확인할 수 있습니다. [Kafbat UI](http://192.168.0.181:8080/)

### HDFS 이전 중 검색 데이터

새 `master01` (`192.168.0.191`)에서 Spark Connect 터널을 열 수 있지만, 확인 당시 새 HDFS에는 `/jaro/index/`와 `/jaro/fonts/`가 없었습니다. 서비스는 이전 HDFS에서 읽기 전용으로 복사한 `/var/lib/jaro/legacy-search-snapshot`의 초기 Parquet 1개, 증분 Parquet 374개와 서비스의 폰트 카탈로그로 검색합니다. 미리보기용 폰트 원본은 카탈로그와 색인에 모두 있고 SHA-256이 일치하는 203개를 같은 경로에 보관합니다. 검색 코드가 이 로컬 색인을 사용하도록 `/etc/jaro/search-jobs.env`에서 `KINGSEJONG_SPARK_CONNECT`를 빈 값으로 설정했습니다.

새 HDFS에 초기 색인, 증분 색인과 폰트 원본이 준비되면 `_SUCCESS`와 샘플 검색을 먼저 확인합니다. 이후 릴리스의 `data` 링크를 `/opt/jaro/data`로 되돌리고, 공통 서비스 환경에서 `KINGSEJONG_SPARK_CONNECT=sc://127.0.0.1:15002` 및 새 HDFS의 초기·증분 경로를 지정한 뒤 API와 검색 워커를 재시작합니다.

### GitHub main 릴리스 스크립트

저장소의 [기존 릴리스 스크립트](../deploy/release-jaro.sh)는 이전 환경의 `service01` 호스트명과 `8000` 포트를 사용합니다. 새 서버에서 스크립트를 사용하려면 실제 호스트명과 `8001` 업스트림, Kafka 발행기·워커의 공용 릴리스 경로를 함께 반영해야 합니다.

## 상태 확인

`master01`에서 실행합니다.

```bash
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 HADOOP_CONF_DIR=/etc/hadoop
systemctl is-active hadoop-namenode hadoop-resourcemanager smbd jaro-spark-connect jaro-font-stream
systemctl list-timers jaro-font-ingest.timer
/opt/hadoop/bin/yarn node -list -all
/opt/hadoop/bin/hdfs dfs -ls /jaro/fonts/sources.csv /jaro/index/initial-20261206-glyph52/_SUCCESS
journalctl -u jaro-font-ingest.service -u jaro-font-stream -n 30 --no-pager
```

`service01`에서 실행합니다.

```bash
systemctl is-active nginx jaro-api jaro-connect-tunnel jaro-search@publisher jaro-search@worker
systemctl list-timers jaro-catalog-sync.timer
systemctl show jaro-api -p Environment
journalctl -u jaro-catalog-sync.service -n 20 --no-pager
curl -fsS -o /dev/null -w 'Web HTTP %{http_code}\n' http://127.0.0.1/
```

PC에서 [검색 화면](http://192.168.0.190/)을 열고 색인에 포함된 폰트로 만든 `가` 이미지를 첨부합니다. 검색 결과의 `font_id`를 원본 SHA-256과 대조하면 이름이 같은 폰트도 구별할 수 있습니다.

## 운영 검증 결과

아래는 서버 이전 전인 2026-12-05 한국 시간 기준 검증 기록입니다. 실제 Samba 공유에 Gugi Regular를 등록한 뒤 5분 타이머가 호출하는 수신 서비스를 한 번 직접 실행했습니다. 이후 색인과 서체 목록 반영은 별도 실행 없이 이어졌습니다. [Gugi 공식 배포처](https://fonts.google.com/specimen/Gugi)

| 시각 | 확인 결과 |
|---|---|
| 22:51:36 | Windows에서 Samba에 원본, 라이선스, 목록과 등록 JSON 저장 |
| 22:51:50 | HDFS에 원본 저장. SHA-256 `c0b1f979979cfc309fb2438fa9464f96173353e0c4842cc7a5919658184ed9d3` 일치 |
| 22:52:06 | Structured Streaming 배치 0이 50글자를 증분 Parquet 1개로 저장 |
| 22:52:26 | 1분 타이머가 `service01`의 검색 목록에 Gugi 1행 게시 |
| 서비스 반영 후 | 실제 브라우저에서 `가` 이미지를 첨부만 해 HTTP 200과 Gugi Regular 1위 확인 |

같은 등록으로 수신과 목록 동기화를 다시 실행해도 HDFS 원본, 등록 JSON, 증분 Parquet, 웹 검색 목록 행이 각각 한 개였습니다. 최초 연결 시 증분 폴더가 비어 있는 상태에서도 Spark Connect로 단풍샘물 50글자를 조회했습니다.
