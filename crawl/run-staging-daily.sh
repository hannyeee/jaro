#!/bin/sh
# Refresh the reviewed raw corpus and the public metadata inventory separately from production.
set -eu
directory=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
staging=/srv/jaro/raw-staging
manifest="$directory/sources.staging.json"
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export HADOOP_CONF_DIR=/etc/hadoop
umask 002
exec 9>"$staging/.staging-daily.lock"
flock -n 9 || exit 0
stamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
printf '%s STAGING START max_new_files=20\n' "$stamp"
download_status=0
inventory_status=0
/bin/sh "$directory/stage-reviewed-fonts.sh" "$manifest" 20 || download_status=$?
baseline=$(mktemp)
trap 'rm -f "$baseline"' EXIT
if /opt/hadoop/bin/hdfs dfs -cat /jaro/fonts/sources.csv > "$baseline"; then
    "$directory/.venv/bin/python" -B "$directory/noonnu_inventory.py" \
        --production "$baseline" --production /srv/jaro/sources.csv --completed-dir /var/lib/jaro/ingest \
        --staging "$staging/sources.csv" --approved "$manifest" --output "$staging/inventory" ||
        inventory_status=$?
else
    inventory_status=1
fi
printf '%s STAGING END download_exit=%s inventory_exit=%s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$download_status" "$inventory_status"
test "$download_status" -eq 0 && test "$inventory_status" -eq 0
