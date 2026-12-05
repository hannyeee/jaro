"""Read the published HDFS font index through Spark Connect."""

from functools import lru_cache
import os


@lru_cache(maxsize=1)
def connect_session(endpoint):
    from pyspark.sql import SparkSession

    return SparkSession.builder.remote(endpoint).getOrCreate()


def read_connect_rows(endpoint, glyph, feature_version, published_font_ids):
    from pyspark.errors import PySparkException
    from pyspark.sql import functions as sql
    from grpc import RpcError

    initial = os.environ["KINGSEJONG_HDFS_INITIAL"]
    updates = os.environ.get("KINGSEJONG_HDFS_UPDATES")
    try:
        reader = connect_session(endpoint).read.option("recursiveFileLookup", "true")
        frame = reader.parquet(initial)
        if updates:
            # The glob excludes hidden staging directories and may be empty on first boot.
            try:
                incremental = reader.parquet(updates.rstrip("/") + "/[0-9a-f]*/")
                incremental.schema  # Resolve the path before constructing the union.
            except PySparkException as error:
                if error.getCondition() != "PATH_NOT_FOUND":
                    raise
            else:
                frame = frame.unionByName(incremental)
        frame = frame.where(sql.col("feature_version") == feature_version)
        if isinstance(glyph, list):
            frame = frame.where(sql.col("glyph").isin(*glyph))
        elif glyph is not None:
            frame = frame.where(sql.col("glyph") == glyph)
        # The service catalog is published independently of HDFS features.
        return frame.where(sql.col("font_id").isin(*published_font_ids)).select(
            "font_id", "glyph", "feature",
        ).collect()
    except (PySparkException, RpcError) as error:
        raise OSError("Spark Connect could not query the HDFS font index") from error
