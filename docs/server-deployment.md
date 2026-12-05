# 글자로 서버 구성과 배포 경로

2026년 12월 5일에 확인한 VMware 환경입니다. SSH 계정은 `test`이며 각 VM은 Ubuntu Server 24.04.4 LTS를 사용합니다.

| 호스트 이름 | IP | 역할 | vCPU | RAM | 디스크 |
| --- | --- | --- | ---: | ---: | ---: |
| `service01` | `192.168.0.182` | Nginx, Vue, FastAPI | 1 | 2 GiB | 30 GiB |
| `master01` | `192.168.0.183` | HDFS NameNode, YARN ResourceManager, Spark 작업 제출 | 2 | 4 GiB | 30 GiB |
| `worker01` | `192.168.0.184` | HDFS DataNode, YARN NodeManager, Spark Executor | 4 | 6 GiB | 40 GiB |
| `worker02` | `192.168.0.185` | HDFS DataNode, YARN NodeManager, Spark Executor | 4 | 6 GiB | 40 GiB |

Hadoop과 Spark 설정에도 위 호스트 이름을 사용합니다. HDFS 기본 주소는 `hdfs://master01:8020`입니다.

## 접속 주소

| 용도 | 주소 |
| --- | --- |
| 글자로 웹 | [192.168.0.182](http://192.168.0.182/) |
| 검색 API | `POST http://192.168.0.182/api/search` |
| HDFS NameNode UI | [192.168.0.183:9870](http://192.168.0.183:9870/) |
| YARN ResourceManager UI | [192.168.0.183:8088](http://192.168.0.183:8088/) |

## 필요한 경로

앱과 데이터 폴더는 `jaro`를 사용합니다. 같은 `/opt/jaro` 경로라도 서비스 서버에는 백엔드, 마스터에는 수집기와 배치가 있습니다.

| 위치 | 경로 | 용도 |
| --- | --- | --- |
| `service01` | `/opt/jaro/` | `backend/`, 공통 `batch/` 모듈, `.venv/` |
| `service01` | `/var/www/jaro/` | Vue 빌드. Nginx 사이트 설정은 `/etc/nginx/sites-available/jaro`입니다. |
| `service01` | `/opt/jaro/data/fonts/sources.csv` | 검색에 사용하는 서체 목록 |
| `service01` | `/opt/jaro/data/index/initial/` | 검색에 사용하는 초기 Parquet. 현재 단풍샘물 Regular 1종의 글자 50개가 들어 있습니다. |
| `master01` | `/opt/jaro/` | `batch/`, `crawl/`, 수집기 Python 환경 `.venv/` |
| `master01` | `/opt/jaro/data/fonts/` | 수집용 원본 폰트, 라이선스, `sources.csv` |
| `master01` | `/opt/spark/` | Spark 제출 도구 |
| 마스터·워커 | `/opt/sparkpy/` | Spark 드라이버와 Executor에서 쓰는 Python 환경 |
| 마스터·워커 | `/opt/hadoop/`, `/etc/hadoop/` | Hadoop 실행 파일과 설정 |
| 마스터·워커 | `/var/lib/hadoop/hdfs/` | 마스터의 `namenode/` 메타데이터, 워커의 `datanode/` 블록 |
| 워커 | `/var/lib/hadoop/yarn/` | NodeManager 작업 파일(`local/`)과 로그(`logs/`) |
| HDFS | `/jaro/fonts/collected/` | 배치가 읽는 원본 폰트. 현재 업로드를 기다리는 상태입니다. |
| HDFS | `/jaro/index/<실행시각>/` | 전체 색인 배치가 생성할 Parquet 디렉터리 |
| HDFS | `/spark/4.1.4/jars.zip` | YARN용 Spark JAR 묶음 |

YARN이 워커에 작업 코드를 전달합니다. Nginx는 `/api/` 요청을 `127.0.0.1:8000`의 `jaro-api.service`로 전달합니다.

### 증분 색인을 붙일 때

증분 색인은 아래 경로를 사용합니다. Samba, HDFS 증분 스트림, Spark Connect는 활성화 전입니다.

| 위치 | 경로 | 용도 |
| --- | --- | --- |
| `master01` | `/srv/jaro/` | 신규 폰트 접수 |
| `master01` | `/var/lib/jaro/ingest/` | 수신기 잠금과 처리한 서체 메타데이터 |
| HDFS | `/jaro/fonts/sources.csv` | 최초 전체 색인에 사용한 서체 목록 |
| HDFS | `/jaro/fonts/registrations/` | 새 폰트 등록 JSON |
| HDFS | `/jaro/index/updates/` | 공개된 증분 Parquet |
| HDFS | `/jaro/index/checkpoint/` | 스트림이 다시 시작할 위치 |

수신기와 스트림의 설정은 `deploy/ingest_font_registrations.py`와 `deploy/jaro-font-stream.service`에 있습니다. 서비스가 Spark Connect로 조회하도록 전환해도 `/opt/jaro/data/fonts/sources.csv`를 사용합니다.

## 체험 화면 배포

`frontend/`에서 `npm ci`와 `npm run build`를 실행합니다. `service01`의 `/var/www/jaro/`에 `dist/assets/`를 먼저 복사하고 `dist/index.html`을 마지막에 교체합니다. 체험 이미지의 `가`는 현재 색인과 같은 단풍샘물 Regular로 렌더링했습니다.

## 첫 전체 색인과 서비스 반영

1. 마스터의 `/opt/jaro/data/fonts/`에 검토한 원본 폰트·라이선스·`sources.csv`를 준비합니다. 폰트의 상대 경로를 유지해 HDFS에 올린 뒤 YARN에서 초기 색인을 만듭니다. [서체 수집](./font-collection.md) · [YARN 배치 명령](./batch-indexing.md#yarn에서-실행)
2. 배치가 끝나면 `service01`의 기존 서체 목록과 초기 색인을 백업합니다. API 서비스를 잠시 중지하고 해당 배치의 `sources.csv`와 Parquet 디렉터리를 함께 교체합니다.
3. `jaro-api`를 시작한 뒤 등록된 서체의 캡처로 결과와 미리보기를 확인합니다. 저장소의 서비스 정의는 `deploy/jaro-api.service`입니다. [로컬 실행 및 API](./local-font-search.md)

## 서버 상태 확인

Hadoop 3.5.0과 Spark 4.1.4를 사용합니다. HDFS 복제 수는 2이며 워커별 YARN 할당량은 4 vCore와 4 GiB입니다.

```bash
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export HADOOP_CONF_DIR=/etc/hadoop
systemctl is-active hadoop-namenode hadoop-resourcemanager
/opt/hadoop/bin/hdfs fsck /spark/4.1.4/jars.zip
/opt/hadoop/bin/yarn node -list
```
