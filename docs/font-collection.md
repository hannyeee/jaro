# 한글 서체 수집기

## 운영 색인과 분리한 후보 수집

마스터의 `/home/test/jaro-staging-crawl/run-staging-daily.sh`는 한국 시간 매일 06:00에 `test` 계정으로 실행됩니다. 승인 목록 `sources.staging.json`에서 하루 최대 20파일을 `/srv/jaro/raw-staging`으로 받습니다. 눈누 상세 페이지의 이름과 제작사를 확인하고 공식 배포처의 OFL 1.1 원문을 함께 저장합니다. 이미 받은 배포 URL은 ETag 또는 Last-Modified를 비교해, 변경된 응답만 다시 검증하고 새 파일 해시로 저장합니다. 해당 헤더가 없는 배포처는 기존 파일을 반복 다운로드하지 않습니다.

원본은 Windows에서 `\\192.168.0.183\jaro-ingest\raw-staging`으로 볼 수 있습니다. `inventory/noonnu-unmatched.csv`는 사이트맵과 운영 목록을 대조한 미등록 후보이고, `inventory/noonnu-delta.csv`는 이전 실행 이후 추가·수정·삭제된 상세 페이지입니다. 사이트맵의 변경일은 검토 신호이며, 원본 배포 파일 변경 여부는 제작사 쪽에서 별도로 확인합니다. 미검토 후보는 다운로드 목록에 자동 추가하지 않습니다.

로그는 `/var/lib/jaro/crawl/staging-daily.log`에 남습니다. 운영 수신기는 `/srv/jaro/registrations`만 처리합니다. 스테이징 아래 `collected/<SHA-256>/`와 `registrations/`는 검토용이라 HDFS나 운영 색인에 자동 반영되지 않습니다.

마스터에서 승인 목록 전체를 수동으로 한 번 처리할 때는 아래 명령을 사용합니다. `all`은 신규 파일 수 제한을 적용하지 않습니다. 기존 예약 실행은 하루 20파일을 유지합니다.

```sh
cd /home/test/jaro-staging-crawl
flock /srv/jaro/raw-staging/.staging-daily.lock /bin/sh stage-reviewed-fonts.sh sources.staging.json all
```

`review_noonnu.py`는 미검토 상세 페이지의 서체명·제작사·다운로드 링크를 수집하고 결과를 저장합니다. 같은 결과 파일로 재실행하면 변경이 없는 성공 페이지를 건너뜁니다. 제작사가 제공하는 원본 주소와 라이선스는 별도로 확인해 승인 목록에 추가합니다.

2026년 12월 7일 KST에 기존 RAW 원본 24파일을 SHA-256으로 대조했습니다. 6파일은 이미 운영에 등록돼 있었고, 공식 OFL 1.1 원문을 확인한 나머지 18파일을 등록해 파일당 52개 음절을 색인했습니다. 이후 눈누 검토 대기 목록에서 주아체와 도현체를 새로 승인했습니다. 두 원본을 수집하면서 RAW는 26파일이 됐고, 두 파일 모두 운영에 등록해 각각 52자를 색인했습니다.

이어 남은 눈누 상세 페이지 1,132개를 오류 없이 모두 수집했습니다. 확보한 1,132개 다운로드 링크는 눈누 경유 주소입니다. 제작사 배포 주소와 OFL 1.1 원문을 별도로 확인한 12페이지를 승인 목록에 추가했으며, 나머지 1,120페이지는 공식 배포처와 라이선스 검토 대기입니다. 승인 목록 전체를 개수 제한 없이 실행한 결과 RAW 원본은 TTF·OTF 77파일(19개 서체 가족)입니다. D2Coding 배포본의 4개 스타일은 운영 목록의 내부 서체명과 스타일에 일치해 건너뛰었습니다. 신규 등록한 51파일 모두 HDFS 증분 색인과 운영 검색 카탈로그에 반영됐습니다. 운영 검색 카탈로그는 203파일(127개 서체 가족)입니다.

눈누 검색 결과에서 후보를 찾고, 개별 상세 페이지에서 이름과 제작자를 확인합니다. 수집 파일과 라이선스는 제작자의 공식 배포처에서 받습니다. 프로젝트 루트에서 아래 명령을 실행합니다.

```powershell
python -m pip install -r crawl/requirements.txt
python crawl/collect.py discover "단풍샘물"
python crawl/collect.py download crawl/sources.example.json
```

