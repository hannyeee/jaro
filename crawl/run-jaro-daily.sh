#!/bin/sh
set -eu

runner_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
umask 002
started=$(date +%s)
log() {
    printf '%s crawler run=%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$started" "$*"
}

log 'START source=noonnu-naver max_pages=20 max_new_fonts=1'
status=0
PYTHONUNBUFFERED=1 "$runner_dir/.venv/bin/python" -B "$runner_dir/collect.py" \
    --output /srv/jaro collect-naver --pages 20 --limit 1 || status=$?
elapsed=$(($(date +%s) - started))
log "END exit_code=$status elapsed_seconds=$elapsed"
exit "$status"
