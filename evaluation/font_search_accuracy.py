"""Evaluate font search with labeled captures rendered independently in Chromium."""

import argparse
from base64 import b64decode, b64encode
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pyarrow.parquet as parquet
from playwright.sync_api import Error as BrowserError, sync_playwright

from backend.search.font_search import DATA_ROOT, CaptureError, capture_feature, search_fonts
from batch.glyph_features import FEATURE_VERSION
from batch.index_store import index_paths

PROFILES = [
    {"name": "light", "width": 208, "height": 164, "size": 104,
     "bg": "#fcfcfc", "ink": "#242424", "mime": "image/png", "suffix": "png", "quality": 1},
    {"name": "dark", "width": 166, "height": 144, "size": 88,
     "bg": "#252525", "ink": "#eeeeee", "mime": "image/png", "suffix": "png", "quality": 1},
    {"name": "small_jpeg", "width": 92, "height": 82, "size": 42,
     "bg": "#efefef", "ink": "#373737", "mime": "image/jpeg", "suffix": "jpg", "quality": 0.72},
]

RENDER = """
async ({ encoded, glyphs, profiles }) => {
  const bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
  const face = new FontFace('BenchmarkFace', bytes.buffer);
  await face.load();
  document.fonts.add(face);
  try {
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    return glyphs.flatMap(glyph => profiles.map(profile => {
      canvas.width = profile.width;
      canvas.height = profile.height;
      ctx.font = profile.size + 'px BenchmarkFace';
      const bounds = ctx.measureText(glyph);
      ctx.fillStyle = profile.bg;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.fillStyle = profile.ink;
      ctx.fillText(glyph,
        (canvas.width + bounds.actualBoundingBoxLeft - bounds.actualBoundingBoxRight) / 2,
        (canvas.height + bounds.actualBoundingBoxAscent - bounds.actualBoundingBoxDescent) / 2);
      return [glyph, profile.name, canvas.toDataURL(profile.mime, profile.quality).split(',')[1]];
    }));
  } finally {
    document.fonts.delete(face);
  }
}
"""

HITS = ("family_top1", "family_top3", "style_top1", "style_top3")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def prepare(root, glyphs):
    with (root / "fonts" / "sources.csv").open(encoding="utf-8-sig", newline="") as stream:
        sources = {row["sha256"]: row for row in csv.DictReader(stream)}
    dirs = index_paths(root / "index" / "initial", root / "index" / "updates")
    files = [file for directory in dirs for file in sorted(Path(directory).glob("*.parquet"))]
    table = parquet.read_table(
        files, filters=[("glyph", "in", glyphs), ("feature_version", "=", FEATURE_VERSION)]
    )
    rows = defaultdict(dict)
    for item in table.to_pylist():
        font_id = item["font_id"]
        previous = rows[item["glyph"]].setdefault(font_id, item["feature"])
        if previous != item["feature"]:
            raise ValueError(f"Conflicting features for {item['glyph']} / {font_id}")

    index = {}
    for glyph in glyphs:
        entries = sorted(rows[glyph].items())
        if not entries:
            raise ValueError(f"Index does not contain {glyph!r}")
        font_ids, vectors = zip(*entries)
        for font_id in font_ids:
            if font_id not in sources:
                raise ValueError(f"Font {font_id} not found in source catalog")
        index[glyph] = (font_ids, np.asarray(vectors, dtype=np.float64))
    return sources, index


def rank(feature, glyph_index, sources):
    """Rank by weighted overlap, then MSE and SHA-256, with one result per family."""
    font_ids, matrix = glyph_index
    overlaps = np.minimum(matrix, feature).sum(axis=1)
    unions = np.maximum(matrix, feature).sum(axis=1)
    similarities = np.divide(overlaps, unions, out=np.zeros_like(overlaps), where=unions > 0)
    distances = np.square(matrix - feature).mean(axis=1)
    families = set()
    top = []
    for offset in np.lexsort((font_ids, distances, -similarities)):
        font_id = font_ids[offset]
        family = sources[font_id]["family"]
        if family in families:
            continue
        families.add(family)
        top.append(font_id)
        if len(top) == 3:
            break
    return top


def summarize(records, groups):
    result = {}
    for row in records:
        key = tuple(row[group] for group in groups)
        record = result.setdefault(key, dict(zip(groups, key)) | {
            "samples": 0, "scored": 0, "failed": 0, **dict.fromkeys(HITS, 0)
        })
        record["samples"] += 1
        record["scored"] += row["status"] == "ok"
        record["failed"] += row["status"] != "ok"
        for hit in HITS:
            record[hit] += row[hit]
    return [
        record | {f"{hit}_pct": round(100 * record[hit] / record["samples"], 2) for hit in HITS}
        for _, record in sorted(result.items())
    ]


