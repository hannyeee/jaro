"""Read the initial and committed incremental Parquet files as a single index."""

from pathlib import Path


def index_paths(initial="data/index/initial", updates="data/index/updates"):
    paths = [str(Path(initial).resolve())]
    for shard in sorted(Path(updates).glob("*/features")):
        if not shard.parent.name.startswith(".") and shard.is_dir():
            paths.append(str(shard.resolve()))
    return paths


def read_search_index(spark, initial="data/index/initial", updates="data/index/updates"):
    return spark.read.parquet(*index_paths(initial, updates))