다른 서체를 추가할 때는 `discover` 결과의 눈누 페이지를 열고 제작자와 공식 다운로드 페이지를 확인합니다. 예제 JSON의 항목을 복사해 서체 이름, 제작자, 공식 배포 페이지, TTF·OTF·ZIP 직접 다운로드 주소, 라이선스 이름과 원문 주소를 채운 뒤 `download`에 전달합니다. ZIP 안의 TTF·OTF는 같은 가족 아래 굵기별로 등록합니다. 눈누에 표시된 이름과 공식 폰트 이름이 다르면 `noonnu_name`과 `family`를 각각 입력합니다. 폰트 내부 가족명을 함께 확인하려면 `expected_font_family`를 입력합니다.

ZIP은 폴더 깊이와 상관없이 탐색하며, 중첩된 ZIP은 3단계까지 읽습니다. 한글 레거시 파일명을 보정하고 숨김 파일과 `__MACOSX` 항목을 건너뜁니다. 같은 내부 가족과 스타일의 TTF·OTF가 함께 있으면 TTF를 먼저 선택합니다. 폰트별로 가장 가까운 상위 폴더의 라이선스 파일을 `collected/<SHA-256>/licenses/`에 보관하고, 공식 출처와 첨부 정보는 기존 `LICENSE.txt`에 기록합니다. Spark가 읽는 `sources.csv`와 등록 JSON은 기존 형식을 사용합니다.

네이버 나눔손글씨는 공식 카탈로그와 눈누 검색 결과를 대조해 수집할 수 있습니다. `--page`로 검색 결과 페이지를 바꾸고 `--limit`으로 이번 실행의 최대 신규 파일 수를 지정합니다.

```powershell
python crawl/collect.py collect-naver --page 1 --limit 5
python crawl/collect.py collect-naver --page 2 --limit 5
```

기본 저장 위치는 `data/fonts`입니다. 다른 위치에 결과를 쓰려면 서브 명령 앞에 `--output <폴더>`를 넣습니다. 수집기는 폰트가 열리는지, 한글 글리프가 있는지, 기존 파일과 해시 또는 내부 가족·스타일이 같은지 확인합니다. 원본 파일과 라이선스를 저장한 뒤 `sources.csv`에 눈누·제작사·다운로드·라이선스 주소, 파일 경로와 해시를 기록합니다. 항목이 실패하면 오류를 출력하고 다음 항목을 처리합니다. 실패가 있는 실행의 종료 코드는 1입니다.

눈누에는 공개 검색 한 페이지와 필요한 개별 상세 페이지만 요청하며, `robots.txt`와 요청 간격을 적용합니다. 새 제작자 출처를 등록할 때는 원본 폰트의 라이선스에서 프로젝트 사용 및 공개 미리보기 조건을 확인합니다.

신규 `sources.csv` 행에는 제작사명(`manufacturer`), UTC 수집 시각(`collected_at`), 성공 상태(`status`)가 저장됩니다. 기존 행의 과거 수집 시각은 확인된 값이 없어 빈 값으로 유지됩니다. `crawl_state.json`에는 URL별 성공·대기·실패·수동 확인 상태와 마지막 시도 시각을 기록합니다. ZIP의 폰트 하나가 깨져도 나머지 유효한 폰트는 수집하고 실패 파일 경로를 기록합니다. 한도에 도달하면 남은 파일은 다음 같은 종류의 실행에서 이어서 처리합니다. 실패 항목은 재시도하며 세 번째 실패 후 `manual_review`로 전환합니다. 원인을 해결한 뒤 `python crawl/collect.py retry-manual "<다운로드 URL>"`을 실행하면 재시도 대기열로 돌아갑니다.

## 하루 1회 자동 실행

Windows에서는 프로젝트 루트에서 아래 명령으로 이 PC의 로컬 시각 오전 9시에 수집하도록 등록합니다. 승인된 수집 URL을 별도 파일에서 관리하면 `register-daily.ps1`에 `-Manifest`로 그 파일을 지정합니다. 기본 목록은 `crawl/sources.example.json`입니다.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r crawl/requirements.txt
.\crawl\register-daily.ps1
Get-ScheduledTaskInfo -TaskName KingsejongFontCrawlerDaily
```

Linux에서는 `crontab -e`에서 프로젝트와 Python 경로를 서버의 실제 경로로 바꿔 추가합니다. 오전 9시는 서버의 cron 시간대를 따릅니다.

```cron
0 9 * * * cd /opt/jaro && .venv/bin/python crawl/collect.py download crawl/sources.example.json
```

수집기는 로컬 증분 색인이 읽을 등록 JSON을 `data/fonts/registrations/`에 발행합니다. [로컬 증분 인덱싱](./batch-indexing.md#로컬-증분-인덱싱)

VMware에서 배치로 색인할 때는 `sources.csv`의 상대 경로 구조를 유지해 원본을 HDFS에 올립니다. [YARN 배치 실행](./batch-indexing.md#yarn에서-실행)
