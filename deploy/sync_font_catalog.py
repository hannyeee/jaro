"""Publish completed source metadata locally for Spark Connect search."""

import csv
import fcntl
import json
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit


CATALOG = Path('/opt/jaro/data/fonts/sources.csv')
SSH = ['/usr/bin/ssh', '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
       '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=10',
       '-o', 'UserKnownHostsFile=/home/test/.ssh/jaro_master_known_hosts',
       '-i', '/home/test/.ssh/jaro_catalog', 'test@192.168.0.183', 'catalog']


def main():
    with CATALOG.with_name('.catalog-sync.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        updates = json.loads(subprocess.check_output(SSH, timeout=30))
        with CATALOG.open(encoding='utf-8-sig', newline='') as file:
            reader = csv.DictReader(file)
            fields = list(reader.fieldnames or ())
            rows = {row['sha256']: row for row in reader}
        added = 0
        for row in updates:
            digest = row['sha256']
            url = urlsplit(row['publisher_url'])
            if (not re.fullmatch(r'[0-9a-f]{64}', digest) or not row['family'] or not row['style']
                    or url.scheme != 'https' or not url.hostname or url.username or url.password):
                raise ValueError('Invalid completed source metadata')
            if digest not in rows:
                fields.extend(key for key in row if key not in fields)
                rows[digest] = row
                added += 1
        if not added:
            return
        with NamedTemporaryFile(mode='w', encoding='utf-8', newline='', dir=CATALOG.parent, delete=False) as file:
            stage = Path(file.name)
            try:
                writer = csv.DictWriter(file, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows.values())
                file.close()
                stage.chmod(CATALOG.stat().st_mode & 0o777)
                stage.replace(CATALOG)
            finally:
                stage.unlink(missing_ok=True)
        print(f'Published {added} font catalog rows')


if __name__ == '__main__':
    main()
