# Kafka 기반 이미지 검색 개선 계획

이미지 업로드와 글꼴 검색을 분리해, 사용자가 이미지를 올리면 FastAPI가 작업 ID를 반환하고 검색 결과가 준비되면 Vue가 화면에 표시하도록 개선한다. 현재 FastAPI의 단일·다중 검색은 요청 안에서 글자 마스크 특징 추출과 폰트 색인 조회를 모두 수행한다. 검색 워커는 기존 `capture_feature()`, 단일·다중 검색 함수와 Spark Connect·Parquet 색인을 재사용한다. [검색 API](../backend/api/font_search.py) · [검색 로직](../backend/search/font_search.py) · [현재 요청 형식](./local-font-search.md)

## Kafka 적용 후 전체 시스템 아키텍처

서버 이전 후의 구성이다. `service-01`에서 이미지 검색을 접수하고, `kafka-01`이 이벤트를 검색 워커에 전달한다. 검색 워커는 `master01`의 Spark Connect를 통해 HDFS의 폰트 색인을 조회한다. [서버 구성과 배포](./server-deployment.md)

[Excalidraw에서 전체 아키텍처 보기](https://excalidraw.com/#json=yby93VaqMgNlU8HIFuyCT,D0yUZZQmgwgtbkLkBAfKOQ) · [편집용 Excalidraw 원본](./assets/jaro-kafka-architecture.excalidraw)

![글자로 전체 아키텍처. service-01이 Kafka로 검색 작업을 전달하고 로컬 Parquet 색인으로 검색한다. 새 HDFS로 이전한 뒤 사용할 Spark Connect 경로는 점선으로 표시했다.](./assets/jaro-kafka-architecture.svg)

<details>
<summary>Mermaid 원본</summary>

```mermaid
flowchart TB
    Browser["사용자 브라우저 · Vue / OCR"]

    subgraph Service["service-01 · 192.168.0.190"]
        Nginx["Nginx · Vue 제공 / API 프록시"]
        API["FastAPI"]
        Images[("업로드 이미지")]
        DB[("SQLite · 작업 상태 / 결과 / 발행 대기 이벤트")]
        Publisher["이벤트 발행기"]
        SearchWorker["Python 검색 워커 · 글자 특징 추출 / 유사도 계산"]
        Snapshot[("이전 중 사용 · 로컬 Parquet과 폰트 원본")]
    end

    subgraph KafkaVM["kafka-01 · 192.168.0.181"]
        Broker["Kafka 3.9.2 · 9092<br/>jaro.image-uploaded.v1"]
        ZK["ZooKeeper · 127.0.0.1:2181"]
        Broker -.->|브로커·토픽 메타데이터| ZK
    end

    subgraph Master["master01 · 192.168.0.191"]
        Connect["Spark Connect · 검색용 색인 조회"]
        Ingest["폰트 수집 · Samba 수신"]
        Indexer["Spark 초기 배치 / 증분 스트리밍"]
        HDFS[("HDFS · 폰트 원본 / 등록 JSON / Parquet 색인")]
    end

    subgraph HadoopWorkers["Hadoop / YARN 워커"]
        W1["worker01 · 192.168.0.192<br/>HDFS DataNode / YARN NodeManager"]
        W2["worker02 · 192.168.0.193<br/>HDFS DataNode / YARN NodeManager"]
    end

    Browser <-->|이미지 업로드 / 202와 작업 ID / 결과 폴링| Nginx
    Nginx <--> API
    API -->|이미지 저장| Images
    API <-->|작업 접수 / 결과 조회| DB
    DB -->|미발행 이벤트| Publisher
    Publisher -->|작업 ID와 이미지 저장 키| Broker
    Broker -->|검색 작업 전달| SearchWorker
    Images -->|이미지 읽기| SearchWorker
    SearchWorker -->|결과 저장| DB
    SearchWorker -->|이전 중 로컬 색인 조회| Snapshot
    SearchWorker -.->|색인 이전 완료 후 SSH 터널로 조회| Connect
    Connect -->|Parquet 읽기| HDFS
    Ingest -->|폰트와 등록 JSON 저장| HDFS
    HDFS -->|폰트와 등록 정보 읽기| Indexer
    Indexer -->|특징 색인 저장| HDFS
    Indexer -->|YARN 색인 작업| W1
    Indexer -->|YARN 색인 작업| W2
    HDFS --- W1
    HDFS --- W2
```

</details>

발행기와 검색 워커의 Kafka 접속 주소는 `192.168.0.181:9092`다. Kafka 브로커는 같은 VM의 ZooKeeper에 `127.0.0.1:2181`로 접속한다. 그림의 Spark Connect 경로는 HDFS 색인 이전 완료 후 구성이다. 이전 중에는 검색 워커가 이전 HDFS에서 읽기 전용으로 복사한 로컬 Parquet을 조회한다. [HDFS 이전 중 검색 데이터](./server-deployment.md#hdfs-이전-중-검색-데이터)

## 이미지 검색 처리 흐름

1. FastAPI는 업로드 입력을 검증하고 이미지 저장을 마친다. 검색 작업과 Kafka에 보낼 이벤트를 같은 DB 트랜잭션에 저장한 뒤 `202 Accepted`를 반환한다.
2. 발행 프로세스는 DB의 미발행 이벤트를 Kafka에 전송하고, 브로커의 확인을 받은 뒤 발행 완료를 기록한다. 이 트랜잭셔널 아웃박스 방식으로 Kafka가 일시 중단되어도 접수된 작업을 복구 후 이어서 발행할 수 있다.
3. 검색 워커는 이벤트를 소비하고 저장된 이미지를 읽어 특징 추출과 검색을 실행한다. 작업 결과나 최종 실패를 DB에 저장한 뒤 Kafka 오프셋을 커밋한다.
4. Vue는 작업 ID로 상태를 조회하고 검색 중, 후보 목록, 실패 메시지를 표시한다. 최초 구현은 1초 간격 폴링으로 시작한다. 결과 표시 지연이나 조회 요청량이 문제가 되면 SSE를 검토한다.

## API와 이벤트 계약

| 항목 | 계획 |
| --- | --- |
| 단일 검색 접수 | `POST /api/search/jobs`에 `image`와 선택 필드 `glyph`를 전송한다. |
| 다중 검색 접수 | `POST /api/search/jobs/multi`에 순서가 대응하는 `image`와 `glyph`를 반복 전송한다. 최대 16쌍, 전체 이미지 용량 최대 10 MiB를 적용한다. |
| 접수 응답 | `202 Accepted`와 `{"job_id":"…","status":"queued"}`를 반환한다. 파일 크기와 폼 검증 등 접수 단계에서 발견한 오류는 기존 HTTP 오류 응답을 사용한다. |
| 작업 조회 | `GET /api/search/jobs/{job_id}`는 `queued`, `processing`, `succeeded`, `failed` 중 하나를 반환한다. 존재하지 않는 작업은 `404`를 반환한다. |
| 검색 결과 | `succeeded`는 `result`에 기존 후보 응답을 담는다. `failed`는 `error`에 오류 코드와 사용자용 메시지를 담는다. 이미지 특징을 추출하는 단계에서 발견한 입력 오류도 이 형식으로 반환한다. |
| Kafka 메시지 | 토픽은 `jaro.image-uploaded.v1`, 메시지 키는 `job_id`다. 페이로드에는 `event_id`, `job_id`, 검색 유형, 이미지 저장 키와 글자 목록을 담는다. 다중 검색은 이미지와 글자의 순서를 보존한다. |

Vue는 한 번에 하나의 상태 조회를 보내고, 최종 상태에 도달하거나 다른 이미지를 선택하면 폴링을 중단한다. 조회가 시간 제한에 도달하면 안내를 표시하고 같은 작업 ID를 다시 조회할 수 있게 한다. 기존 `AbortController`, 후보 렌더링, 다중 검색에서 단일 글자 검색으로 이어지는 대체 흐름을 재사용한다. [Vue 검색 흐름](../frontend/src/App.vue)

## 저장과 장애 복구

- `service-01`의 API·발행기·검색 워커는 `/var/lib/jaro/search-jobs` 아래의 이미지 디렉터리와 SQLite를 공유한다. `kafka-01`은 Kafka 브로커 한 대와 ZooKeeper 한 대를 실행한다. 워커를 다른 호스트에 배치할 때는 공유 이미지 저장소와 서버형 DB가 필요하다.
- `job_id`를 DB 기본 키로 두고, 같은 메시지가 재전달되면 완료된 작업의 결과를 재사용한다. 워커가 `processing` 상태에서 종료되면 재전달된 미완료 작업을 다시 처리할 수 있어야 한다. [Apache Kafka 메시지 전달 방식](https://kafka.apache.org/41/design/design/#message-delivery-semantics)
- Spark 연결 같은 일시 오류는 제한 횟수만큼 재시도한다. 잘못된 이미지와 같이 다시 실행해도 해결되지 않는 오류, 또는 재시도를 소진한 작업은 `failed`로 기록한다. 진행 중인 작업의 이미지는 처리에 계속 사용할 수 있도록 보관하고, 완료 작업의 보관 기간은 배포 전에 정한다.

## 배포와 검증

- `kafka-01`은 Kafka 3.9.2 ZooKeeper 모드로 실행한다. `jaro.image-uploaded.v1`은 파티션 1개, 복제 계수 1, 보관 기간 24시간이다. Kafbat UI에서 토픽과 소비 그룹을 확인한다. [Kafbat UI](http://192.168.0.181:8080/)
- `service-01`에서 Nginx는 FastAPI의 로컬 `8001` 포트로 요청을 전달한다. API와 `jaro-search@publisher`, `jaro-search@worker`는 `/opt/jaro/search-current`의 같은 릴리스와 `/etc/jaro/search-jobs.env`를 사용한다. 워커의 소비 그룹은 `jaro-image-search-v1`이다. [서비스 웹](http://192.168.0.190/)
- 2026-12-09 `service-01`에서 단풍샘물 `가` 이미지로 단일·다중 검색 모두 `202` 접수, Kafka 발행 기록, `succeeded` 상태를 확인했다. 두 요청에서 단풍샘물이 1위였고, 단일 미리보기 API는 PNG를 반환했다. Vue 빌드와 검색 작업 자동화 테스트 3개도 통과했다. [검증용 이미지](../frontend/src/assets/sample-maple-saemmul-ga.png) · [자동화 테스트](../backend/test_search_jobs.py)

프로젝트 루트에서 다음 명령으로 검색을 접수한 뒤 상태를 확인할 수 있다. 아직 처리 중이면 두 번째 명령을 다시 실행한다.

```powershell
$jaroJob = curl.exe -fsS -F "image=@frontend/src/assets/sample-maple-saemmul-ga.png" --form-string "glyph=가" http://192.168.0.190/api/search/jobs | ConvertFrom-Json
curl.exe -fsS "http://192.168.0.190/api/search/jobs/$($jaroJob.job_id)"
```

## 완료 기준

- 단일·다중 검색에서 업로드 접수부터 결과 표시까지 동작한다. 동일 이미지와 색인에서 기존 후보 순위와 다중 검색의 비교 글자 수가 일치한다.
- Kafka 중단 중에 접수한 작업은 브로커 복구 후 처리된다. 워커를 처리 중이나 결과 저장 직후에 재시작해도 작업은 최종 상태가 되며 중복 결과가 생기지 않는다.
- 크기 초과와 잘못된 입력, 일시 오류 재시도, 최종 실패를 화면에서 확인할 수 있다. 다른 이미지로 바꾸면 기존 조회가 중단된다.
- 동일한 이미지·색인·동시 요청 조건에서 개선 전후의 p50·p95를 기록한다. 첫 지표는 업로드 시작부터 HTTP 응답까지의 시간이고, 두 번째 지표는 업로드 시작부터 화면에 후보가 표시될 때까지의 시간이다. 개선 전 HTTP 응답은 후보를 포함하고 개선 후 HTTP 응답은 작업 접수를 뜻하므로, 실제 결과 표시 시간도 별도로 비교한다.
