#!/usr/bin/env bash
# Run from service01 as test after the four VMs have started.
set -euo pipefail

root=/opt/jaro
master=test@192.168.0.183
legacy=/jaro/index/initial-20261204-084239
hana=c3670c912c1cdcaeb03b9feec1ad9019197f70e0b7b7e9c7a5016ebecbf645f5

prepare_master() {
  local revision=$1
  local bundle=$2
  local target glyph_hash
  local hdfs=/opt/hadoop/bin/hdfs
  local work nodes hdfs_uri backup='' running=0
  export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 HADOOP_CONF_DIR=/etc/hadoop
  systemctl is-active hadoop-namenode hadoop-resourcemanager jaro-spark-connect
  hdfs_uri=$("$hdfs" getconf -confKey fs.defaultFS)
  nodes=$(/opt/hadoop/bin/yarn node -list -all)
  printf '%s\n' "$nodes"
  grep -Eq '^[[:space:]]*worker01:[0-9]+[[:space:]]+RUNNING' <<<"$nodes"
  grep -Eq '^[[:space:]]*worker02:[0-9]+[[:space:]]+RUNNING' <<<"$nodes"
  work=$(mktemp -d "/tmp/jaro.glyph50.XXXXXXXX")
  tar -xf "$bundle" -C "$work"
  cd "$work"
  glyph_hash=$(sha256sum batch/common_glyphs.txt | cut -c1-12)
  target=/jaro/index/glyph50.$glyph_hash

  # Freeze the set of published updates while taking the backfill snapshot.
  sudo systemctl stop jaro-font-stream
  recover_stream() {
    if (( ! running )); then
      if [[ -n $backup ]]; then cp -p "$backup/"* "$root/batch/"; fi
      sudo systemctl restart jaro-font-stream
    fi
  }
  trap recover_stream EXIT

  # Snapshot the original catalog and supplements already published by the stream.
  python3 - "$hana" <<'PY'
import csv
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

hdfs = ['/opt/hadoop/bin/hdfs', 'dfs']
root = '/jaro/fonts'
def read_hdfs(path):
    return subprocess.check_output([*hdfs, '-cat', path])

rows = list(csv.DictReader(io.StringIO(read_hdfs(root + '/sources.csv').decode('utf-8-sig'))))
for path in Path('/var/lib/jaro/ingest').glob('*.csv'):
    if re.fullmatch(r'[0-9a-f]{64}', path.stem):
        with path.open(encoding='utf-8-sig', newline='') as file:
            rows.extend(csv.DictReader(file))

listing = subprocess.check_output([*hdfs, '-ls', '-R', root], encoding='utf-8')
paths = {line.split(maxsplit=7)[7].removeprefix(root + '/')
         for line in listing.splitlines() if line.startswith('-')}
fonts = {}
for row in rows:
    relative = row['file']
    options = (relative, relative.removeprefix('collected/'), f'collected/{relative}')
    path = next((name for name in options if name in paths), None)
    if path is None:
        aliases = [name for name in paths if PurePosixPath(name).name == PurePosixPath(relative).name]
        if len(aliases) != 1:
            raise ValueError(f'Missing or ambiguous HDFS source for {relative}')
        path, = aliases
    fonts[row['sha256']] = path

with open('backfill.csv', 'w', encoding='utf-8', newline='') as file:
    writer = csv.writer(file)
    writer.writerow(['sha256', 'file'])
    writer.writerows(fonts.items())

old = set(Path('legacy_glyphs.txt').read_text(encoding='utf-8-sig').split())
new = Path('batch/common_glyphs.txt').read_text(encoding='utf-8-sig').split()
if len(old) != 34 or len(new) != 50 or len(set(new)) != 50 or not old <= set(new):
    raise ValueError('Expected the 34-to-50 glyph migration')
extra = [glyph for glyph in new if glyph not in old]
if '되' not in extra:
    raise ValueError('The glyph migration must include 되')
Path('extra.txt').write_text('\n'.join(extra), encoding='utf-8')
raw = read_hdfs(f'{root}/{fonts[sys.argv[1]]}')
if hashlib.sha256(raw).hexdigest() != sys.argv[1]:
    raise ValueError('Hana Doeeo source hash mismatch')
Path('hana.ttf').write_bytes(raw)
print(f'Snapshot: {len(fonts)} fonts, {len(extra)} extra syllables')
PY

  if ! "$hdfs" dfs -test -e "$target/additions/_SUCCESS"; then
    local staging=/jaro/index/.glyph50.${revision:0:12}-$(basename "$work")
    "$hdfs" dfs -mkdir "$staging"
    cat > batch/backfill_extra.py <<'PY'
from pathlib import Path
import sys

from build_index import build_index, read_manifest, spark_session
from glyph_features import load_glyphs

stage, hdfs_uri = sys.argv[1:]
updates = f'{hdfs_uri}/jaro/index/updates/[0-9a-f]*'
spark = spark_session('jaro-extend-index-to-50')
spark.conf.set('spark.sql.execution.python.udf.maxRecordsPerBatch', 1)
try:
    build_index(spark, read_manifest(Path('backfill.csv'), None),
                f'{hdfs_uri}/jaro/fonts', load_glyphs(Path('extra.txt')),
                f'{stage}/rendered')
    additions = spark.read.parquet(f'{stage}/rendered')
    context = spark.sparkContext
    path = context._jvm.org.apache.hadoop.fs.Path(updates)
    fs = path.getFileSystem(context._jsc.hadoopConfiguration())
    if fs.globStatus(path):
        existing = spark.read.option('recursiveFileLookup', 'true').parquet(updates)
        keys = ['font_id', 'glyph', 'feature_version']
        additions = additions.join(existing.select(*keys).distinct(), keys, 'left_anti')
    additions.write.mode('errorifexists').parquet(f'{stage}/additions')
finally:
    spark.stop()
PY
    /opt/spark/bin/spark-submit --master yarn --deploy-mode client --driver-memory 512m \
      --num-executors 1 --conf spark.ui.enabled=false \
      batch/backfill_extra.py "$hdfs_uri$staging" "$hdfs_uri"
    "$hdfs" dfs -test -e "$staging/additions/_SUCCESS"
    "$hdfs" dfs -rm -r "$staging/rendered"
    "$hdfs" dfs -cp "$legacy" "$staging/original"
    "$hdfs" dfs -test -e "$staging/original/_SUCCESS"
    if "$hdfs" dfs -test -e "$target"; then
      printf 'Refusing to replace an existing HDFS index: %s\n' "$target" >&2
      exit 1
    fi
    "$hdfs" dfs -mv "$staging" "$target"
  fi
  "$hdfs" dfs -test -e "$target/original/_SUCCESS"

  # Update the stream only after the backfill has succeeded. Keep its checkpoint.
  local changed=0 file
  for file in common_glyphs.txt glyph_features.py build_index.py stream_hdfs_fonts.py; do
    if ! cmp -s "batch/$file" "$root/batch/$file"; then changed=1; fi
  done
  if (( changed )); then
    backup="$work/previous-batch"
    mkdir "$backup"
    for file in common_glyphs.txt glyph_features.py build_index.py stream_hdfs_fonts.py; do
      cp -p "$root/batch/$file" "$backup/"
    done
    for file in common_glyphs.txt glyph_features.py build_index.py stream_hdfs_fonts.py; do
      install -m 644 "batch/$file" "$root/batch/.$file.new"
      mv "$root/batch/.$file.new" "$root/batch/$file"
    done
  fi
  sudo systemctl start jaro-font-stream
  local invocation
  invocation=$(systemctl show jaro-font-stream -p InvocationID --value)
  [[ -n $invocation ]]
  for _ in {1..45}; do
    if systemctl is-active --quiet jaro-font-stream &&
       journalctl "_SYSTEMD_INVOCATION_ID=$invocation" --no-pager | grep -F 'Stream started from' >/dev/null; then
      break
    fi
    sleep 2
  done
  systemctl is-active jaro-font-stream
  local stream_log
  stream_log=$(journalctl "_SYSTEMD_INVOCATION_ID=$invocation" --no-pager)
  grep -F 'Streaming index uses 50 Hangul syllables' <<<"$stream_log"
  grep -F 'Stream started from' <<<"$stream_log"
  running=1
  trap - EXIT

  /opt/sparkpy/bin/python - <<'PY'
from PIL import Image, ImageDraw, ImageFont

font = ImageFont.truetype('hana.ttf', 173)
for filename, text, width in [('hana-doe.png', '되', 350), ('hana-multi.png', '되 가 한', 750)]:
    image = Image.new('L', (width, 270), 255)
    ImageDraw.Draw(image).text((70, 25), text, fill=0, font=font)
    image.save(filename)
PY
  install -m 644 "$work/hana-doe.png" "$work/hana-multi.png" "$(dirname "$bundle")/"
  printf 'Prepared HDFS index: %s%s\n' "$hdfs_uri" "$target"
}

