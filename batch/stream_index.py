"""Render newly registered local fonts with Spark Structured Streaming."""

import argparse
from functools import partial
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory

from filelock import FileLock
from pyspark.sql import functions as F, types as T

from build_index import spark_session
from glyph_features import FEATURE_VERSION, render_registration
from index_store import read_search_index


FEATURE_SCHEMA = T.StructType([
    T.StructField("font_id", T.StringType(), False),
    T.StructField("glyph", T.StringType(), False),
    T.StructField("feature", T.ArrayType(T.FloatType(), containsNull=False), False),
    T.StructField("feature_version", T.StringType(), False),
])


def parse_registration(value):
    try:
        event = json.loads(value)
        if not isinstance(event, dict) or type(event.get("version")) is not int or event["version"] != 1:
            raise ValueError()
        digest, name = event.get("sha256"), event.get("file")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
            raise ValueError()
        if not isinstance(name, str) or re.search(r'[\x00-\x1f<>:"\\|?*]', name):
            raise ValueError()
        file = PurePosixPath(name)
        if file.is_absolute() or ".." in file.parts or file.suffix.lower() not in {".ttf", ".otf"}:
            raise ValueError()
        return digest.lower(), file.as_posix()
    except (TypeError, ValueError, RecursionError):
        return None


def write_micro_batch(frame, batch_id, *, fonts_root, glyphs, updates, indexed):
    events = sorted((row.registration, row.value) for row in frame.collect())
    if not events:
        return

    # The same input files have the same commit directory even after a checkpoint reset.
    identity = events if len(glyphs) == 1 else [glyphs, events]
    fingerprint = sha256(json.dumps(identity, ensure_ascii=True).encode("utf-8")).hexdigest()
    destination = updates / fingerprint
    if destination.exists():
        return

    reports = []
    candidates = {}
    for registration, value in events:
        entry = parse_registration(value)
        report = {"registration": registration, "batch_id": batch_id}
        if entry is None:
            reports.append(dict(report, status="invalid_registration"))
            continue
        digest, filename = entry
        report.update(font_id=digest, file=filename)
        pending = [glyph for glyph in glyphs if (digest, glyph) not in indexed]
        if not pending or entry in candidates:
            reports.append(dict(report, status="duplicate"))
        else:
            candidates[entry] = (report, pending)

    spark = frame.sparkSession
    features = []
    new_keys = set()
    if candidates:
        worker = partial(render_registration, fonts_root=str(fonts_root))
        work = [(entry, candidates[entry][1]) for entry in sorted(candidates)]
        partitions = min(len(work), spark.sparkContext.defaultParallelism)
        results = spark.sparkContext.parallelize(work, partitions).map(worker).collect()
        for entry, status, vectors in results:
            digest, _ = entry
            report, pending = candidates[entry]
            if vectors:
                added = []
                for glyph, feature in vectors:
                    if (digest, glyph) in new_keys:
                        continue
                    features.append((digest, glyph, feature, FEATURE_VERSION))
                    new_keys.add((digest, glyph))
                    added.append(glyph)
                status = "indexed" if added else "duplicate"
                report["glyphs_indexed"] = added
                report["glyphs_missing"] = sorted(set(pending) - {glyph for glyph, _ in vectors})
            reports.append(dict(report, status=status))

    # Publish features and their outcome report together on the same filesystem.
    with TemporaryDirectory(prefix=".font-index-", dir=updates) as temporary:
        staged = Path(temporary) / "commit"
        staged.mkdir()
        if features:
            spark.createDataFrame(features, FEATURE_SCHEMA).coalesce(1).write.parquet(
                str(staged / "features")
            )
        with (staged / "results.jsonl").open("w", encoding="utf-8") as stream:
            for report in reports:
                stream.write(json.dumps(report, ensure_ascii=False) + "\n")
        staged.rename(destination)
    indexed.update(new_keys)
    print(f"Batch {batch_id}: {len(new_keys)} font-glyph rows from {len(reports)} registrations",
          flush=True)


