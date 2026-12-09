"""Publish the SQLite outbox or consume Kafka search jobs."""

import argparse
import json
import logging
import os
import signal
from threading import Event
from time import monotonic, time

from confluent_kafka import Consumer, KafkaException, Producer
from fastapi import HTTPException

from backend.api.font_search import search_image, search_images
from backend.search.job_store import JobStore, job_root

TOPIC = "jaro.image-uploaded.v1"
GROUP = "jaro-image-search-v1"
RESULT_TTL_SECONDS = 24 * 60 * 60
SEARCH_ATTEMPTS = 3
logger = logging.getLogger(__name__)


def publish_next(store, producer):
    event = store.next_event()
    if event is None:
        return False
    delivery = []
    producer.produce(
        TOPIC,
        key=event["job_id"],
        value=event["payload"],
        on_delivery=lambda error, _: delivery.append(error),
    )
    if producer.flush(12) or not delivery:
        raise TimeoutError("Kafka did not confirm the search event")
    if delivery[0] is not None:
        raise KafkaException(delivery[0])
    store.mark_published(event["event_id"])
    return True


def run_publisher(store, bootstrap_servers, stopping):
    producer = Producer({
        "bootstrap.servers": bootstrap_servers,
        "enable.idempotence": True,
        "delivery.timeout.ms": 10000,
    })
    next_cleanup = 0
    while not stopping.is_set():
        if monotonic() >= next_cleanup:
            try:
                store.expire_finished(int(time()) - RESULT_TTL_SECONDS)
            except OSError:
                logger.exception("Could not clean up expired search uploads")
            next_cleanup = monotonic() + 60
        try:
            if not publish_next(store, producer):
                stopping.wait(1)
        except (KafkaException, TimeoutError, BufferError) as error:
            logger.warning("Search event stays pending: %s", error)
            stopping.wait(3)


def process_job(store, job_id, event_id, stopping):
    job = store.start(job_id, event_id)
    if job is None:
        return True
    image_keys = json.loads(job["image_keys"])
    glyphs = json.loads(job["glyphs"])
    result = error = None
    for attempt in range(1, SEARCH_ATTEMPTS + 1):
        try:
            images = ((store.images / key).read_bytes() for key in image_keys)
            if job["kind"] == "single":
                result = search_image(next(images), glyphs[0])
            else:
                result = search_images(images, glyphs)
        except HTTPException as failure:
            if failure.status_code == 503 and attempt < SEARCH_ATTEMPTS:
                if stopping.wait(2 ** (attempt - 1)):
                    return False
                continue
            error = {
                "code": "index_unavailable" if failure.status_code == 503 else "invalid_image_or_glyph",
                "message": failure.detail,
                "status_code": failure.status_code,
            }
        except OSError:
            logger.exception("Could not read uploads for search job %s", job_id)
            error = {"code": "upload_unavailable", "message": "저장된 이미지를 읽을 수 없어요.", "status_code": 503}
        break
    store.finish(job_id, result=result, error=error)
    try:
        store.remove_images(job_id, image_keys)
    except OSError:
        logger.exception("Could not remove uploads for search job %s", job_id)
    return True


def handle_message(store, message, stopping):
    try:
        event = json.loads(message.value())
        job_id, event_id = event["job_id"], event["event_id"]
        if not isinstance(job_id, str) or not isinstance(event_id, str) or message.key() != job_id.encode():
            raise ValueError("Invalid search event identifiers")
    except (KeyError, TypeError, ValueError):
        logger.warning("Skipping malformed search event at offset %s", message.offset())
        return True
    return process_job(store, job_id, event_id, stopping)


def run_worker(store, bootstrap_servers, stopping):
    consumer = Consumer({
        "bootstrap.servers": bootstrap_servers,
        "group.id": GROUP,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,
        "allow.auto.create.topics": False,
    })
    try:
        consumer.subscribe([TOPIC])
        while not stopping.is_set():
            message = consumer.poll(1)
            if message is None:
                continue
            if message.error():
                if message.error().fatal():
                    raise KafkaException(message.error())
                logger.warning("Kafka consumer: %s", message.error())
                continue
            if handle_message(store, message, stopping):
                offsets = consumer.commit(message=message, asynchronous=False)
                for offset in offsets:
                    if offset.error:
                        raise KafkaException(offset.error)
    finally:
        consumer.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("publisher", "worker"))
    args = parser.parse_args()
    bootstrap_servers = os.getenv("JARO_KAFKA_BOOTSTRAP_SERVERS")
    if not bootstrap_servers:
        parser.error("Set JARO_KAFKA_BOOTSTRAP_SERVERS to the Kafka bootstrap address.")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stopping = Event()

    def stop(_signum, _frame):
        stopping.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    run = run_publisher if args.role == "publisher" else run_worker
    run(JobStore(job_root()), bootstrap_servers, stopping)


if __name__ == "__main__":
    main()
