#!/bin/sh
set -eu

runner_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
umask 002
exec "$runner_dir/.venv/bin/python" -B "$runner_dir/collect.py" \
    --output /srv/jaro collect-naver --pages 20 --limit 1
