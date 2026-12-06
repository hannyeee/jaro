"""Match public Noonnu sitemap entries against collected sources."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import re
from xml.etree import ElementTree

import requests

from collect import NOONNU, USER_AGENT, Web, write_atomic


FONT_PAGE = re.compile(r"https://noonnu\.cc/(?:[a-z]{2}/)?font_page/(\d+)/?")


def page_ids(catalogs, *, allow_missing_column=False):
    result = set()
    for path in catalogs:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream)
            if "noonnu_url" not in (rows.fieldnames or ()):
                if allow_missing_column:
                    continue
                raise ValueError(f"Missing noonnu_url in {path}")
            for row in rows:
                match = FONT_PAGE.fullmatch((row["noonnu_url"] or "").strip())
                if match:
                    result.add(match[1])
    return result


def sitemap():
    url = f"{NOONNU}/sitemap.xml"
    with requests.Session() as session:
        web = Web(session)
        robots, _ = web.get(f"{NOONNU}/robots.txt", noonnu=True)
        web.robots.parse(robots.decode("utf-8").splitlines())
        if not web.robots.can_fetch(USER_AGENT, url):
            raise ValueError("Noonnu robots.txt does not allow the public sitemap")
        content, _ = web.get(url, noonnu=True)
    root = ElementTree.fromstring(content)
    pages = {}
    for entry in root.findall("{*}url"):
        match = FONT_PAGE.fullmatch(entry.findtext("{*}loc") or "")
        if match:
            date = entry.findtext("{*}lastmod") or ""
            pages[match[1]] = max(date, pages.get(match[1], ""))
    if not pages:
        raise ValueError("No font pages found in sitemap")
    return pages


def write_rows(path, rows):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=("id", "noonnu_url", "last_modified", "delta", "status"))
    writer.writeheader()
    writer.writerows(rows)
    write_atomic(path, stream.getvalue().encode("utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--production", type=Path, action="append", required=True)
    parser.add_argument("--completed-dir", type=Path)
    parser.add_argument("--staging", type=Path)
    parser.add_argument("--approved", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    known = page_ids(args.production)
    if args.completed_dir:
        completed = (p for p in args.completed_dir.glob("*.csv") if re.fullmatch("[0-9a-f]{64}", p.stem))
        known |= page_ids(completed, allow_missing_column=True)
    staged = page_ids([args.staging]) if args.staging and args.staging.is_file() else set()
    approved = {match[1] for row in json.loads(args.approved.read_text(encoding="utf-8-sig"))
                if (match := FONT_PAGE.fullmatch(row["noonnu_url"]))}
    args.output.mkdir(parents=True, exist_ok=True)
    state = args.output / "catalog-state.json"
    before = json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
    observed = sitemap()
    rows = []
    counts = Counter()
    for page_id, modified in sorted(observed.items(), key=lambda item: int(item[0])):
        delta = "new" if page_id not in before else "changed" if before[page_id] != modified else "unchanged"
        if page_id in known:
            status = "in_production"
        elif page_id in staged:
            status = "in_raw_staging"
        elif page_id in approved:
            status = "approved"
        else:
            status = "review_required"
        counts[status] += 1
        rows.append(dict(id=page_id, noonnu_url=f"{NOONNU}/font_page/{page_id}",
                         last_modified=modified, delta=delta, status=status))
    retired = [dict(id=page_id, noonnu_url=f"{NOONNU}/font_page/{page_id}",
                    last_modified=before[page_id], delta="removed", status="review_required")
               for page_id in sorted(before.keys() - observed.keys(), key=int)]
    unmatched = [row for row in rows if row["status"] != "in_production"]
    changes = [row for row in rows if row["delta"] != "unchanged"] + retired
    write_rows(args.output / "noonnu-unmatched.csv", unmatched)
    write_rows(args.output / "noonnu-delta.csv", changes)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"{stamp} sitemap={len(observed)} production={counts['in_production']} "
          f"unmatched={len(unmatched)} changes={len(changes)} staged_pages={counts['in_raw_staging']} "
          f"review_required={counts['review_required']}", flush=True)
    write_atomic(state, json.dumps(observed, sort_keys=True).encode("utf-8"))


if __name__ == "__main__":
    main()
