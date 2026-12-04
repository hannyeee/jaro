# 한글 서체 수집기

눈누 검색 결과에서 후보를 찾고, 개별 상세 페이지에서 이름과 제작자를 확인합니다. 수집 파일과 라이선스는 제작자의 공식 배포처에서 받습니다. 프로젝트 루트에서 아래 명령을 실행합니다.

```powershell
python -m pip install -r crawl/requirements.txt
python crawl/collect.py discover "단풍샘물"
python crawl/collect.py download crawl/sources.example.json
```

다른 서체를 추가할 때는 `discover` 결과의 눈누 페이지를 열고 제작자와 공식 다운로드 페이지를 확인합니다. 예제 JSON의 항목을 복사해 서체 이름, 제작자, 공식 배포 페이지, TTF·OTF 직접 다운로드 주소, 라이선스 이름과 원문 주소를 채운 뒤 `download`에 전달합니다. 눈누에 표시된 이름과 공식 폰트 이름이 다르면 `noonnu_name`과 `family`를 각각 입력합니다. 폰트 내부 가족명을 함께 확인하려면 `expected_font_family`를 입력합니다. ZIP으로만 제공되는 서체는 제작자가 제공하는 직접 다운로드 주소를 확인하거나 별도로 수집합니다.

네이버 나눔손글씨는 공식 카탈로그와 눈누 검색 결과를 대조해 수집할 수 있습니다. `--page`로 검색 결과 페이지를 바꾸고 `--limit`으로 이번 실행의 최대 신규 파일 수를 지정합니다.

```powershell
python crawl/collect.py collect-naver --page 1 --limit 5
python crawl/collect.py collect-naver --page 2 --limit 5
```

기본 저장 위치는 `data/fonts`입니다. 다른 위치에 결과를 쓰려면 서브 명령 앞에 `--output <폴더>`를 넣습니다. 수집기는 폰트가 열리는지, 한글 글리프가 있는지, 기존 파일과 해시 또는 내부 가족·스타일이 같은지 확인합니다. 원본 파일과 라이선스를 저장한 뒤 `sources.csv`에 눈누·제작사·다운로드·라이선스 주소, 파일 경로와 해시를 기록합니다. 항목이 실패하면 오류를 출력하고 다음 항목을 처리합니다. 실패가 있는 실행의 종료 코드는 1입니다.

눈누에는 공개 검색 한 페이지와 필요한 개별 상세 페이지만 요청하며, `robots.txt`와 요청 간격을 적용합니다. 새 제작자 출처를 등록할 때는 원본 폰트의 라이선스에서 프로젝트 사용 및 공개 미리보기 조건을 확인합니다.

수집기는 로컬 인덱스 스트리밍이 읽을 등록 JSON을 `data/fonts/registrations`에 발행합니다. `python crawl/collect.py enqueue`를 실행하면 등록 JSON이 빠진 항목만 발행합니다. [Spark 스트리밍 실행 방법](./batch-indexing.md#spark-스트리밍으로-신규-서체-추가)

VMware에서 배치로 색인할 때는 원본 폰트를 HDFS에 올리고 `sources.csv`의 상대 경로 구조를 유지합니다. [폰트와 인덱스 배포 경로](./server-deployment.md#프로젝트-코드와-폰트-배포)
