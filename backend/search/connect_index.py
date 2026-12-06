"""Read the published HDFS font index through Spark Connect."""

import logging
import os
from threading import Lock


_sessions = {}
_session_lock = Lock()
logger = logging.getLogger(__name__)
_expired_conditions = {
    "INVALID_HANDLE.SESSION_CLOSED",
    "INVALID_HANDLE.SESSION_NOT_FOUND",
}


def _new_session(endpoint):
    from pyspark.sql import SparkSession

    return SparkSession.builder.remote(endpoint).create()


def connect_session(endpoint, *, replace=None):
    with _session_lock:
        current = _sessions.get(endpoint)
        if current is None or (replace is not None and current is replace):
            current = _new_session(endpoint)
            _sessions[endpoint] = current
        return current


def _can_reconnect(error):
    from grpc import RpcError, StatusCode

    if isinstance(error, RpcError):
        return error.code() == StatusCode.UNAVAILABLE
    # Some Spark Connect versions wrap server-side conditions in UnknownException.
    return error.getCondition() in _expired_conditions or any(
        f"[{condition}]" in str(error) for condition in _expired_conditions
    )


def _read_rows(session, glyph, feature_version, published_font_ids):
    from pyspark.errors import PySparkException
    from pyspark.sql import functions as sql

    initial = os.environ["KINGSEJONG_HDFS_INITIAL"]
    updates = os.environ.get("KINGSEJONG_HDFS_UPDATES")
    reader = session.read.option("recursiveFileLookup", "true")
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


def read_connect_rows(endpoint, glyph, feature_version, published_font_ids):
    from pyspark.errors import PySparkException
    from grpc import RpcError
    try:
        session = None
        try:
            session = connect_session(endpoint)
            return _read_rows(session, glyph, feature_version, published_font_ids)
        except (PySparkException, RpcError) as error:
            if not _can_reconnect(error):
                raise
            logger.warning("Spark Connect session unavailable; retrying font index read")
        session = connect_session(endpoint, replace=session)
        return _read_rows(session, glyph, feature_version, published_font_ids)
    except (PySparkException, RpcError) as error:
        raise OSError("Spark Connect could not query the HDFS font index") from error