def stream_index(spark, fonts_root, inbox, initial, updates, checkpoint, available_now, max_files):
    if not initial.is_dir():
        raise ValueError(f"Initial index not found: {initial}. Run batch/build_index.py first.")
    paths = (inbox, initial, updates, checkpoint)
    if any(a == b or a.is_relative_to(b) or b.is_relative_to(a) for a, b in combinations(paths, 2)):
        raise ValueError("Inbox, initial index, updates and checkpoint must be separate directories")
    for directory in (inbox, updates, checkpoint):
        directory.mkdir(parents=True, exist_ok=True)

    # Allow only one writer to publish to each local index and checkpoint.
    with (FileLock(str(updates / ".writer.lock"), timeout=0),
          FileLock(str(checkpoint / ".writer.lock"), timeout=0)):
        records = read_search_index(spark, initial, updates).select(
            "font_id", "glyph", "feature_version"
        ).collect()
        initial_profiles = spark.read.parquet(str(initial)).select("glyph", "feature_version").distinct()
        glyphs = sorted(row.glyph for row in initial_profiles.collect()
                        if row.feature_version == FEATURE_VERSION)
        if not glyphs:
            raise ValueError("No glyphs with the current feature version in the initial index")
        indexed = {(row.font_id, row.glyph) for row in records if row.feature_version == FEATURE_VERSION}

        scope = {"glyph": glyphs[0]} if len(glyphs) == 1 else {"glyphs": glyphs}
        config = dict(inbox=str(inbox), fonts_root=str(fonts_root), initial=str(initial),
                      updates=str(updates), feature_version=FEATURE_VERSION, **scope)
        binding = checkpoint / "_kingsejong_config.json"
        if binding.exists():
            if json.loads(binding.read_text(encoding="utf-8")) != config:
                raise ValueError("This checkpoint is bound to a different index or registration inbox")
        else:
            tmp = binding.with_suffix(".tmp")
            tmp.write_text(json.dumps(config), encoding="utf-8")
            tmp.replace(binding)

        spark.sparkContext.addPyFile(str(Path(__file__).with_name("glyph_features.py").resolve()))
        incoming = (
            spark.readStream.format("text")
            .option("wholetext", True)
            .option("pathGlobFilter", "*.json")
            .option("maxFilesPerTrigger", max_files)
            .load(str(inbox))
            .select("value", F.input_file_name().alias("registration"))
        )
        sink = incoming.writeStream.option("checkpointLocation", str(checkpoint)).foreachBatch(
            partial(write_micro_batch, fonts_root=fonts_root, glyphs=glyphs, updates=updates, indexed=indexed)
        )
        query = (sink.trigger(availableNow=True) if available_now
                 else sink.trigger(processingTime="5 seconds")).start()
        try:
            query.awaitTermination()
        finally:
            if query.isActive:
                query.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fonts-root", type=Path, default=Path("data/fonts"))
    parser.add_argument("--inbox", type=Path, help="Defaults to <fonts-root>/registrations")
    parser.add_argument("--initial", type=Path, default=Path("data/index/initial"))
    parser.add_argument("--updates", type=Path, default=Path("data/index/updates"))
    parser.add_argument("--checkpoint", type=Path, default=Path("data/index/stream-checkpoint"))
    parser.add_argument("--available-now", action="store_true", help="Process pending files and exit")
    parser.add_argument("--max-files", type=int, default=8, help="Maximum registrations per micro-batch")
    args = parser.parse_args()
    if args.max_files < 1:
        parser.error("--max-files must be positive")
    fonts = args.fonts_root.resolve()
    inbox = (args.inbox or fonts / "registrations").resolve()
    spark = spark_session("kingsejong-font-index-stream")
    try:
        stream_index(spark, fonts, inbox, args.initial.resolve(), args.updates.resolve(),
                     args.checkpoint.resolve(), args.available_now, args.max_files)
    except KeyboardInterrupt:
        pass
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
