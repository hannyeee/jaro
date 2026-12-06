#!/bin/sh
# Download reviewed fonts without publishing registrations to the production inbox.
set -eu

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    echo "Usage: $0 MANIFEST [MAX_NEW_FILES]" >&2
    exit 2
fi
manifest=$1
limit=${2:-25}
case $limit in
    ''|*[!0-9]*) echo 'MAX_NEW_FILES must be a positive number' >&2; exit 2 ;;
esac
if [ "$limit" -lt 1 ] || [ "$limit" -gt 100 ]; then
    echo 'MAX_NEW_FILES must be between 1 and 100 per batch' >&2
    exit 2
fi

directory=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
staging=/srv/jaro/raw-staging
test -r "$manifest"
test -w "$staging"
# Keep room for the crawler's 64 MiB per font limit plus 2 GiB for the host.
available=$(df -Pk "$staging" | awk 'NR==2 {print $4}')
if [ "$available" -lt "$((2097152 + 65536 * limit))" ]; then
    echo "Not enough Samba space for this batch of $limit fonts" >&2
    exit 1
fi

export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64
export HADOOP_CONF_DIR=/etc/hadoop
baseline=$(mktemp)
trap 'rm -f "$baseline"' EXIT
/opt/hadoop/bin/hdfs dfs -cat /jaro/fonts/sources.csv > "$baseline"
# The HDFS snapshot can predate recent streaming registrations.
/usr/bin/python3 - "$baseline" <<'PY'
import csv
from pathlib import Path
import sys

baseline = Path(sys.argv[1])
fields = ("sha256", "font_family", "font_subfamily")
sources = [baseline, Path("/srv/jaro/sources.csv")]
sources.extend(Path("/var/lib/jaro/ingest").glob("*.csv"))
rows = {}
for source in sources:
    if not source.is_file():
        continue
    with source.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            if row.get("sha256"):
                rows[row["sha256"]] = {field: row.get(field, "") for field in fields}
with baseline.open("w", encoding="utf-8", newline="") as file:
    writer = csv.DictWriter(file, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows.values())
PY
PYTHONUNBUFFERED=1 "$directory/.venv/bin/python" -B "$directory/collect.py" \
    --output "$staging" download "$manifest" --baseline "$baseline" --limit "$limit" --refresh-approved
