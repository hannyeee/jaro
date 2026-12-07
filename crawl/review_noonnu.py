"""Collect source leads for every pending Noonnu page with a resumable report."""

import argparse
import csv
import json
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from collect import Web, write_atomic
from noonnu_inventory import FONT_PAGE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    results = json.loads(args.report.read_text(encoding="utf-8")) if args.report.exists() else {}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.inventory.open(encoding="utf-8-sig", newline="") as source:
        pending = [
            row for row in csv.DictReader(source)
            if row["status"] == "review_required" and FONT_PAGE.fullmatch(row["noonnu_url"])
        ]
    with requests.Session() as session:
        web = Web(session)
        for row in pending:
            url = row["noonnu_url"]
            prior = results.get(url, {})
            if prior.get("last_modified") == row["last_modified"] and "error" not in prior:
                continue
            result = {"last_modified": row["last_modified"]}
            try:
                page = web.noonnu(url)
                title = page.find("h1")
                maker = page.find(string=lambda value: value and value.strip() == "제작")
                result["name"] = title.get_text(" ", strip=True) if title else ""
                result["manufacturer"] = maker.parent.parent.get_text(" ", strip=True) if maker else ""
                result["publisher_leads"] = sorted({
                    target
                    for link in page.select("a[href]")
                    if "다운로드 페이지로 이동" in link.get_text(" ", strip=True)
                    if (target := urljoin(url, link["href"]))
                    if urlsplit(target).scheme == "https"
                })
            except (requests.RequestException, ValueError) as error:
                result["error"] = str(error)
            results[url] = result
            write_atomic(args.report, json.dumps(results, ensure_ascii=False, indent=2).encode("utf-8"))
            if "429 Client Error" in result.get("error", ""):
                raise SystemExit("Noonnu rate limit reached. Resume with the same report later.")
    covered = [results[row["noonnu_url"]] for row in pending]
    print(f"Pending pages: {len(pending)}, fetched: {sum('error' not in row for row in covered)}")


if __name__ == "__main__":
    main()
