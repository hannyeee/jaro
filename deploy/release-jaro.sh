#!/usr/bin/env bash
# Release GitHub main on an already configured service01.
set -euo pipefail

if [[ ${1:-} == --check-syntax ]]; then
  bash -n "$0"
  exit
fi
[[ $# == 0 && ${HOSTNAME%%.*} == service01 && $(id -un) == test ]] || {
  echo 'Run on service01 as test.' >&2
  exit 1
}

root=/opt/jaro
web=/var/www/jaro
units=/etc/systemd/system/jaro-api.service.d
drop=$units/release.conf
repo=$root/releases/repository
mkdir -p "$root/releases"
exec 9>"$root/releases/.deploy.lock"
flock -n 9
systemctl is-active nginx jaro-api jaro-connect-tunnel
systemctl show jaro-api -p Environment --value | grep -F 'KINGSEJONG_HDFS_INITIAL=' >/dev/null
sudo -v
sudo install -d -o kingsejong -g kingsejong -m 700 /var/lib/jaro/search-feedback

if [[ ! -d $repo/.git ]]; then
  git clone --no-checkout https://github.com/hannyeee/jaro.git "$repo"
fi
git -C "$repo" fetch origin main
revision=$(git -C "$repo" rev-parse 'FETCH_HEAD^{commit}')
release="$root/releases/$revision"
if [[ ! -d $release ]]; then git -C "$repo" worktree add --detach "$release" "$revision"; fi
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

work=$(mktemp -d "$HOME/jaro-release.XXXXXXXX")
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
sudo -v
trap 'status=$?; if (( status != 0 )); then rollback; fi' EXIT
sudo install -d "$units" "$web/assets"
sudo cp -a "$release/frontend/dist/assets/." "$web/assets/"
cat <<EOF | sudo tee "$drop" >/dev/null
[Service]
WorkingDirectory=$release
ExecStart=
ExecStart=$release/.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
EOF
sudo systemctl daemon-reload
sudo systemctl restart jaro-api
curl -fsS --retry 8 --retry-connrefused http://127.0.0.1:8000/openapi.json >/dev/null
curl -fsS --max-time 60 -F "image=@$release/frontend/src/assets/sample-maple-saemmul-ga.png" \
  http://127.0.0.1/api/search > "$work/search.json"
python3 - "$work/search.json" <<'PY'
import json
from pathlib import Path
import sys

result = json.loads(Path(sys.argv[1]).read_text())
if result['glyph'] != '가' or not any(
    row['font_id'] == 'a6ac7fe901a3cc1b65742164b1f78fd9dcdcc19b1fad1a9f23ef8a76d61851de'
    for row in result['candidates']
):
    raise ValueError('MapleSaemmul was missing from the deployment smoke search')
print('Search smoke check passed')
PY

sudo install -m 644 "$release/frontend/dist/index.html" "$web/.index-release-${revision:0:12}"
sudo mv -f "$web/.index-release-${revision:0:12}" "$web/index.html"
curl -fsS http://127.0.0.1/ > "$work/published-index.html"
cmp "$release/frontend/dist/index.html" "$work/published-index.html"
curl -fsS http://127.0.0.1/assets/ocr/kor.traineddata.gz -o /dev/null
sudo install -d -m 755 "$root/deploy"
sudo install -m 755 "$release/deploy/sync_search_feedback.py" "$root/deploy/sync_search_feedback.py"
sudo install -m 644 "$release/deploy/jaro-search-feedback-sync.service" /etc/systemd/system/jaro-search-feedback-sync.service
sudo install -m 644 "$release/deploy/jaro-search-feedback-sync.timer" /etc/systemd/system/jaro-search-feedback-sync.timer
sudo systemctl daemon-reload
sudo systemctl enable --now jaro-search-feedback-sync.timer
sudo systemctl start jaro-search-feedback-sync.service
systemctl is-active nginx jaro-api jaro-connect-tunnel
systemctl is-active jaro-search-feedback-sync.timer
printf 'Deployed main at %s\nBrowser: http://192.168.0.182/\nVerification: %s\n' "$revision" "$work"
