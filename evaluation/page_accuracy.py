"""Freeze page OCR captures and compare ranking policies on repeatable index snapshots."""

import argparse
from base64 import b64decode, b64encode
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from statistics import median

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

from backend.search.font_search import CaptureError, capture_feature, read_local_rows
from batch.glyph_features import FEATURE_SIZE, FEATURE_VERSION, render_glyphs
import numpy as np

GLYPHS = set((Path(__file__).resolve().parents[1] / "batch/common_glyphs.txt").read_text(encoding="utf-8").split())
SUPPORT_MARGIN = 0.04
BODY_MAX_ASPECT_RATIO = 1.1
BODY_MIN_LINES = 4
BODY_MIN_GLYPH_HEIGHT = 32
PROFILES = {
    "book": (640, 810, 27, 48, 12, "#faf6ed", "#262422"),
    "poster": (690, 390, 54, 78, 4, "#eaf0dd", "#263722"),
    "screen": (660, 440, 21, 31, 10, "#263440", "#e9f0f6"),
}
LINES = (
    "오늘 아침 한 사람이 작은 마을에 도착했다",
    "그는 길을 따라 오래된 나무 곁으로 갔다",
    "바람이 지나가고 창에 작은 빛이 들어왔다",
    "누군가 책을 다 읽고 조용히 자리에서 일어났다",
    "밖에는 눈이 내리고 하늘은 차츰 고요해졌다",
    "천천히 걸어서 글이 적힌 종이를 읽었다",
    "조금 더 기다리다 문을 닫고 앞으로 나섰다",
    "어제와 다른 하루가 시작되는 것 같았다",
    "다른 사람들은 서로 말을 하지 않았다",
    "한 사람이 다가와 그 자리에서 이야기를 했다",
    "그곳에 있던 아이는 손을 들어 인사를 했다",
    "그리고 모두는 다시 자기 일로 돌아갔다",
)

OCR = """
async ({ image, moduleUrl }) => {
  const { recognizeGlyphs } = await import(moduleUrl);
  const source = new Image();
  source.src = image;
  await source.decode();
  const { parts, total } = await recognizeGlyphs(source);
  const selected = [];
  for (const item of parts.filter(part => part.indexed)) {
    const bytes = new Uint8Array(await item.file.arrayBuffer());
    selected.push([item.glyph, btoa(Array.from(bytes, b => String.fromCharCode(b)).join('')), item.lineNumber]);
  }
  return { total, selected };
}
"""


def catalog(root):
    with (root / "fonts/sources.csv").open(encoding="utf-8-sig", newline="") as file:
        return {row["sha256"]: row for row in csv.DictReader(file)}


def render(font_path, profile):
    width, height, size, spacing, line_count, background, ink = PROFILES[profile]
    image = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(font_path), size)
    picks = []
    for line_no, line in enumerate(LINES[:line_count]):
        line_boxes = []
        x, y = 28, 38 + line_no * spacing
        for glyph in line:
            box = draw.textbbox((x, y), glyph, font=font)
            if round(x) + size >= width - 20:
                break
            draw.text((x, y), glyph, font=font, fill=ink)
            if glyph in GLYPHS and box[2] > box[0] and box[3] > box[1]:
                line_boxes.append((glyph, box))
            x += draw.textlength(glyph, font=font)
        picks.append(line_boxes)
    oracle, seen = [], set()
    for offset in range(max(map(len, picks), default=0)):
        for line_number, line in enumerate(picks):
            if offset < len(line) and line[offset][0] not in seen:
                glyph, box = line[offset]
                oracle.append((glyph, image.crop(box), line_number))
                seen.add(glyph)
        if len(oracle) >= 16:
            break
    stream = BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue(), oracle[:16]


def freeze_case(suite, page, *, name, source, profile, fold, capture, oracle):
    folder = suite / name
    folder.mkdir()
    (folder / "page.png").write_bytes(capture)
    mime = Image.MIME[Image.open(BytesIO(capture)).format]
    result = page.evaluate(OCR, {"image": f"data:{mime};base64," + b64encode(capture).decode("ascii"),
                                 "moduleUrl": "/src/ocr.js"})
    for index, (_, image, _) in enumerate(oracle):
        image.save(folder / f"oracle-{index}.png")
    for index, (_, image, _) in enumerate(result["selected"]):
        (folder / f"ocr-{index}.png").write_bytes(b64decode(image))
    return {
        "name": name, "family": source["family"], "font_id": source["sha256"], "profile": profile,
        "fold": fold, "ocr_total": result["total"], "oracle": [glyph for glyph, _, _ in oracle],
        "oracle_lines": [line for _, _, line in oracle],
        "ocr": [glyph for glyph, _, _ in result["selected"]],
        "ocr_lines": [line for _, _, line in result["selected"]],
        "page_sha256": sha256(capture).hexdigest(),
        "crop_sha256": {file.name: sha256(file.read_bytes()).hexdigest()
                        for file in folder.glob("*.png") if file.name != "page.png"},
    }


