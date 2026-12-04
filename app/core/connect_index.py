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
    paths = [initial]
    if updates:
        # Only public commit directories are eligible. Staging directories start with a dot.
        paths.append(updates.rstrip("/") + "/[0-9a-f]*/")
    try:
        frame = connect_session(endpoint).read.option("recursiveFileLookup", "true").parquet(*paths)
        frame = frame.where(sql.col("feature_version") == feature_version)
        if glyph is not None:
            frame = frame.where(sql.col("glyph") == glyph)
        # The service catalog is published independently of HDFS features.
        return frame.where(sql.col("font_id").isin(*published_font_ids)).select(
            "font_id", "glyph", "feature",
        ).collect()
    except (PySparkException, RpcError) as error:
        raise OSError("Spark Connect could not query the HDFS font index") from error