def score_all(root, output, executable, glyphs, sources, index):
    source_fonts = sorted({font_id for ids, _ in index.values() for font_id in ids})
    records = []
    api_checks = set()
    browser_errors = []
    profiles = {profile["name"]: profile for profile in PROFILES}

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable)
        browser_version = browser.version
        page = browser.new_page()
        for position, font_id in enumerate(source_fonts, start=1):
            source = sources[font_id]
            font_path = root / "fonts" / source["file"]
            raw = font_path.read_bytes()
            if sha256(raw).hexdigest() != font_id:
                raise ValueError(f"Font hash mismatch: {font_path}")

            letters = [glyph for glyph in glyphs if font_id in index[glyph][0]]
            try:
                captures = page.evaluate(RENDER, {
                    "encoded": b64encode(raw).decode("ascii"), "glyphs": letters, "profiles": PROFILES
                })
            except BrowserError as error:
                browser_errors.append({"family": source["family"], "style": source["style"],
                                       "font_id": font_id, "error": str(error)})
                captures = [(glyph, profile, None) for glyph in letters for profile in profiles]

            for glyph, profile, encoded in captures:
                record = dict(
                    glyph=glyph, profile=profile, font_id=font_id, family=source["family"],
                    style=source["style"], capture="", status="render_error",
                    family_rank=0, style_rank=0, **dict.fromkeys(HITS, 0), predicted_ids=""
                )
                if encoded is not None:
                    file = output / "captures" / font_id / f"{ord(glyph):04X}-{profile}.{profiles[profile]['suffix']}"
                    file.parent.mkdir(parents=True, exist_ok=True)
                    image = b64decode(encoded)
                    file.write_bytes(image)
                    record["capture"] = file.relative_to(output).as_posix()
                    try:
                        feature = capture_feature(image)
                    except CaptureError:
                        record["status"] = "capture_error"
                    else:
                        top = rank(feature, index[glyph], sources)
                        checkpoint = (glyph, profile)
                        if checkpoint not in api_checks:
                            returned = search_fonts(feature, glyph, root=root)
                            if top != [candidate["font_id"] for candidate in returned]:
                                raise ValueError(f"Benchmark and service disagree for {checkpoint}")
                            api_checks.add(checkpoint)
                        family_rank = next((i for i, other in enumerate(top, 1)
                                            if sources[other]["family"] == source["family"]), 0)
                        style_rank = next((i for i, other in enumerate(top, 1)
                                           if (sources[other]["family"], sources[other]["style"])
                                           == (source["family"], source["style"])), 0)
                        record.update(
                            status="ok", family_rank=family_rank, style_rank=style_rank,
                            family_top1=int(family_rank == 1), family_top3=int(family_rank > 0),
                            style_top1=int(style_rank == 1), style_top3=int(style_rank > 0),
                            predicted_ids=" ".join(top),
                        )
                records.append(record)
            if position % 20 == 0:
                print(f"Processed {position}/{len(source_fonts)} fonts", flush=True)
        browser.close()
    return records, browser_errors, browser_version, api_checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA_ROOT)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chrome", help="Optional path to an installed Chromium executable")
    args = parser.parse_args()
    glyphs = (Path(__file__).resolve().parents[1] / "batch" / "common_glyphs.txt").read_text(
        encoding="utf-8-sig"
    ).split()
    if not glyphs or len(glyphs) != len(set(glyphs)):
        raise ValueError("The evaluation glyph list must be nonempty and unique")
    sources, index = prepare(args.data, glyphs)
    args.output.mkdir(parents=True, exist_ok=False)
    records, errors, browser, checks = score_all(args.data, args.output, args.chrome, glyphs, sources, index)
    write_csv(args.output / "predictions.csv", records)
    for name, groups in {
        "by-family": ["family"],
        "by-family-style": ["family", "style"],
        "by-style": ["style"],
        "by-glyph": ["glyph"],
        "by-profile": ["profile"],
    }.items():
        write_csv(args.output / f"{name}.csv", summarize(records, groups))

    styles = Counter(family for family, _ in {(r["family"], r["style"]) for r in records})
    multi_style = [row for row in records if styles[row["family"]] > 1]
    summary = {
        "glyphs": glyphs, "font_files": len({row["font_id"] for row in records}),
        "families": len(styles), "browser": browser, "profiles": PROFILES,
        "outcomes": dict(Counter(row["status"] for row in records)),
        "service_ranking_checks": len(checks), "browser_errors": errors,
        "overall": summarize(records, [])[0],
        "multi_style_families_only": summarize(multi_style, [])[0] if multi_style else None,
    }
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
    print(json.dumps(summary["overall"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
