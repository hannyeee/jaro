# 글자로

한글 이미지를 올리면 등록된 글꼴에서 닮은 서체 가족을 최대 3개 보여줍니다. 후보마다 글자 미리보기와 공식 배포처 링크를 제공합니다.

수집기는 공식 배포처에서 폰트와 라이선스를 가져옵니다. Spark는 `가`, `한` 같은 기본 목록의 글자 50개를 폰트별로 색인합니다. FastAPI는 업로드 이미지에서 글자 모양을 추출해 색인과 비교합니다. Vue는 브라우저에서 OCR로 찾은 여러 글자의 결과를 종합할 수 있습니다. [검색에 사용하는 글자 목록](batch/common_glyphs.txt)

`backend/`에는 FastAPI 진입점과 검색 코드가 있습니다. `frontend/`, `batch/`, `crawl/`, `deploy/`, `evaluation/`은 웹 화면, 인덱싱, 수집, 배포, 정확도 평가를 맡습니다.

| 문서 | 내용 |
| --- | --- |
| [서버 구성과 배포 경로](docs/server-deployment.md) | VM 호스트 이름과 IP, 현재 설치 상태, 첫 전체 색인에 필요한 경로 |
| [Spark 인덱싱](docs/batch-indexing.md) | 로컬 및 YARN 초기 색인, 로컬 증분 색인 |
| [서체 수집](docs/font-collection.md) | 출처·라이선스 확인, 다운로드, 자동 실행 |
| [로컬 글꼴 검색](docs/local-font-search.md) | FastAPI·Vue 실행, 검색 API |
| [검색 정확도 평가](docs/font-search-evaluation.md) | 평가 실행, Top-1·Top-3, 결과 파일 |