if [[ ${1:-} == --prepare-master && $# == 3 ]]; then
  [[ $2 =~ ^[0-9a-f]{40}$ ]]
  prepare_master "$2" "$3"
  exit
fi

if [[ ${1:-} == --check-syntax ]]; then
  bash -n "$0"
  exit
fi

[[ $# == 0 && ${HOSTNAME%%.*} == service01 && $(id -un) == test && -t 0 ]] || {
  printf 'Run interactively on service01 as test.\n' >&2
  exit 1
}
systemctl is-active nginx jaro-api jaro-connect-tunnel
sudo -v

script=$(realpath "$0")
cd "$root"
git fetch origin main
revision=$(git rev-parse 'FETCH_HEAD^{commit}')
release="$root/releases/$revision"
mkdir -p "$root/releases"
if [[ ! -d $release ]]; then git worktree add --detach "$release" "$revision"; fi
[[ $(git -C "$release" rev-parse HEAD) == "$revision" ]]
git -C "$release" diff --quiet HEAD -- backend batch frontend requirements-connect.txt
if [[ ! -e $release/data ]]; then ln -s "$root/data" "$release/data"; fi
[[ $(readlink -f "$release/data") == "$root/data" ]]

(
  cd "$release/frontend"
  npm ci
  npm run build
  test -s dist/index.html
  test -s dist/assets/ocr/kor.traineddata.gz
)
if [[ ! -x $release/.venv/bin/python ]]; then python3 -m venv "$release/.venv"; fi
"$release/.venv/bin/python" -m pip install -r "$release/requirements-connect.txt"

work=$(mktemp -d "/tmp/jaro.release.XXXXXXXX")
connection="$work/master.sock"
ssh_options=(-o StrictHostKeyChecking=yes -o ConnectTimeout=10 -o "ControlPath=$connection")
known_hosts="$HOME/.ssh/jaro_connect_known_hosts"
if [[ -r $known_hosts ]]; then ssh_options+=(-o "UserKnownHostsFile=$known_hosts"); fi
ssh -M -N -f -o ControlPersist=5m "${ssh_options[@]}" "$master"
trap 'ssh "${ssh_options[@]}" -O exit "$master" >/dev/null 2>&1 || true' EXIT
remote=$(ssh "${ssh_options[@]}" "$master" 'mktemp -d /tmp/jaro.release.XXXXXXXX')
[[ $remote =~ ^/tmp/jaro\.release\.[a-zA-Z0-9]+$ ]]
git archive "$revision" batch > "$work/bundle.tar"
git show 961ba71:batch/common_glyphs.txt > "$work/legacy_glyphs.txt"
tar -rf "$work/bundle.tar" -C "$work" legacy_glyphs.txt
scp "${ssh_options[@]}" "$script" "$master:$remote/deploy.sh"
scp "${ssh_options[@]}" "$work/bundle.tar" "$master:$remote/bundle.tar"
ssh -t "${ssh_options[@]}" "$master" "bash '$remote/deploy.sh' --prepare-master '$revision' '$remote/bundle.tar'"
for file in hana-doe.png hana-multi.png; do
  scp "${ssh_options[@]}" "$master:$remote/$file" "$work/$file"
done

glyph_hash=$(git show "$revision:batch/common_glyphs.txt" | sha256sum | cut -c1-12)
hdfs_uri=$(ssh "${ssh_options[@]}" "$master" \
  'JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 HADOOP_CONF_DIR=/etc/hadoop /opt/hadoop/bin/hdfs getconf -confKey fs.defaultFS')
index="$hdfs_uri/jaro/index/glyph50.$glyph_hash"
"$release/.venv/bin/python" - "$index" "$hana" <<'PY'
import sys
from pyspark.sql import SparkSession, functions as F

spark = SparkSession.builder.remote('sc://127.0.0.1:15002').getOrCreate()
try:
    rows = spark.read.option('recursiveFileLookup', 'true').parquet(sys.argv[1])
    assert rows.select('glyph').distinct().count() == 50
    assert rows.where((F.col('font_id') == sys.argv[2]) & (F.col('glyph') == '되')).count() == 1
finally:
    spark.stop()
PY

web=/var/www/jaro
drop=/etc/systemd/system/jaro-api.service.d/release.conf
sudo -v
cp -a "$web/index.html" "$work/previous-index.html"
if sudo test -e "$drop"; then sudo cp -a "$drop" "$work/previous-release.conf"; fi
rollback() {
  if sudo test -e "$work/previous-release.conf"; then
    sudo cp -a "$work/previous-release.conf" "$drop"
  else
    sudo rm -f "$drop"
  fi
  sudo install -m 644 "$work/previous-index.html" "$web/index.html"
  sudo systemctl daemon-reload
  sudo systemctl restart jaro-api
}
trap 'status=$?; if (( status != 0 )); then rollback; fi; ssh "${ssh_options[@]}" -O exit "$master" >/dev/null 2>&1 || true' EXIT

sudo install -d "$web/assets" "$(dirname "$drop")"
sudo cp -a "$release/frontend/dist/assets/." "$web/assets/"
cat <<EOF | sudo tee "$drop" >/dev/null
[Service]
WorkingDirectory=$release
Environment=KINGSEJONG_HDFS_INITIAL=$index
ExecStart=
ExecStart=$release/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
EOF
sudo systemctl daemon-reload
sudo systemctl restart jaro-api
curl -fsS --retry 8 --retry-connrefused http://127.0.0.1:8000/openapi.json >/dev/null
curl -fsS --max-time 60 -F "image=@$work/hana-doe.png" \
  http://127.0.0.1/api/search > "$work/automatic-search.json"
python3 - "$work/automatic-search.json" "$hana" <<'PY'
import json
import sys
from pathlib import Path

result = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
top = result['candidates'][0]
assert result['glyph'] == '되' and top['font_id'] == sys.argv[2] and top['rank'] == 1, result
print(f"Automatic search passed: {result['glyph']} / {top['family']} / rank 1")
PY
sudo install -m 644 "$release/frontend/dist/index.html" "$web/.index-release-${revision:0:12}"
sudo mv -f "$web/.index-release-${revision:0:12}" "$web/index.html"
curl -fsS --max-time 15 http://127.0.0.1/ > "$work/published-index.html"
cmp "$release/frontend/dist/index.html" "$work/published-index.html"
curl -fsS --max-time 15 http://127.0.0.1/assets/ocr/kor.traineddata.gz -o /dev/null
systemctl is-active nginx jaro-api jaro-connect-tunnel

printf 'Deployed main at %s\nBrowser: http://192.168.0.182/\nTest images and response: %s\n' "$revision" "$work"
