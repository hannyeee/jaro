"""Persistent search jobs and Kafka outbox shared by service01 processes."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from time import time
from uuid import uuid4

DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "data" / "search-jobs"


class JobStore:
    def __init__(self, root: Path):
        self.root = root
        self.images = root / "images"
        self.path = root / "jobs.sqlite"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.images.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS search_jobs (
                    job_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL CHECK (kind IN ('single', 'multi')),
                    glyphs TEXT NOT NULL,
                    image_keys TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('queued', 'processing', 'succeeded', 'failed')),
                    result TEXT,
                    error TEXT,
                    created_at INTEGER NOT NULL,
                    finished_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS search_outbox (
                    event_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL UNIQUE REFERENCES search_jobs(job_id) ON DELETE CASCADE,
                    payload TEXT NOT NULL,
                    published_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS search_outbox_pending
                ON search_outbox(published_at) WHERE published_at IS NULL;
                CREATE INDEX IF NOT EXISTS search_jobs_finished ON search_jobs(finished_at);
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def enqueue(self, kind, images, glyphs):
        job_id = uuid4().hex
        event_id = uuid4().hex
        upload_dir = self.images / job_id
        upload_dir.mkdir(mode=0o700)
        image_keys = [f"{job_id}/{index}.img" for index in range(len(images))]
        event = {
            "event_id": event_id,
            "job_id": job_id,
            "kind": kind,
            "image_keys": image_keys,
            "glyphs": glyphs,
        }
        try:
            for key, raw in zip(image_keys, images, strict=True):
                with (self.images / key).open("xb") as image:
                    image.write(raw)
                    image.flush()
                    os.fsync(image.fileno())
            with self.connect() as db:
                db.execute(
                    """INSERT INTO search_jobs (job_id, kind, glyphs, image_keys, status, created_at)
                       VALUES (?, ?, ?, ?, 'queued', ?)""",
                    (job_id, kind, json.dumps(glyphs), json.dumps(image_keys), int(time())),
                )
                db.execute(
                    "INSERT INTO search_outbox (event_id, job_id, payload) VALUES (?, ?, ?)",
                    (event_id, job_id, json.dumps(event)),
                )
        except Exception:
            self.remove_images(job_id, image_keys)
            raise
        return job_id

    def status(self, job_id):
        with self.connect() as db:
            return db.execute(
                "SELECT job_id, status, result, error FROM search_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()

    def next_event(self):
        with self.connect() as db:
            return db.execute(
                """SELECT event_id, job_id, payload FROM search_outbox
                   WHERE published_at IS NULL ORDER BY rowid LIMIT 1"""
            ).fetchone()

    def mark_published(self, event_id):
        with self.connect() as db:
            db.execute(
                "UPDATE search_outbox SET published_at = ? WHERE event_id = ? AND published_at IS NULL",
                (int(time()), event_id),
            )

    def start(self, job_id, event_id):
        with self.connect() as db:
            updated = db.execute(
                """UPDATE search_jobs SET status = 'processing'
                   WHERE job_id = ? AND status IN ('queued', 'processing')
                     AND EXISTS (SELECT 1 FROM search_outbox WHERE job_id = ? AND event_id = ?)""",
                (job_id, job_id, event_id),
            ).rowcount
            if updated:
                return db.execute(
                    "SELECT kind, glyphs, image_keys FROM search_jobs WHERE job_id = ?", (job_id,)
                ).fetchone()

    def finish(self, job_id, *, result=None, error=None):
        status = "succeeded" if error is None else "failed"
        with self.connect() as db:
            db.execute(
                """UPDATE search_jobs SET status = ?, result = ?, error = ?, finished_at = ?
                   WHERE job_id = ? AND status = 'processing'""",
                (status, json.dumps(result) if result is not None else None,
                 json.dumps(error) if error is not None else None, int(time()), job_id),
            )

    def remove_images(self, job_id, image_keys):
        for key in image_keys:
            (self.images / key).unlink(missing_ok=True)
        try:
            (self.images / job_id).rmdir()
        except FileNotFoundError:
            pass

    def expire_finished(self, cutoff):
        with self.connect() as db:
            expired = db.execute(
                """SELECT search_jobs.job_id, image_keys FROM search_jobs
                   JOIN search_outbox USING (job_id)
                   WHERE finished_at <= ? AND published_at IS NOT NULL
                   ORDER BY finished_at LIMIT 100""",
                (cutoff,),
            ).fetchall()
        for job in expired:
            self.remove_images(job["job_id"], json.loads(job["image_keys"]))
        with self.connect() as db:
            db.executemany("DELETE FROM search_jobs WHERE job_id = ?", ((job["job_id"],) for job in expired))


def job_root():
    return Path(os.environ.get("JARO_SEARCH_JOB_DIR", DEFAULT_ROOT)).resolve()
