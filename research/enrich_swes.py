#!/usr/bin/env python3
"""
Enrich LinkedIn profile URLs with name, role, company, school, and grad year
using Exa, then write the results to an Excel file for review.

Usage:
    export EXA_API_KEY=your_key_here
    python3 enrich_swes.py

Reads:  inputs/linkedin_urls.txt
Writes: outputs/swes_for_marcus.xlsx
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime

import requests
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill


EXA_CONTENTS_URL = "https://api.exa.ai/contents"
DEFAULT_URLS_FILE = "inputs/linkedin_urls.txt"
DEFAULT_OUT_FILE = "outputs/swes_for_marcus.xlsx"
DEFAULT_CACHE_FILE = "caches/swes_for_marcus_enrichment.jsonl"

SUMMARY_QUERY = (
    "Extract the person's full name, current job title, current company, "
    "university/school attended, and graduation year. "
    "Respond ONLY in this exact format with one field per line:\n"
    "Name: <full name>\n"
    "Role: <current title>\n"
    "Company: <current company>\n"
    "School: <university>\n"
    "GradYear: <graduation year>\n"
    "Use 'N/A' for anything not found."
)

FIELDS = ("Name", "Role", "Company", "School", "GradYear")


def get_exa_api_key() -> str:
    return (os.environ.get("EXA_API_KEY") or "").strip().replace("\\n", "")


def parse_summary(text: str) -> dict:
    """Pull fields out of Exa's summary text."""
    fields = {field: "" for field in FIELDS}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        if key in fields:
            fields[key] = value.strip()
    return fields


def read_urls(path: str, limit: int | None = None) -> list[str]:
    with open(path, encoding="utf-8") as input_file:
        urls = []
        seen = set()
        for line in input_file:
            url = line.strip()
            if not url or url.startswith("#") or url in seen:
                continue
            seen.add(url)
            urls.append(url)
            if limit and len(urls) >= limit:
                break
    return urls


def load_cache(path: str) -> dict:
    if not os.path.exists(path):
        return {}

    cache = {}
    with open(path, encoding="utf-8") as input_file:
        for line in input_file:
            if not line.strip():
                continue
            row = json.loads(line)
            url = row.get("LinkedIn URL")
            if url:
                cache[url] = row
    return cache


def append_cache(path: str, row: dict) -> None:
    with open(path, "a", encoding="utf-8") as output:
        output.write(json.dumps(row, ensure_ascii=True) + "\n")


def enrich(api_key: str, url: str, timeout: int = 45) -> dict:
    """One Exa call per URL. Returns fields plus status metadata."""
    payload = {
        "urls": [url],
        "summary": {"query": SUMMARY_QUERY},
    }
    headers = {
        "x-api-key": api_key,
        "Content-Type": "application/json",
    }

    try:
        response = requests.post(EXA_CONTENTS_URL, headers=headers, json=payload, timeout=timeout)
        response.raise_for_status()
        results = response.json().get("results") or []
        if not results:
            return empty_row(url, "NO RESULT", "")

        result = results[0]
        fields = parse_summary(result.get("summary") or "")
        fields.update({
            "LinkedIn URL": url,
            "Status": "ok",
            "Error": "",
            "FetchedAt": datetime.now().isoformat(timespec="seconds"),
        })
        return fields
    except Exception as exc:
        return empty_row(url, "error", str(exc))


def empty_row(url: str, status: str, error: str) -> dict:
    row = {field: "" for field in FIELDS}
    row.update({
        "LinkedIn URL": url,
        "Status": status,
        "Error": error,
        "FetchedAt": datetime.now().isoformat(timespec="seconds"),
    })
    if status == "error":
        row["Name"] = "ERROR"
    elif status == "NO RESULT":
        row["Name"] = "NO RESULT"
    return row


def build_workbook(rows: list[dict], out_file: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "SWEs"

    headers = [
        "#",
        "Name",
        "Role",
        "Company",
        "School",
        "Grad Year",
        "LinkedIn URL",
        "Status",
        "Error",
        "Fetched At",
    ]
    ws.append(headers)

    header_fill = PatternFill(fill_type="solid", fgColor="1F4E78")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center")

    for index, row in enumerate(rows, 1):
        ws.append([
            index,
            row.get("Name", ""),
            row.get("Role", ""),
            row.get("Company", ""),
            row.get("School", ""),
            row.get("GradYear", ""),
            row.get("LinkedIn URL", ""),
            row.get("Status", ""),
            row.get("Error", ""),
            row.get("FetchedAt", ""),
        ])

    widths = {
        "A": 6,
        "B": 24,
        "C": 36,
        "D": 28,
        "E": 30,
        "F": 12,
        "G": 48,
        "H": 14,
        "I": 48,
        "J": 20,
    }
    for column, width in widths.items():
        ws.column_dimensions[column].width = width

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
        row[6].hyperlink = row[6].value
        row[6].style = "Hyperlink"

    wb.save(out_file)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Enrich LinkedIn profiles with Exa and write an Excel file.")
    parser.add_argument("--urls-file", default=DEFAULT_URLS_FILE)
    parser.add_argument("--out-file", default=DEFAULT_OUT_FILE)
    parser.add_argument("--cache-file", default=DEFAULT_CACHE_FILE)
    parser.add_argument("--limit", type=int, default=None, help="Only process the first N URLs.")
    parser.add_argument("--delay", type=float, default=0.2, help="Seconds between Exa calls.")
    parser.add_argument("--timeout", type=int, default=45, help="Seconds to wait for each Exa call.")
    parser.add_argument("--refresh", action="store_true", help="Ignore existing cached enrichment rows.")
    return parser


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()
    api_key = get_exa_api_key()

    if not api_key:
        sys.exit("Set EXA_API_KEY env var.")

    urls = read_urls(args.urls_file, limit=args.limit)
    cache = {} if args.refresh else load_cache(args.cache_file)
    rows = []

    print(f"Enriching {len(urls)} profiles...")
    for index, url in enumerate(urls, 1):
        if url in cache:
            row = cache[url]
            print(f"[{index}/{len(urls)}] cached {row.get('Name', '')} - {row.get('Company', '')}")
        else:
            row = enrich(api_key, url, timeout=args.timeout)
            append_cache(args.cache_file, row)
            print(f"[{index}/{len(urls)}] {row.get('Name', '')} - {row.get('Company', '')}")
            time.sleep(args.delay)
        rows.append(row)

    build_workbook(rows, args.out_file)
    print(f"\nDone. Wrote {args.out_file}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
