# 글자로 시스템 아키텍처와 서버 구성

글자로의 시연 환경은 **VMware VM 4대**로 구성한다. 웹·API 서버 1대와 HDFS·YARN 마스터 1대, 워커 2대를 둔다. 폰트 원본, 서체 정보, 특징 인덱스는 HDFS에 저장한다. 사용자가 글자 캡처와 한글 한 글자를 올리면 FastAPI가 해당 글자의 벡터를 비교해 후보 3개, 미리보기, 공식 배포처를 반환한다. [글자로 프로젝트 요구사항](./korean-font-finder-project.md)

## 시스템 아키텍처

```mermaid
flowchart LR
    Approved["승인된 폰트와 출처"] --> Register["서체 등록 도구"]
    Register --> Input["HDFS<br/>폰트 원본, 서체 정보, 등록 JSON"]
    Input --> Batch["Spark 배치<br/>기존 서체 전체"]
    Input --> Stream["Spark 스트리밍<br/>신규 등록 서체"]
    Batch --> Index["HDFS<br/>Parquet 인덱스와 미리보기"]
    Stream --> Index
    Index --> Sync["완료된 인덱스 동기화"]
    Sync --> API["FastAPI<br/>글자별 검색 인덱스"]
    Browser["사용자 브라우저"] <-->|"이미지와 글자 · 후보 3개"| Web["Nginx · Vue"]
    Web <--> API
```

1. **초기 배치**는 기존 서체마다 공통 글자를 렌더링한다. 글자 비율을 유지해 32×32에 배치하고, 픽셀을 1,024개 숫자로 변환해 초기 인덱스를 만든다.
2. **스트리밍**은 HDFS에서 신규 등록 JSON을 읽어 해당 서체만 처리한다. 등록 도구는 원본 폰트를 저장한 뒤 완성된 JSON을 감시 경로로 옮긴다. 스트리밍 체크포인트도 HDFS에 두고, 같은 `font_id`, `glyph`, `feature_version`의 결과가 재시도에서 중복되지 않게 한다. [Spark Structured Streaming 파일 소스와 복구](https://spark.apache.org/docs/4.1.4/streaming/apis-on-dataframes-and-datasets.html)
3. **인덱스 반영**은 `master-01`에서 완료된 Parquet, 서체 정보, 미리보기를 `service-01`으로 전달하는 방식으로 구성한다. FastAPI는 새 버전의 로딩이 끝나면 메모리 인덱스를 교체한다. 서체명, 스타일, 출처, 라이선스는 HDFS에서 `font_id`에 연결하고, 검색 가능 상태는 FastAPI가 로드한 인덱스 버전을 기준으로 판단한다.
4. **검색**은 사용자 캡처에 인덱싱과 같은 전처리를 적용하고, 입력한 글자에 해당하는 후보만 평균제곱거리로 정렬한다. 후보 점수는 유사도 또는 거리로 표시한다. 스타일 100개와 글자 200개의 1,024차원 벡터를 `float32`로 보관하면 벡터 자체는 약 78 MiB다. [검색 규격과 평가 기준](./korean-font-finder-project.md)

## 서버 구성도

```mermaid
flowchart TB
    Client["사용자와 팀원"] -->|"HTTP 80"| Service
    subgraph Lab["VMware 시연 네트워크"]
        Service["service-01<br/>Nginx · Vue · FastAPI"]
        Master["master-01<br/>NameNode · ResourceManager · Spark 제출"]
        WorkerOne["worker-01<br/>DataNode · NodeManager"]
        WorkerTwo["worker-02<br/>DataNode · NodeManager"]
        Master -->|"인덱스 전달"| Service
        Master <-->|"HDFS · YARN"| WorkerOne
        Master <-->|"HDFS · YARN"| WorkerTwo
        WorkerOne <-->|"HDFS 블록 복제"| WorkerTwo
    end
```

Nginx는 Vue 빌드 파일을 제공하고 API 요청을 같은 VM의 FastAPI `127.0.0.1:8000`으로 전달한다. 사용자는 `service-01`에 접속하고, 서버들은 VMware 시연 네트워크에서 통신한다.

`master-01`에서 `spark-submit --master yarn --deploy-mode cluster`로 배치와 스트리밍을 제출한다. YARN이 워커에 실행 자원을 배정한다. [Spark 4.1.4 YARN 실행 문서](https://spark.apache.org/docs/4.1.4/running-on-yarn.html)

HDFS 복제 수는 **2**로 설정한다. 워커 2대가 DataNode로 등록되면 블록 복사본을 두 워커에 저장할 수 있고, Spark가 두 실행 노드에 작업을 분배하는 모습도 확인할 수 있다. NameNode와 ResourceManager는 각각 단일 프로세스로 구성한다. 같은 물리 PC에서 VM을 실행하면 그 PC가 정지할 때 전체 환경이 함께 중단된다. [HDFS 아키텍처와 데이터 복제](https://hadoop.apache.org/docs/r3.5.0/hadoop-project-dist/hadoop-hdfs/HdfsDesign.html)

## VMware 가상 머신 사양

각 VM에 Ubuntu Server 24.04를 설치하고, Hadoop·Spark를 실행하는 마스터와 워커에 Java 17을 사용한다. VMware의 프로세서 수는 VM마다 **1개**로 두고 프로세서당 코어 수를 표와 같이 설정한다.

| VM | 실행 서비스 | 프로세서당 코어 수 | vCPU | RAM | 가상 디스크 |
| --- | --- | ---: | ---: | ---: | ---: |
| `service-01` | Nginx, Vue, FastAPI | 2 | 2 | 4 GiB | 30 GB |
| `master-01` | HDFS NameNode, YARN ResourceManager, Spark 작업 제출 | 2 | 2 | 4 GiB | 30 GB |
| `worker-01` | HDFS DataNode, YARN NodeManager, Spark 실행 | 4 | 4 | 6 GiB | 40 GB |
| `worker-02` | HDFS DataNode, YARN NodeManager, Spark 실행 | 4 | 4 | 6 GiB | 40 GB |
| **합계** | **VM 4대** | | **12** | **20 GiB** | **140 GB** |

이 사양은 현재 호스트인 물리 12코어·논리 16스레드, RAM 약 32 GiB의 PC에서 시연할 때의 시작값이다. 가상 디스크는 동적 할당 방식으로 생성한다. 워커의 6 GiB 중 YARN 컨테이너에 제공하는 메모리는 워커당 4 GiB부터 시작해 시연 부하를 보고 조정한다. [YARN 자원 설정](https://hadoop.apache.org/docs/r3.5.0/hadoop-yarn/hadoop-yarn-site/ResourceModel.html)

## 시연 순서와 확인 기준

1. VM 4대를 켜고 HDFS에 DataNode 2대, YARN에 NodeManager 2대가 등록됐는지 확인한다.
2. 서체 3종과 공통 글자 1개로 초기 배치를 실행한다. 나중에 등록할 서체에서 미리 준비한 캡처로 웹 검색을 실행하고 기존 후보와 미리보기를 확인한다.
3. Spark 스트리밍을 실행한 상태에서 새 서체를 하나 등록한다. 새 서체의 특징과 미리보기가 생성됐는지 확인한다.
4. 인덱스 갱신 후 같은 캡처와 글자를 다시 검색한다. 전체 배치를 재실행하지 않고 새 서체가 후보에 나타나면 시연 목표를 충족한다.
