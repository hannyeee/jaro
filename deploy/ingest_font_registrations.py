"""Validate Samba registrations and publish raw fonts and events to HDFS."""

import csv
import fcntl
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

INBOX = Path('/srv/jaro')
STATE = Path('/var/lib/jaro/ingest')
FONTS = '/jaro/fonts'
EVENTS = f'{FONTS}/registrations'
MAX_BYTES = 64 * 1024 * 1024


def hdfs(*args, check=True):
    return subprocess.run(['/opt/hadoop/bin/hdfs', 'dfs', *args], check=check).returncode


def exists(path):
    status = hdfs('-test', '-e', path, check=False)
    if status not in (0, 1):
        raise RuntimeError(f'HDFS existence check failed for {path}')
    return status == 0


def upload(local, dest):
    directory, _ = dest.rsplit('/', 1)
    temporary = f'{directory}/.upload-{uuid4().hex}'
    hdfs('-put', str(local), temporary)
    try:
        hdfs('-mv', temporary, dest)
    except subprocess.CalledProcessError:
        hdfs('-rm', '-f', temporary, check=False)
        raise


def publish(digest, row):
    item = PurePosixPath(row['file'])
    if item.is_absolute() or '..' in item.parts or item.suffix.lower() not in {'.ttf', '.otf'}:
        raise ValueError('Invalid font path')
    source = (INBOX / item).resolve(strict=True)
    if not source.is_relative_to(INBOX) or not source.is_file():
        raise ValueError('Font outside the Samba share')
    with source.open('rb') as file:
        data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or sha256(data).hexdigest() != digest:
        raise ValueError('Font size or SHA-256 mismatch')

    relative = f'collected/{digest}/font{item.suffix.lower()}'
    destination = f'{FONTS}/{relative}'
    event_path = f'{EVENTS}/{digest}.json'
    with TemporaryDirectory(dir=STATE) as directory:
        stage = Path(directory)
        hdfs('-mkdir', '-p', destination.rsplit('/', 1)[0], EVENTS)
        if not exists(destination):
            local_font = stage / 'font'
            local_font.write_bytes(data)
            upload(local_font, destination)
        if not exists(event_path):
            event = stage / 'event.json'
            event.write_text(json.dumps(dict(version=2, sha256=digest, source=dict(row, file=relative))),
                             encoding='utf-8')
            upload(event, event_path)
            print(f'Published HDFS registration {digest}', flush=True)


def main():
    with (STATE / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        inbox = INBOX / 'registrations'
        if not any(inbox.glob('*.json')):
            return
        baseline = subprocess.check_output(['/opt/hadoop/bin/hdfs', 'dfs', '-cat', f'{FONTS}/sources.csv'])
        known = {row['sha256'] for row in csv.DictReader(baseline.decode('utf-8-sig').splitlines())}
        with (INBOX / 'sources.csv').open(encoding='utf-8-sig', newline='') as file:
            catalog = {row['sha256']: row for row in csv.DictReader(file)}
        failed = False
        for event in sorted(inbox.glob('*.json')):
            digest = event.stem
            if (not re.fullmatch(r'[a-f0-9]{64}', digest) or digest in known
                    or (STATE / f'{digest}.csv').exists()):
                continue
            try:
                row = catalog[digest]
                if json.loads(event.read_text(encoding='utf-8')) != dict(version=1, sha256=digest, file=row['file']):
                    raise ValueError('Registration and catalog differ')
                if not exists(f'{EVENTS}/{digest}.json'):
                    publish(digest, row)
            except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
                print(f'{event.name}: {error}', flush=True)
                failed = True
        if failed:
            raise SystemExit(1)


if __name__ == '__main__':
    main()
