"""Export only font metadata from completed streaming commits."""

import csv
import json
import os
from pathlib import Path
import re


def main():
    if os.environ.get('SSH_ORIGINAL_COMMAND') != 'catalog':
        raise SystemExit('Expected catalog')
    rows = []
    for path in sorted(Path('/var/lib/jaro/ingest').glob('*.csv')):
        if not re.fullmatch(r'[0-9a-f]{64}', path.stem):
            continue
        with path.open(encoding='utf-8', newline='') as file:
            row, = csv.DictReader(file)
        if row['sha256'] != path.stem:
            raise ValueError('Completed source metadata has the wrong font ID')
        rows.append(row)
    print(json.dumps(rows, ensure_ascii=True))


if __name__ == '__main__':
    main()
