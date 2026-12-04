# 글자로 시스템 아키텍처와 서버 구성

글자로의 시연 환경은 VMware VM 4대로 구성합니다. 서비스 서버 1대가 웹과 검색 API를 제공하고, HDFS·YARN 마스터 1대와 워커 2대가 폰트 저장과 인덱싱을 맡습니다. 서비스는 배치가 끝난 뒤 전달받은 인덱스와 서체 목록으로 검색합니다. [서버 구성 및 설치 기록](./server-deployment.md)

## 시스템 아키텍처

```mermaid
flowchart LR
    Approved["승인된 폰트와 출처"] --> Collector["서체 수집기"]
    Collector --> Fonts["HDFS 원본 폰트"]
    Collector --> Catalog["sources.csv"]
    Fonts --> Batch["Spark 초기 배치 · YARN"]
    Catalog --> Batch
    Batch --> Index["HDFS 초기 Parquet"]
    Index --> Local["서비스 VM의 로컬 검색 데이터"]
    Catalog --> Local
    Local --> API["FastAPI · PyArrow"]
    Browser["사용자 브라우저"] <-->|"이미지와 글자 · 후보 최대 3개"| Web["Nginx · Vue"]
    Web <--> API
```

1. **수집**은 공식 배포처의 폰트 원본과 라이선스를 저장하고, `sources.csv`에 상대 경로, SHA-256, 서체명, 스타일, 공식 출처를 기록합니다. 배치가 읽을 원본 폰트는 HDFS의 `/kingsejong/fonts/collected`에 올립니다. [한글 서체 수집기](./font-collection.md)
2. **초기 배치**는 `master-01`의 `sources.csv`와 HDFS의 폰트를 읽어, 기본 한글 음절 34개를 32×32 픽셀로 정규화합니다. 결과인 특징 벡터를 HDFS의 초기 Parquet에 저장합니다. [YARN에서 배치 실행](./batch-indexing.md#yarn에서-실행)
3. **배포**는 배치 결과와 그 배치에 사용한 `sources.csv`를 `service-01`의 `/opt/kingsejong/data/index/initial`과 `/opt/kingsejong/data/fonts/sources.csv`에 함께 반영하는 방식입니다. [배포 경로](./server-deployment.md#프로젝트-코드와-폰트-배포)
4. **검색**은 요청마다 로컬 CSV와 Parquet을 읽습니다. 입력한 글자의 벡터를 평균제곱거리로 비교해 서체 가족별로 가장 가까운 스타일을 고르고, 최대 3개 후보의 미리보기를 저장된 벡터에서 PNG로 만듭니다. [검색 API와 응답](./local-font-search.md#api)

### 신규 서체의 로컬 증분 인덱싱

로컬 Spark 스트리밍은 수집기가 발행한 등록 JSON을 감시하고 새 서체의 특징만 계산합니다. 등록 파일, 체크포인트, 증분 출력은 실행 PC의 파일시스템에 둡니다. 웹에 반영할 때는 완료된 증분과 갱신한 `sources.csv`를 서비스 VM에 함께 복사합니다. [Spark 스트리밍 실행 방법](./batch-indexing.md#spark-스트리밍으로-신규-서체-추가)

## 서버 구성도

```mermaid
flowchart TB
    Client["사용자와 팀원"] -->|"HTTP 80"| Service
    subgraph Lab["VMware 시연 네트워크"]
        Service["service-01 · 192.168.0.182<br/>Nginx · Vue · FastAPI"]
        Master["master-01 · 192.168.0.183<br/>NameNode · ResourceManager · Spark 제출"]
        WorkerOne["worker-01 · 192.168.0.184<br/>DataNode · NodeManager"]
        WorkerTwo["worker-02 · 192.168.0.185<br/>DataNode · NodeManager"]
        Master -->|"완료된 인덱스와 sources.csv"| Service
        Master <-->|"HDFS · YARN"| WorkerOne
        Master <-->|"HDFS · YARN"| WorkerTwo
        WorkerOne <-->|"HDFS 블록 복제"| WorkerTwo
    end
```

Nginx는 `/var/www/kingsejong`의 Vue 빌드를 제공하고 `/api/` 요청을 같은 VM의 FastAPI `127.0.0.1:8000`으로 전달합니다. [접속 주소](./server-deployment.md#접속-주소)

`master-01`에서 초기 배치를 `spark-submit --master yarn --deploy-mode client`로 제출합니다. 드라이버는 마스터에서 CSV를 읽고, YARN이 워커에 Executor 실행 자원을 배정합니다. [배치 실행 명령](./batch-indexing.md#yarn에서-실행) · [Spark 4.1.4 YARN 실행 문서](https://spark.apache.org/docs/4.1.4/running-on-yarn.html)

HDFS 복제 수는 **2**이고, 워커마다 YARN에 **4 vCore와 4 GiB**를 제공합니다. NameNode와 ResourceManager는 각각 하나씩 `master-01`에서 실행합니다. [서버별 설치 기록](./server-deployment.md#서버별-설치)

## VMware 가상 머신 사양

VM 4대는 Ubuntu Server 24.04.4 LTS를 사용합니다. 아래는 설치를 마친 VM의 실제 할당량입니다. [IP와 루트 볼륨 정보](./server-deployment.md#vm-사양)

| VM | 실제 vCPU | 실제 RAM | 가상 디스크 |
| --- | ---: | ---: | ---: |
| `service-01` | 1 | 2 GiB | 30 GiB |
| `master-01` | 2 | 4 GiB | 30 GiB |
| `worker-01` | 4 | 6 GiB | 40 GiB |
| `worker-02` | 4 | 6 GiB | 40 GiB |
| **합계** | **11** | **18 GiB** | **140 GiB** |

`service-01`의 설계 사양은 2 vCPU와 4 GiB RAM입니다. 실제 할당량으로 배포했으며 증설할 경우 VMware에서 조정합니다.

## 시연 순서와 확인 기준

1. HDFS에 DataNode 2대, YARN에 NodeManager 2대가 등록됐는지 확인합니다. [서버 상태 확인](./server-deployment.md#프로젝트-코드와-폰트-배포)
2. 초기 배치 결과와 서체 목록을 서비스에 반영합니다. 나중에 추가할 서체의 한 글자 캡처를 준비해 기존 후보와 미리보기를 확인합니다.
3. 초기 인덱스와 서체 원본이 준비된 환경에서 로컬 Spark 스트리밍을 실행하고, 새 서체를 수집합니다. 신규 특징이 증분 Parquet에 기록됐는지 확인합니다.
4. 완료된 증분과 새 서체 목록을 서비스에 반영한 뒤 같은 캡처와 글자로 다시 검색합니다. 전체 배치를 재실행하지 않고 새 서체가 후보에 나타나는지 확인합니다.
