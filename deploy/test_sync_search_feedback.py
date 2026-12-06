from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from deploy.sync_search_feedback import sync_feedback


class MemoryHDFS:
    def __init__(self):
        self.files = {}
        self.directories = set()

    def exists(self, path):
        return path in self.files

    def mkdirs(self, path):
        self.directories.add(path)

    def set_permission(self, path, permission="700"):
        self.directories.add(path)

    def upload(self, path, data):
        self.files[path] = data


class FeedbackSyncTests(unittest.TestCase):
    def event(self, identifier, created_at, *, consent=False, image_file=None, image_sha256=None):
        return {
            "id": identifier,
            "created_at": created_at,
            "reason": "different" if image_file else "matched",
            "recognized_text": "가" if consent else None,
            "suggested_family": "예시 서체" if image_file else "",
            "candidate_id": "a" * 64,
            "similarity": 0.42,
            "consent": consent,
            "image_sha256": image_sha256,
            "image_file": image_file,
        }

    def test_archives_complete_day_events_and_consented_images_once(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "2026/12/05"
            folder.mkdir(parents=True)
            raw = b"fake png payload for transfer test"
            image_name = "b" * 32 + ".png"
            (folder / image_name).write_bytes(raw)
            entries = [
                self.event("a" * 32, "2026-12-05T10:00:00+00:00"),
                self.event("b" * 32, "2026-12-05T11:00:00+00:00", consent=True,
                           image_file=image_name, image_sha256=sha256(raw).hexdigest()),
            ]
            for entry in entries:
                (folder / f"{entry['id']}.json").write_text(json.dumps(entry), encoding="utf-8")
            current = root / "2026/12/06"
            current.mkdir(parents=True)
            today_event = self.event("c" * 32, "2026-12-06T01:00:00+00:00")
            (current / f"{today_event['id']}.json").write_text(json.dumps(today_event), encoding="utf-8")

            hdfs = MemoryHDFS()
            result = sync_feedback(root, hdfs, "/user/test/jaro-feedback", today=date(2026, 12, 6))
            self.assertEqual(result, {"days": 1, "events": 2, "images": 1})
            event_path = "/user/test/jaro-feedback/events/2026/12/05.jsonl"
            rows = [json.loads(line) for line in hdfs.files[event_path].decode().splitlines()]
            self.assertEqual([row["id"] for row in rows], ["a" * 32, "b" * 32])
            self.assertIsNone(rows[0]["image_path"])
            self.assertEqual(rows[1]["image_path"], "/user/test/jaro-feedback/images/2026/12/05/" + image_name)
            self.assertEqual(hdfs.files[rows[1]["image_path"]], raw)
            self.assertIn("/user/test/jaro-feedback/complete/2026/12/05.json", hdfs.files)
            self.assertEqual(sync_feedback(root, hdfs, "/user/test/jaro-feedback", today=date(2026, 12, 6)),
                             {"days": 0, "events": 0, "images": 0})

    def test_rejects_mismatched_consent_image_hash_without_marking_day_complete(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "2026/12/05"
            folder.mkdir(parents=True)
            image_name = "d" * 32 + ".jpg"
            (folder / image_name).write_bytes(b"image")
            entry = self.event("d" * 32, "2026-12-05T11:00:00+00:00", consent=True,
                               image_file=image_name, image_sha256="0" * 64)
            (folder / f"{entry['id']}.json").write_text(json.dumps(entry), encoding="utf-8")
            hdfs = MemoryHDFS()
            with self.assertRaisesRegex(ValueError, "hash validation"):
                sync_feedback(root, hdfs, "/user/test/jaro-feedback", today=date(2026, 12, 6))
            self.assertFalse(any(path.startswith("/user/test/jaro-feedback/complete/") for path in hdfs.files))


if __name__ == "__main__":
    unittest.main()
