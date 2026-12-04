"""Build the initial Hangul font search index as Spark Parquet."""

import argparse
import csv
import os
from pathlib import Path, PurePosixPath
import re
import sys

from pyspark import SparkConf
from pyspark.sql import SparkSession, functions as F, types as T

from glyph_features import FEATURE_VERSION, normalize_glyph, render_feature


def read_manifest(path: Path, limit: int | None):
    """Get relative files and verified IDs from the collector's manifest."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"file", "sha256"}.issubset(reader.fieldnames or []):
            raise ValueError("sources.csv must contain file and sha256 columns")

        entries = {}
        for row_number, row in enumerate(reader, start=2):
            name = row.get("file") or ""
            file = PurePosixPath(name)
            digest = (row.get("sha256") or "").lower()
            if (file.is_absolute() or ".." in file.parts or "\\" in name or ":" in name
                    or file.suffix.lower() not in {".ttf", ".otf"}
                    or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                raise ValueError(f"Invalid font file or SHA-256 at {path}:{row_number}")
            if digest in entries and entries[digest] != file.as_posix():
                raise ValueError(f"Multiple files with the same SHA-256 at {path}:{row_number}")
            entries[digest] = file.as_posix()
            if limit is not None and len(entries) == limit:
                break

    if not entries:
        raise ValueError(f"No fonts listed in {path}")
    return list(entries.items())


def build_index(spark: SparkSession, entries, fonts_root: str, glyph: str, output: str):
    spark.sparkContext.addPyFile(str(Path(__file__).with_name("glyph_features.py").resolve()))
    root = fonts_root.rstrip("/")
    paths = [f"{root}/{file}" for _, file in entries]
    render = F.udf(render_feature, T.ArrayType(T.FloatType(), containsNull=False))
    rendered = (
        spark.read.format("binaryFile").load(paths)
        .select(F.sha2("content", 256).alias("font_id"),
                render("content", F.lit(glyph)).alias("feature"))
        .cache()
    )
    try:
        expected_ids = {digest for digest, _ in entries}
        actual_ids = [row.font_id for row in rendered.select("font_id").collect()]
        if set(actual_ids) != expected_ids or len(actual_ids) != len(expected_ids):
            missing = sorted(expected_ids - set(actual_ids))
            raise ValueError(f"Font hashes do not match the manifest; missing IDs: {missing}")
        index = rendered.where(F.col("feature").isNotNull()).select(
            "font_id", F.lit(glyph).alias("glyph"), "feature",
            F.lit(FEATURE_VERSION).alias("feature_version")
        )
        count = index.count()
        if not count:
            raise ValueError(f"No supported glyphs for {glyph!r}; nothing to index")
        index.write.mode("errorifexists").parquet(output)
        return count
    finally:
        rendered.unpersist()


def spark_session(app_name):
    builder = SparkSession.builder.appName(app_name)
    conf = SparkConf()
    if conf.get("spark.master", "local[2]").startswith("local"):
        os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    if not conf.contains("spark.master"):
        builder = builder.master("local[2]")
    return builder.getOrCreate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("data/fonts/sources.csv"))
    parser.add_argument("--fonts-root", default="data/fonts", help="Executor-readable path or HDFS URI")
    parser.add_argument("--glyph", default="가", help="One precomposed Hangul syllable")
    parser.add_argument("--output", default="data/index/initial", help="New Parquet directory")
    parser.add_argument("--limit", type=int, help="Use only the first N manifest fonts for a smoke run")
    args = parser.parse_args()
    try:
        glyph = normalize_glyph(args.glyph)
    except ValueError as error:
        parser.error(str(error))
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")

    entries = read_manifest(args.manifest, args.limit)
    spark = spark_session("kingsejong-initial-font-index")
    # Each Python UDF input is a whole font file, sometimes several MiB.
    spark.conf.set("spark.sql.execution.python.udf.maxRecordsPerBatch", 1)
    spark.conf.set("spark.sql.files.maxPartitionBytes", 32 * 1024 * 1024)
    try:
        count = build_index(spark, entries, args.fonts_root, glyph, args.output)
        print(f"Indexed {count}/{len(entries)} fonts for {glyph!r}: {args.output}")
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