def freeze(args):
    sources = catalog(args.root)
    args.suite.mkdir(parents=True, exist_ok=False)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chrome)
        browser_version = browser.version
        page = browser.new_page()
        page.goto(args.frontend, wait_until="domcontentloaded")
        cases = []
        for font_id in args.font:
            source = sources[font_id]
            font_path = args.root / "fonts" / source["file"]
            if not font_path.is_file() and args.fallback_fonts is not None:
                font_path = args.fallback_fonts / source["file"]
            if sha256(font_path.read_bytes()).hexdigest() != font_id:
                raise ValueError(f"Font hash mismatch: {font_path}")
            for profile in PROFILES:
                capture, oracle = render(font_path, profile)
                cases.append(freeze_case(args.suite, page, name=f"{font_id[:12]}-{profile}", source=source,
                                         profile=profile, fold="calibration" if font_id in args.calibrate else "holdout",
                                         capture=capture, oracle=oracle))
        if args.pages:
            for i, item in enumerate(json.loads(args.pages.read_text(encoding="utf-8"))):
                if item["fold"] not in {"calibration", "holdout"} or item["profile"] not in PROFILES:
                    raise ValueError("Invalid captured page fold or profile")
                image = Image.open(args.pages.parent / item["image"]).convert("RGB")
                oracle = [(entry["glyph"], image.crop(entry["box"]), entry.get("line"))
                          for entry in item.get("oracle", [])]
                stream = BytesIO()
                image.save(stream, format="PNG")
                cases.append(freeze_case(args.suite, page, name=f"capture-{i:04}",
                                         source=sources[item["font_id"]], profile=item["profile"], fold=item["fold"],
                                         capture=stream.getvalue(), oracle=oracle))
        if not cases:
            raise ValueError("Provide at least one --font or --pages")
        browser.close()
    (args.suite / "cases.json").write_text(
        json.dumps({"chromium": browser_version, "cases": cases}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Frozen {len(cases)} cases in {args.suite}")


def annotate_lines(args):
    cases = json.loads((args.suite / "cases.json").read_text(encoding="utf-8"))["cases"]
    annotations = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chrome)
        page = browser.new_page()
        page.goto(args.frontend, wait_until="domcontentloaded")
        for case in cases:
            capture = (args.suite / case["name"] / "page.png").read_bytes()
            if sha256(capture).hexdigest() != case["page_sha256"]:
                raise ValueError(f"Changed frozen page: {case['name']}")
            result = page.evaluate(OCR, {"image": "data:image/png;base64," + b64encode(capture).decode("ascii"),
                                         "moduleUrl": "/src/ocr.js"})["selected"]
            expected = [(glyph, case["crop_sha256"][f"ocr-{i}.png"]) for i, glyph in enumerate(case["ocr"])]
            actual = [(glyph, sha256(b64decode(image)).hexdigest()) for glyph, image, _ in result]
            if actual != expected:
                raise ValueError(f"OCR no longer produces identical crops: {case['name']}")
            annotations[case["name"]] = [line for _, _, line in result]
        browser.close()
    args.output.write_text(json.dumps(annotations, indent=2), encoding="utf-8")
    print(f"Annotated {len(annotations)} frozen cases without changing images or crops")


def read_crops(suite, case, kind, *, feature_size=FEATURE_SIZE):
    for i, glyph in enumerate(case[kind]):
        name = f"{kind}-{i}.png"
        data = (suite / case["name"] / name).read_bytes()
        if sha256(data).hexdigest() != case["crop_sha256"][name]:
            raise ValueError(f"Changed frozen crop: {case['name']}/{name}")
        try:
            lines = case.get(f"{kind}_lines")
            yield glyph, np.array(capture_feature(data, feature_size=feature_size)), lines[i] if lines is not None else None
        except CaptureError:
            continue


def compare_index(root, excluded):
    sources = {font_id: row for font_id, row in catalog(root).items() if row["family"] not in excluded}
    matrices = defaultdict(dict)
    for row in read_local_rows(root, None):
        if row["font_id"] in sources:
            previous = matrices[row["glyph"]].setdefault(row["font_id"], row["feature"])
            if previous != row["feature"]:
                raise ValueError(f"Conflicting rows for {row['font_id']} / {row['glyph']}")
    return sources, matrices


def rank_page(crops, source, matrices, policy, *, limit=3):
    scores = defaultdict(list)
    glyph_support = Counter()
    lines = defaultdict(list)
    count = 0
    for glyph, capture, line in crops:
        entries = matrices.get(glyph)
        if not entries:
            continue
        count += 1
        ids = list(entries)
        vectors = np.asarray(list(entries.values()), dtype=np.float64)
        overlap = np.minimum(vectors, capture).sum(axis=1)
        union = np.maximum(vectors, capture).sum(axis=1)
        sims = np.divide(overlap, union, out=np.zeros_like(overlap), where=union > 0)
        distances = np.square(vectors - capture).mean(axis=1)
        for font_id, sim, distance in zip(ids, sims, distances):
            scores[font_id].append((float(sim), float(distance)))
        vote = family_scores(zip(ids, sims), source)
        glyph_support.update(supporters(vote))
        if line is not None:
            lines[line].append(dict(zip(ids, sims)))
    line_support = Counter()
    for line in lines.values():
        totals = Counter()
        for glyph_scores in line:
            totals.update(glyph_scores)
        means = ((font_id, score / len(line)) for font_id, score in totals.items())
        line_support.update(supporters(family_scores(means, source)))
    evidence = {
        "glyphs": count,
        "lines": len(lines),
        "by_family": {family: {"glyph_votes": glyph_support[family], "line_votes": line_support[family]}
                      for family in glyph_support.keys() | line_support.keys()},
    }
    ranked = []
    for font_id, values in scores.items():
        similarities = [sim for sim, _ in values]
        score = sum(similarities) / count
        if policy == "median":
            score = median(similarities + [0] * (count - len(values)))
        elif policy == "support" and lines:
            family = source[font_id]["family"]
            score = 0.70 * score + 0.15 * glyph_support[family] / count + 0.15 * line_support[family] / len(lines)
        ranked.append((score, sum(distance for _, distance in values) / len(values), font_id))
    families = {}
    for score, _, font_id in sorted(ranked, key=lambda row: (-row[0], row[1], row[2])):
        families.setdefault(source[font_id]["family"], (score, font_id))
        if len(families) == limit:
            break
    evidence["ranked_fonts"] = [font_id for _, font_id in families.values()]
    return count, [(family, score) for family, (score, _) in families.items()], evidence


def family_scores(font_scores, source):
    scores = {}
    for font_id, score in font_scores:
        family = source[font_id]["family"]
        scores[family] = max(scores.get(family, 0), score)
    return scores


def supporters(scores):
    best = max(scores.values(), default=0)
    return [family for family, score in scores.items() if score > 0 and best - score <= SUPPORT_MARGIN]


class ReferenceRenderer:
    def __init__(self, root, fallback_fonts, feature_size):
        self.roots = [root / "fonts", *([fallback_fonts] if fallback_fonts else [])]
        self.feature_size = feature_size
        self.cache = {}

    def render(self, source, font_id, glyphs):
        cached = self.cache.setdefault(font_id, {})
        missing = [glyph for glyph in glyphs if glyph not in cached]
        if missing:
            relative = Path(source["file"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError(f"Invalid font path for {font_id}")
            for root in self.roots:
                path = root / relative
                if path.is_file():
                    raw = path.read_bytes()
                    break
            else:
                raise ValueError(f"Original font missing for shortlist candidate: {font_id}")
            if sha256(raw).hexdigest() != font_id:
                raise ValueError(f"Original font hash mismatch for {font_id}")
            rendered = dict(render_glyphs(raw, missing, feature_size=self.feature_size))
            cached.update({glyph: rendered.get(glyph) for glyph in missing})
        return {glyph: cached[glyph] for glyph in glyphs if cached[glyph] is not None}


def rerank(crops, sources, coarse_index, shortlist, renderer):
    matrices = defaultdict(dict)
    glyphs = list(dict.fromkeys(glyph for glyph, _, _ in crops))
    for font_id in shortlist:
        indexed_glyphs = [glyph for glyph in glyphs if font_id in coarse_index.get(glyph, {})]
        for glyph, vector in renderer.render(sources[font_id], font_id, indexed_glyphs).items():
            matrices[glyph][font_id] = vector
    count, candidates, evidence = rank_page(crops, sources, matrices, "mean")
    evidence["shortlist"] = shortlist
    return count, candidates, evidence


def choose_resolution(suite, case, page_size):
    """Route only page-shaped captures with enough large OCR glyphs to fine comparison."""
    width, height = page_size
    lines = len(set(case.get("ocr_lines", ())))
    heights = []
    for index in range(len(case["ocr"])):
        with Image.open(suite / case["name"] / f"ocr-{index}.png") as crop:
            heights.append(crop.height)
    glyph_height = median(heights) if heights else 0
    return {
        "large_body": width / height <= BODY_MAX_ASPECT_RATIO and lines >= BODY_MIN_LINES
        and glyph_height >= BODY_MIN_GLYPH_HEIGHT,
        "aspect_ratio": width / height,
        "ocr_lines": lines,
        "median_crop_height": glyph_height,
    }


def snapshot(suite, cases, root, excluded, policies, *, highres=None, shortlist_size=8, fallback_fonts=None):
    sources, matrices = compare_index(root, excluded)
    available = {sources[font_id]["family"] for entries in matrices.values() for font_id in entries}
    renderer = ReferenceRenderer(root, fallback_fonts, highres) if highres else None
    results = []
    for case in cases:
        image = suite / case["name"] / "page.png"
        if sha256(image.read_bytes()).hexdigest() != case["page_sha256"]:
            raise ValueError(f"Changed frozen page: {image}")
        route = None
        if "selective_highres" in policies:
            with Image.open(image) as page_image:
                route = choose_resolution(suite, case, page_image.size)
        for kind in ("ocr", "oracle"):
            if len(case[kind]) > 16:
                raise ValueError(f"Expected no more than 16 crops: {case['name']}/{kind}")
            crops = list(read_crops(suite, case, kind))
            rerender = "highres" in policies or bool(route and route["large_body"])
            if rerender:
                _, _, coarse = rank_page(crops, sources, matrices, "mean", limit=shortlist_size)
                fine_crops = list(read_crops(suite, case, kind, feature_size=highres))
            for policy in policies:
                fine = policy == "highres" or (policy == "selective_highres" and route["large_body"])
                if fine:
                    count, candidates, evidence = rerank(fine_crops, sources, matrices, coarse["ranked_fonts"], renderer)
                else:
                    count, candidates, evidence = rank_page(crops, sources, matrices, policy)
                results.append(dict(case=case["name"], family=case["family"], profile=case["profile"],
                                    fold=case["fold"], registered=case["family"] in available,
                                    input=kind, compared=count, policy=policy, candidates=candidates,
                                    feature_size=highres if fine else FEATURE_SIZE,
                                    route=route if policy == "selective_highres" else None, support=evidence))
    return results


def accepts(candidates, threshold, margin):
    if len(candidates) < 2:
        return False
    return candidates[0][1] >= threshold and candidates[0][1] - candidates[1][1] >= margin


def summarize(rows, threshold, margin):
    totals = Counter()
    reference = {(row["case"], row["policy"]): row for row in rows if row["input"] == "oracle"}
    for row in (row for row in rows if row["input"] == "ocr"):
        names = [family for family, _ in row["candidates"]]
        admitted = accepts(row["candidates"], threshold, margin)
        hits = row["family"] in names
        totals["cases"] += 1
        totals["registered"] += row["registered"]
        totals["top1"] += admitted and bool(names) and names[0] == row["family"]
        totals["top3"] += admitted and hits
        totals["unregistered_false_accept"] += admitted and not row["registered"]
        totals["rejected"] += not admitted
        if not row["registered"]:
            totals["failure_unregistered"] += 1
        elif not hits:
            oracle = reference[row["case"], row["policy"]]
            comparable_oracle = oracle["compared"] and (row["policy"] != "support" or oracle["support"]["lines"])
            helped = comparable_oracle and row["family"] in [family for family, _ in oracle["candidates"]]
            if not row["compared"] or helped:
                totals["failure_ocr_or_crop"] += 1
            elif comparable_oracle:
                totals["failure_rank"] += 1
            else:
                totals["failure_unresolved"] += 1
    return dict(totals)


def fit_thresholds(rows, policy, default):
    calibration = [r for r in rows if r["policy"] == policy and r["fold"] == "calibration"]
    known = sum(bool(r["registered"]) for r in calibration if r["input"] == "ocr")
    unknown = sum(not r["registered"] for r in calibration if r["input"] == "ocr")
    if not known or not unknown:
        return default
    def objective(pair):
        result = summarize(calibration, *pair)
        return (result.get("top3", 0) / known - result.get("unregistered_false_accept", 0) / unknown,
                result.get("top1", 0) / known, -pair[0], -pair[1])
    grid = [(score / 100, margin / 100) for score in range(20, 81, 5) for margin in (0, 1, 2, 4, 8)]
    return max(grid, key=objective)


def score(args):
    cases = json.loads((args.suite / "cases.json").read_text(encoding="utf-8"))["cases"]
    policies = ["mean", "median"]
    if args.lines:
        annotations = json.loads(args.lines.read_text(encoding="utf-8"))
        for case in cases:
            case["ocr_lines"] = annotations[case["name"]]
    if all("ocr_lines" in case for case in cases):
        for case in cases:
            lines = case["ocr_lines"]
            if len(lines) != len(case["ocr"]) or any(type(line) is not int or line < 0 for line in lines):
                raise ValueError(f"Invalid OCR line annotations: {case['name']}")
        policies.append("support")
    if args.selective_highres and not (args.highres and all("ocr_lines" in case for case in cases)):
        raise ValueError("Selective reranking requires --highres and OCR line annotations")
    if args.highres:
        policies.append("selective_highres" if args.selective_highres else "highres")
    details = {}
    summary = {}
    configurations = [("baseline", args.baseline, set(args.exclude_baseline))]
    if args.expanded:
        configurations.append(("expanded", args.expanded, set(args.exclude_expanded)))
    thresholds = {}
    for label, root, excluded in configurations:
        rows = snapshot(args.suite, cases, root, excluded, policies, highres=args.highres,
                        shortlist_size=args.shortlist, fallback_fonts=args.fallback_fonts)
        details[label] = rows
        summary[label] = {}
        for policy in policies:
            if label == "baseline":
                thresholds[policy] = fit_thresholds(rows, policy, (args.min_score, args.min_margin))
            for fold in ("calibration", "holdout"):
                subset = [r for r in rows if r["policy"] == policy and r["fold"] == fold]
                summary[label][f"{policy}/{fold}"] = {
                    "forced": summarize(subset, 0, 0),
                    "with_abstention": summarize(subset, *thresholds[policy]),
                    "by_profile": {profile: {
                        "forced": summarize([r for r in subset if r["profile"] == profile], 0, 0),
                        "with_abstention": summarize([r for r in subset if r["profile"] == profile],
                                                     *thresholds[policy]),
                    } for profile in sorted({r["profile"] for r in subset})},
                }
                if policy == "selective_highres":
                    summary[label][f"{policy}/{fold}"]["routed_to_highres"] = sum(
                        r["input"] == "ocr" and r["feature_size"] == args.highres for r in subset)
    report = {"feature_version": FEATURE_VERSION, "thresholds": thresholds,
              "highres": {"feature_size": args.highres, "shortlist": args.shortlist} if args.highres else None,
              "summary": summary, "rows": details}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    f = commands.add_parser("freeze")
    f.add_argument("--root", type=Path, required=True)
    f.add_argument("--suite", type=Path, required=True)
    f.add_argument("--frontend", default="http://127.0.0.1:5173/")
    f.add_argument("--chrome", required=True)
    f.add_argument("--font", action="append", default=[])
    f.add_argument("--pages", type=Path, help="JSON list of separately captured pages with known font IDs")
    f.add_argument("--fallback-fonts", type=Path)
    f.add_argument("--calibrate", action="append", default=[])
    a = commands.add_parser("annotate-lines")
    a.add_argument("--suite", type=Path, required=True)
    a.add_argument("--frontend", default="http://127.0.0.1:5173/")
    a.add_argument("--chrome", required=True)
    a.add_argument("--output", type=Path, required=True)
    s = commands.add_parser("score")
    s.add_argument("--suite", type=Path, required=True)
    s.add_argument("--baseline", type=Path, required=True)
    s.add_argument("--exclude-baseline", action="append", default=[])
    s.add_argument("--expanded", type=Path)
    s.add_argument("--exclude-expanded", action="append", default=[])
    s.add_argument("--output", type=Path, required=True)
    s.add_argument("--lines", type=Path, help="Verified OCR line annotations for an older suite")
    s.add_argument("--highres", type=int, choices=(64, 96), help="Rerank shortlisted fonts at this size")
    s.add_argument("--selective-highres", action="store_true", help="Use high resolution only on large body text")
    s.add_argument("--shortlist", type=int, choices=range(3, 17), default=8)
    s.add_argument("--fallback-fonts", type=Path)
    s.add_argument("--min-score", type=float, default=0.45)
    s.add_argument("--min-margin", type=float, default=0.035)
    args = parser.parse_args()
    if args.command == "freeze":
        freeze(args)
    elif args.command == "annotate-lines":
        annotate_lines(args)
    else:
        score(args)


if __name__ == "__main__":
    main()
