# 글자로 서버 구성 및 설치 기록

2026년 12월 4일 기준 VMware 시연 환경입니다. 네 VM 모두 Ubuntu Server 24.04.4 LTS를 실행하며, SSH 계정은 `test`입니다.

## VM 사양

| VM | IP | 실제 vCPU | 실제 할당 RAM | 가상 디스크 | 루트 LVM 확장 후 |
| --- | --- | ---: | ---: | ---: | ---: |
| `service-01` | `192.168.0.182` | 1 | 2 GiB | 30 GiB | 28.22 GiB |
| `master-01` | `192.168.0.183` | 2 | 4 GiB | 30 GiB | 28.22 GiB |
| `worker-01` | `192.168.0.184` | 4 | 6 GiB | 40 GiB | 38.22 GiB |
| `worker-02` | `192.168.0.185` | 4 | 6 GiB | 40 GiB | 38.22 GiB |
| 합계 | VM 4대 | 11 | 18 GiB | 140 GiB | 132.88 GiB |

네 VM 모두 `/dev/sda3`의 파티션과 LVM 물리 볼륨을 확장한 뒤, 볼륨 그룹의 남은 공간을 `/dev/ubuntu-vg/ubuntu-lv`와 루트 ext4 파일시스템에 반영했습니다. 루트 논리 볼륨은 이전에 모두 10 GiB였습니다.

