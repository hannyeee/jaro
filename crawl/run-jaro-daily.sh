#!/bin/sh
set -eu

runner_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export HADOOP_CONF_DIR=/etc/hadoop
umask 002
started=$(date +%s)
log() {
    printf '%s crawler run=%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$started" "$*"
}

log 'START source=reviewed-body-fonts max_new_fonts=3'
status=0
baseline=$(mktemp)
trap 'rm -f "$baseline"' EXIT
if /opt/hadoop/bin/hdfs dfs -cat /jaro/fonts/sources.csv > "$baseline"; then
    PYTHONUNBUFFERED=1 "$runner_dir/.venv/bin/python" -B "$runner_dir/collect.py" \
        --output /srv/jaro download "$runner_dir/sources.body.json" \
        --baseline "$baseline" --limit 3 || status=$?
else
    status=1
    log 'ERROR could not read HDFS font catalog'
fi
elapsed=$(($(date +%s) - started))
log "END exit_code=$status elapsed_seconds=$elapsed"
exit "$status"
