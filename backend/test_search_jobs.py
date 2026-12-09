"""Exercise the HTTP job API with SQLite, Parquet, and a local Kafka protocol test broker."""

import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep, time
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as parquet
from confluent_kafka import KafkaException, Producer
from fastapi.testclient import TestClient
from PIL import Image

from backend.main import app
from backend.search.font_search import (
    FEATURE_VERSION,
    MAX_IMAGE_BYTES,
    capture_feature,
    search_font_matches,
    search_multi_font_matches,
)
from backend.search.job_runner import TOPIC, publish_next, run_worker
from backend.search.job_store import JobStore

SAMPLE = Path(__file__).resolve().parents[1] / "frontend/src/assets/sample-maple-saemmul-ga.png"


class SearchJobsTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "JARO_KAFKA_BOOTSTRAP_SERVERS": "configured",
            "JARO_SEARCH_JOB_DIR": str(root / "jobs"),
        }))
        self.enterContext(patch("backend.api.font_search.search_font_matches", partial(search_font_matches, root=root)))
        self.enterContext(patch("backend.api.font_search.search_multi_font_matches",
                                partial(search_multi_font_matches, root=root)))
        self.sample = SAMPLE.read_bytes()
        feature = capture_feature(self.sample)
        initial = root / "index" / "initial"
        initial.mkdir(parents=True)
        parquet.write_table(pa.table({
            "font_id": ["a" * 64, "a" * 64, "b" * 64],
            "glyph": ["가", "나", "가"],
            "feature": [feature, feature, feature],
            "feature_version": [FEATURE_VERSION] * 3,
        }), initial / "sample.parquet")
        fonts = root / "fonts"
        fonts.mkdir()
        (fonts / "sources.csv").write_text(
            f"sha256,family,style,publisher_url\n{'a' * 64},Sample,Regular,https://example.com/font\n",
            encoding="utf-8",
        )
        self.store = JobStore(root / "jobs")
        self.client = self.enterContext(TestClient(app))

    def upload(self, url="/api/search/jobs", *, glyph="가", content=None):
        return self.client.post(url, files={"image": ("sample.png", content or self.sample)}, data={"glyph": glyph})

    def wait_for_result(self, job_id):
        end = monotonic() + 12
        while monotonic() < end:
            response = self.client.get(f"/api/search/jobs/{job_id}")
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            if body["status"] in {"succeeded", "failed"}:
                self.assertEqual(response.headers["cache-control"], "no-store")
                return body
            sleep(0.1)
        self.fail(f"Job stayed {body['status']}")

    def test_kafka_round_trip_and_replay(self):
        single = self.upload()
        self.assertEqual(single.status_code, 202, single.text)
        single_id = single.json()["job_id"]
        self.assertEqual(self.client.get(f"/api/search/jobs/{single_id}").json()["status"], "queued")

        multi = self.client.post("/api/search/jobs/multi", files=[
            ("image", ("one.png", self.sample)), ("glyph", (None, "나")),
            ("image", ("two.png", self.sample)), ("glyph", (None, "가")),
        ])
        self.assertEqual(multi.status_code, 202, multi.text)
        buffer = io.BytesIO()
        Image.new("RGB", (32, 32), "white").save(buffer, format="PNG")
        failed = self.upload(content=buffer.getvalue())
        self.assertEqual(failed.status_code, 202, failed.text)

        # Simulate a worker exiting after it records "processing" and before it can store a result.
        pending = self.store.next_event()
        self.store.start(single_id, pending["event_id"])
        restarted = JobStore(self.store.root)
        self.assertEqual(restarted.status(single_id)["status"], "processing")

        broker = Producer({"test.mock.num.brokers": 1})
        metadata = broker.list_topics(TOPIC, timeout=3)
        endpoint = next(iter(metadata.brokers.values()))
        bootstrap = f"{endpoint.host}:{endpoint.port}"
        producer = Producer({"bootstrap.servers": bootstrap})
        for _ in range(3):
            self.assertTrue(publish_next(restarted, producer))
        self.assertIsNone(restarted.next_event())
        # Mimic the duplicate that can follow an acknowledgement and a publisher restart.
        producer.produce(TOPIC, key=single_id, value=pending["payload"])
        self.assertEqual(producer.flush(3), 0)

        stopping = Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(run_worker, restarted, bootstrap, stopping)
            try:
                single_result = self.wait_for_result(single_id)
                multi_result = self.wait_for_result(multi.json()["job_id"])
                failure = self.wait_for_result(failed.json()["job_id"])
            finally:
                stopping.set()
            worker.result(timeout=6)

        self.assertEqual(single_result["result"], self.upload("/api/search").json())
        self.assertEqual(multi_result["result"]["glyph"], "나가")
        self.assertEqual(multi_result["result"]["compared_glyphs"], 2)
        self.assertEqual(failure["error"]["status_code"], 422)
        self.assertIsNone(restarted.start(single_id, pending["event_id"]))
        self.assertEqual(list(restarted.images.iterdir()), [])
        restarted.expire_finished(int(time()))
        self.assertEqual(self.client.get(f"/api/search/jobs/{single_id}").status_code, 404)

    def test_pending_event_after_publish_failure(self):
        accepted = self.upload()
        self.assertEqual(accepted.status_code, 202)
        pending = self.store.next_event()
        producer = Producer({"bootstrap.servers": "127.0.0.1:1", "delivery.timeout.ms": 200})
        with self.assertRaises(KafkaException):
            publish_next(self.store, producer)
        reopened = JobStore(self.store.root)
        self.assertEqual(reopened.next_event()["event_id"], pending["event_id"])
        self.assertEqual(reopened.status(accepted.json()["job_id"])["status"], "queued")
        self.assertEqual(json.loads(pending["payload"])["glyphs"], ["가"])

    def test_input_validation_and_sync_fallback(self):
        self.assertEqual(self.upload(glyph="abc").status_code, 422)
        self.assertEqual(self.upload(content=b"not an image").status_code, 415)
        self.assertEqual(self.upload(content=b"x" * (MAX_IMAGE_BYTES + 1)).status_code, 413)
        self.assertEqual(self.client.get("/api/search/jobs/" + "0" * 32).status_code, 404)
        with patch.dict(os.environ, {"JARO_KAFKA_BOOTSTRAP_SERVERS": ""}):
            self.assertEqual(self.upload().status_code, 404)
            self.assertEqual(self.upload("/api/search").status_code, 200)
        self.assertIsNone(self.store.next_event())