`service-01`의 설계 사양은 2 vCPU와 4 GiB RAM입니다. 실제 사양으로 배포했으며, CPU와 RAM을 조정하려면 해당 VM을 실행하는 컴퓨터에서 VMware 설정을 변경해야 합니다. [설계 사양](./korean-font-finder-architecture.md#vmware-가상-머신-사양)

## 서버별 설치

| VM | 설치 및 실행 구성 | 자동 시작 서비스 |
| --- | --- | --- |
| `service-01` | Nginx 1.24.0, Node.js 22.23.5, npm 10.9.9, Vue 3.5.47, Python 3.12.3, FastAPI 0.165.1, Uvicorn 0.55.0, PyArrow 26.0.1 | `nginx`, `kingsejong-api` |
| `master-01` | OpenJDK 17.0.21.1, Hadoop 3.5.0의 HDFS NameNode·YARN ResourceManager, Spark 4.1.4, Python 3.12.3, 글자로 배치 코드와 서체 수집기 | `hadoop-namenode`, `hadoop-resourcemanager` |
| `worker-01` | OpenJDK 17.0.21.1, Hadoop 3.5.0의 HDFS DataNode·YARN NodeManager, Spark Executor 실행용 Python 3.12.3 환경 | `hadoop-datanode`, `hadoop-nodemanager` |
| `worker-02` | OpenJDK 17.0.21.1, Hadoop 3.5.0의 HDFS DataNode·YARN NodeManager, Spark Executor 실행용 Python 3.12.3 환경 | `hadoop-datanode`, `hadoop-nodemanager` |

마스터에서 Spark 작업을 제출하면 YARN이 워커에서 Executor를 실행합니다. HDFS 복제 수는 2이며, YARN에 제공하는 워커당 자원은 4 vCore와 4 GiB입니다. Spark 실행용 Python 환경에는 마스터와 워커 모두 Pillow 12.3.0, freetype-py 2.5.1, filelock 3.32.7을 설치했습니다.

## 접속 주소

| 용도 | 주소 |
| --- | --- |
| 글자로 웹 | [http://192.168.0.182/](http://192.168.0.182/) |
| 글꼴 검색 API | `POST http://192.168.0.182/api/search` |
| HDFS NameNode UI | [http://192.168.0.183:9870/](http://192.168.0.183:9870/) |
| YARN ResourceManager UI | [http://192.168.0.183:8088/](http://192.168.0.183:8088/) |
| HDFS 클라이언트 접속 | `hdfs://master-01:8020` |

Nginx는 `/var/www/kingsejong`의 Vue 빌드를 제공하고 `/api/` 요청을 같은 VM의 `127.0.0.1:8000`으로 전달합니다.

## 주요 경로

| 위치 | 경로 | 용도 |
| --- | --- | --- |
| 서비스 | `/opt/kingsejong` | FastAPI 소스, Python 가상 환경, 검색 인덱스와 서체 목록 |
| 서비스 | `/etc/nginx/sites-available/kingsejong` | 정적 파일과 API 프록시 설정 |
| 마스터·워커 | `/opt/hadoop`, `/etc/hadoop` | Hadoop 실행 파일과 HDFS·YARN 설정 |
| 마스터·워커 | `/var/lib/hadoop-hdfs`, `/var/lib/hadoop-yarn` | HDFS 메타데이터·블록과 YARN 로컬 데이터 |
| 마스터·워커 | `/opt/kingsejong-spark-python` | PySpark 작업에서 공통으로 쓰는 Python 환경 |
| 마스터 | `/opt/spark`, `/opt/kingsejong` | Spark 제출 도구, 프로젝트 배치·수집 코드 |
| HDFS | `/spark/4.1.4/jars.zip` | YARN이 각 컨테이너에 전달하는 Spark JAR 묶음 |

## 프로젝트 코드와 폰트 배포

로컬 `kingsejong` 폴더의 `app/`과 Vue 빌드는 서비스 VM에, `batch/`와 `crawl/`은 마스터 VM에 배포했습니다. 서비스 API가 사용하는 `batch/`의 공통 Python 모듈도 서비스 VM에 배포했습니다. 로컬에서 코드를 변경하면 해당 VM에 다시 배포합니다. 워커의 작업 파일은 YARN이 실행 시 배포합니다.

다른 컴퓨터에 있는 폰트는 먼저 마스터로 복사합니다.

```powershell
scp .\example.ttf test@192.168.0.183:/home/test/
ssh test@192.168.0.183
```

마스터에서 폰트를 HDFS의 `/kingsejong/fonts/collected`에 올립니다. 아래 예시는 `sources.csv`의 `file` 값이 `example.ttf`인 경우입니다.

```bash
hdfs dfs -mkdir -p /kingsejong/fonts/collected
hdfs dfs -put ~/example.ttf /kingsejong/fonts/collected/example.ttf
hdfs dfs -ls /kingsejong/fonts/collected/example.ttf
```

검색에 사용할 때는 `/home/test/sources.csv`에 HDFS 폰트 루트 기준 상대 경로인 `file`, 원본의 `sha256`, 서체 이름과 공식 출처를 기록합니다. `file`에 `collected/`가 포함된 목록은 배치의 폰트 루트를 한 단계 위인 `/kingsejong/fonts`로 지정합니다. Spark 배치가 만든 Parquet와 해당 `sources.csv`를 서비스의 `/opt/kingsejong/data/index/initial`과 `/opt/kingsejong/data/fonts/sources.csv`에 함께 반영해야 웹 검색에 나타납니다. [배치 실행 방법](./batch-indexing.md#yarn에서-실행)

## 검증 결과

마스터에서 등록 노드와 서비스 상태를 확인할 수 있습니다.

```bash
ssh test@192.168.0.183
systemctl is-active hadoop-namenode hadoop-resourcemanager
sudo -u hdfs env HADOOP_CONF_DIR=/etc/hadoop /opt/hadoop/bin/hdfs dfsadmin -report
/opt/hadoop/bin/yarn node -list -all
```

- 네 VM의 역할별 systemd 서비스가 실행 중이며 부팅 시 자동 시작하도록 설정했습니다.
- HDFS에 DataNode 2대가 등록됐고, YARN에 NodeManager 2대가 `RUNNING` 상태로 등록됐습니다.
- YARN 클러스터 모드에서 Spark 색인 작업이 `SUCCEEDED`로 종료됐습니다. 워커 두 대에서 Executor가 실행됐고, HDFS 인덱스 데이터 블록의 정상 복제본 2개를 확인했습니다. 배치 코드는 `spark-submit`으로 실행할 때 제출 명령의 Spark 마스터 설정을 따르도록 수정했습니다. [YARN 작업 기록](http://192.168.0.183:8088/cluster/app/application_1796366202218_0003)
- 예제 서체 단풍샘물 1종의 한글 34음절을 색인하고 HDFS의 Parquet와 서체 목록을 서비스 VM에 반영했습니다. 웹 검색 API에 `가` 이미지를 전송해 HTTP 200, 단풍샘물 1위와 미리보기를 확인했습니다.
- 클라이언트에서 Vue 페이지, JavaScript, CSS와 Hadoop 관리 화면의 HTTP 200 응답을 확인했습니다.
