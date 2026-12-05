"""Turn committed HDFS font registrations into searchable incremental Parquet."""

import csv
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4

from build_index import build_index, spark_session
from glyph_features import load_glyphs

# Spark resolves these paths using the Hadoop configuration's default filesystem.
ROOT = '/jaro'
FONTS = f'{ROOT}/fonts'
EVENTS = f'{FONTS}/registrations'
UPDATES = f'{ROOT}/index/updates'
CHECKPOINT = f'{ROOT}/index/checkpoint'
STATE = Path('/var/lib/jaro/ingest')


def publish_metadata(digest, source):
    with NamedTemporaryFile(mode='w', encoding='utf-8', newline='', dir=STATE, delete=False) as file:
        stage = Path(file.name)
        try:
            writer = csv.DictWriter(file, fieldnames=source.keys())
            writer.writeheader()
            writer.writerow(source)
            file.close()
            stage.replace(STATE / f'{digest}.csv')
        finally:
            stage.unlink(missing_ok=True)


def process_batch(spark, glyphs, batch, batch_id):
    context = spark.sparkContext
    jvm = context._jvm
    path = jvm.org.apache.hadoop.fs.Path
    filesystem = path(UPDATES).getFileSystem(context._jsc.hadoopConfiguration())
    for row in batch.toLocalIterator():
        event = json.loads(row.value)
        digest = event['sha256']
        source = event['source']
        if (event['version'] != 2 or not re.fullmatch(r'[0-9a-f]{64}', digest)
                or source['sha256'] != digest or source['file'] not in {
                    f'collected/{digest}/font.ttf', f'collected/{digest}/font.otf',
                }):
            raise ValueError('Invalid HDFS font registration')
        final = f'{UPDATES}/{digest}'
        if not filesystem.exists(path(f'{final}/_SUCCESS')):
            if filesystem.exists(path(final)):
                raise RuntimeError(f'Incomplete public index at {final}')
            stage = f'{UPDATES}/.staged-{digest}-{uuid4().hex}'
            try:
                count = build_index(spark, [(digest, source['file'])], FONTS, glyphs, stage)
                if not filesystem.exists(path(f'{stage}/_SUCCESS')) or not filesystem.rename(path(stage), path(final)):
                    raise RuntimeError(f'Could not publish Spark output {final}')
                print(f'Stream batch {batch_id}: indexed {digest}, {count} rows', flush=True)
            finally:
                filesystem.delete(path(stage), True)
        if not (STATE / f'{digest}.csv').exists():
            publish_metadata(digest, source)


def main():
    glyphs = load_glyphs(Path(__file__).with_name('common_glyphs.txt'))
    print(f'Streaming index uses {len(glyphs)} Hangul syllables', flush=True)
    spark = spark_session('jaro-font-stream')
    spark.conf.set('spark.sql.execution.python.udf.maxRecordsPerBatch', 1)
    try:
        registrations = spark.readStream.format('text').option('wholetext', 'true').option(
            'maxFilesPerTrigger', 8,
        ).load(EVENTS)
        query = (registrations.writeStream.option('checkpointLocation', CHECKPOINT)
                 .foreachBatch(lambda batch, batch_id: process_batch(spark, glyphs, batch, batch_id))
                 .trigger(processingTime='15 seconds').start())
        query.awaitTermination()
    finally:
        spark.stop()


if __name__ == '__main__':
    main()
