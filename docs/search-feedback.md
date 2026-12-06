# 검색 실패 사례 수집

검색 결과가 있으면 1위 후보에 대해 `일치해요`, `비슷해요`, `완전히 달라요`를 평가할 수 있습니다. 마지막 선택에서는 알고 있는 서체명과 이미지 수집 동의가 추가로 나타납니다. 이미지를 제공하지 않아도 평가만 제출할 수 있습니다.

검색 결과가 없거나 OCR에서 비교 가능한 글자를 찾지 못한 경우, 동의한 사용자가 이미지를 개선 사례로 제출할 수 있습니다. 상위 후보의 모양 유사도가 35% 미만이면 후보 아래에 불확실하다는 안내를 보여줍니다. 이 값은 정답 확률이나 서체 미수집 판정 기준이 아니라 화면 안내용 임시 기준입니다.

`POST /api/search/feedback`는 평가 유형, 1위 폰트 ID, 유사도, 사용자가 입력한 글자와 서체명을 받습니다. 결과 평가에서는 동의하지 않아도 평가 JSON을 기록하며, 이미지 수집에 동의했을 때만 원본 이미지를 받습니다. 검색 실패 사례 제출에는 이미지 수집 동의가 필요합니다. 서버는 파일 형식과 크기를 확인하고 이미지 SHA-256, UTC 접수 시각을 JSON으로 기록합니다. 원본 파일과 JSON은 기본적으로 **service-01의 `/var/lib/jaro/search-feedback/YYYY/MM/DD/`**에 저장합니다. API 서비스 계정만 읽도록 이 디렉터리를 구성해야 합니다. 필요하면 `KINGSEJONG_FEEDBACK_DIR`로 경로를 변경할 수 있습니다.

```bash
sudo install -d -o kingsejong -g kingsejong -m 700 /var/lib/jaro/search-feedback
sudo systemctl restart jaro-api
```

service01의 hourly `jaro-search-feedback-sync.timer`는 날짜가 끝난 피드백 묶음을 HDFS `/user/test/jaro-feedback/`에 복사합니다. JSONL 이벤트는 `events/YYYY/MM/DD.jsonl`, 동의받은 원본 이미지는 별도 `images/YYYY/MM/DD/`에 저장합니다. 날짜별 완료 표식은 `complete/YYYY/MM/DD.json`에 기록하며, 표식이 있는 묶음은 다시 전송하지 않습니다. HDFS 디렉터리는 `test` 사용자 전용 권한으로 생성합니다. 원본 피드백은 service01에 그대로 남고, 이벤트의 이미지 참조만 HDFS 경로로 바뀝니다.

이 이미지들은 폰트 원본도, 검색 색인도 아닙니다. 이미지가 포함된 HDFS 분석은 사용자가 이미지 수집에 동의한 사례만 대상으로 합니다. 현재 보관 기간이나 자동 삭제 정책은 정해지지 않았으며, 로컬과 HDFS 모두 파일을 자동 삭제하지 않습니다. 운영 데이터를 장기 보관하기 전에 보관 기간과 삭제 절차를 정해야 합니다.

평가 유형은 `matched`(일치해요), `similar`(비슷해요), `different`(완전히 달라요)로 JSON의 `reason`에 기록합니다. 동의하지 않은 결과 평가는 JSON만 저장하며 `image_file`, `image_sha256`, `recognized_text`는 `null`입니다. `different`를 선택하고 이미지 저장에 동의했거나, 검색 실패 사례 수집에 동의한 경우에만 이미지 파일을 저장합니다.

이벤트는 날짜별 JSONL 한 파일로 보관하므로 이벤트마다 작은 Parquet 파일이 생기지 않습니다. Spark는 날짜별 JSONL을 바로 읽을 수 있고, 분석 자료가 충분히 쌓이면 별도 배치로 Parquet을 만들 수 있습니다. 이미지 원본은 별도 HDFS 파일로 보관합니다.
