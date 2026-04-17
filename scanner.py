"""
Portal Scanner — Zero-cost job discovery via ATS APIs

Scans Greenhouse, Ashby, and Lever career pages for open roles.
Applies title filters, deduplicates against existing jobs, and
inserts new listings into the SQLite database.

Usage:
    python scanner.py                          # scan all portals
    python scanner.py --dry-run                # preview without DB writes
    python scanner.py --company Anthropic      # scan single company
    python scanner.py --companies file.csv     # scan from discovery CSV

Ported from santifer/career-ops scan.mjs.
"""

import argparse
import csv
import os
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import requests
import yaml

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PORTALS_PATH = os.path.join(BASE_DIR, "config", "portals.yml")
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "jobs.db")

CONCURRENCY = 10
FETCH_TIMEOUT = 10

BLACKLISTED_DOMAINS = [
    "internsg.com",
]

ALLOWED_LOCATIONS = [
    "united states", "usa", "us", "remote",
    "san francisco", "new york", "nyc", "seattle", "boston", "chicago",
    "austin", "washington", "palo alto", "nashville", "honolulu",
    "sf", "ca", "ny",
    "amer", "namer", "north america",
    "canada", "toronto", "ottawa", "montreal", "ontario", "vancouver",
]


def is_allowed_location(location):
    if not location:
        return True
    loc = location.lower()
    return any(kw in loc for kw in ALLOWED_LOCATIONS)


# ── API detection ────────────────────────────────────────────────────


def detect_api(company):
    api = company.get("api", "")
    if api and "greenhouse" in api:
        return {"type": "greenhouse", "url": api}

    url = company.get("careers_url", "")

    m = re.search(r"jobs\.ashbyhq\.com/([^/?#]+)", url)
    if m:
        return {
            "type": "ashby",
            "url": f"https://api.ashbyhq.com/posting-api/job-board/{m.group(1)}?includeCompensation=true",
        }

    m = re.search(r"jobs\.lever\.co/([^/?#]+)", url)
    if m:
        return {
            "type": "lever",
            "url": f"https://api.lever.co/v0/postings/{m.group(1)}",
        }

    m = re.search(r"job-boards(?:\.eu)?\.greenhouse\.io/([^/?#]+)", url)
    if m and not api:
        return {
            "type": "greenhouse",
            "url": f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs",
        }

    return None


# ── API parsers ──────────────────────────────────────────────────────


def parse_greenhouse(data, company_name):
    jobs = data.get("jobs", [])
    return [
        {
            "title": j.get("title", ""),
            "url": j.get("absolute_url", ""),
            "company": company_name,
            "location": (j.get("location") or {}).get("name", ""),
        }
        for j in jobs
    ]


def parse_ashby(data, company_name):
    jobs = data.get("jobs", [])
    return [
        {
            "title": j.get("title", ""),
            "url": j.get("jobUrl", ""),
            "company": company_name,
            "location": j.get("location", ""),
        }
        for j in jobs
    ]


def parse_lever(data, company_name):
    if not isinstance(data, list):
        return []
    return [
        {
            "title": j.get("text", ""),
            "url": j.get("hostedUrl", ""),
            "company": company_name,
            "location": (j.get("categories") or {}).get("location", ""),
        }
        for j in data
    ]


PARSERS = {
    "greenhouse": parse_greenhouse,
    "ashby": parse_ashby,
    "lever": parse_lever,
}


# ── Title filter ─────────────────────────────────────────────────────


def build_title_filter(title_filter_config):
    positive = [k.lower() for k in (title_filter_config.get("positive") or [])]
    negative = [k.lower() for k in (title_filter_config.get("negative") or [])]

    def matches(title):
        lower = title.lower()
        has_positive = len(positive) == 0 or any(k in lower for k in positive)
        has_negative = any(k in lower for k in negative)
        return has_positive and not has_negative

    return matches


# ── Fetch ────────────────────────────────────────────────────────────


def fetch_json(url):
    resp = requests.get(url, timeout=FETCH_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


# ── Dedup ────────────────────────────────────────────────────────────


def load_seen_urls(db_path):
    seen = set()
    try:
        con = sqlite3.connect(db_path)
        for row in con.execute("SELECT url FROM jobs").fetchall():
            seen.add(row[0])
        for row in con.execute("SELECT url FROM scan_history").fetchall():
            seen.add(row[0])
        con.close()
    except Exception:
        pass
    return seen


def load_seen_company_roles(db_path):
    seen = set()
    try:
        con = sqlite3.connect(db_path)
        for row in con.execute("SELECT company, title FROM jobs WHERE company != ''").fetchall():
            key = f"{(row[0] or '').lower()}::{(row[1] or '').lower()}"
            seen.add(key)
        con.close()
    except Exception:
        pass
    return seen


# ── CSV import helper ────────────────────────────────────────────────


def companies_from_csv(csv_path):
    """Extract companies with detectable ATS careers URLs from a discovery CSV."""
    companies = []
    ats_patterns = [
        r"jobs\.ashbyhq\.com",
        r"jobs\.lever\.co",
        r"job-boards(?:\.eu)?\.greenhouse\.io",
        r"boards\.greenhouse\.io",
    ]
    combined = re.compile("|".join(ats_patterns))

    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            url = row.get("URL", row.get("url", ""))
            name = row.get("Company/Title", row.get("company", row.get("name", "")))
            if url and combined.search(url):
                companies.append({"name": name, "careers_url": url, "enabled": True})
    return companies


# ── Main scanner ─────────────────────────────────────────────────────


def scan_portals(db_path=None, portals_path=None, dry_run=False, filter_company=None, extra_companies=None):
    db_path = db_path or DEFAULT_DB_PATH
    portals_path = portals_path or DEFAULT_PORTALS_PATH

    # Load config
    if os.path.exists(portals_path):
        with open(portals_path, encoding="utf-8") as f:
            config = yaml.safe_load(f)
    else:
        config = {"title_filter": {}, "tracked_companies": []}

    companies = list(config.get("tracked_companies") or [])
    if extra_companies:
        companies.extend(extra_companies)

    title_filter = build_title_filter(config.get("title_filter") or {})

    # Filter to enabled companies with detectable APIs
    targets = []
    for c in companies:
        if c.get("enabled") is False:
            continue
        if filter_company and filter_company.lower() not in c.get("name", "").lower():
            continue
        api = detect_api(c)
        if api:
            targets.append({**c, "_api": api})

    skipped = len([c for c in companies if c.get("enabled") is not False]) - len(targets)
    print(f"Scanning {len(targets)} companies via API ({skipped} skipped — no API detected)")
    if dry_run:
        print("(dry run — no database writes)\n")

    # Load dedup sets
    seen_urls = load_seen_urls(db_path)
    seen_roles = load_seen_company_roles(db_path)

    date = datetime.now().strftime("%Y-%m-%d")
    total_found = 0
    total_filtered = 0
    total_dupes = 0
    new_offers = []
    errors = []

    def scan_company(company):
        nonlocal total_found, total_filtered, total_dupes
        api_info = company["_api"]
        try:
            data = fetch_json(api_info["url"])
            jobs = PARSERS[api_info["type"]](data, company["name"])
            found = len(jobs)
            filtered = 0
            dupes = 0
            offers = []

            for job in jobs:
                if any(d in job["url"] for d in BLACKLISTED_DOMAINS):
                    filtered += 1
                    continue
                if not title_filter(job["title"]):
                    filtered += 1
                    continue
                if not is_allowed_location(job.get("location", "")):
                    filtered += 1
                    continue
                if job["url"] in seen_urls:
                    dupes += 1
                    continue
                key = f"{job['company'].lower()}::{job['title'].lower()}"
                if key in seen_roles:
                    dupes += 1
                    continue
                seen_urls.add(job["url"])
                seen_roles.add(key)
                offers.append({**job, "source": api_info["type"]})

            return {"found": found, "filtered": filtered, "dupes": dupes, "offers": offers, "error": None}
        except Exception as e:
            return {"found": 0, "filtered": 0, "dupes": 0, "offers": [], "error": {"company": company["name"], "message": str(e)}}

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as executor:
        futures = {executor.submit(scan_company, t): t for t in targets}
        for future in as_completed(futures):
            result = future.result()
            total_found += result["found"]
            total_filtered += result["filtered"]
            total_dupes += result["dupes"]
            new_offers.extend(result["offers"])
            if result["error"]:
                errors.append(result["error"])

    # Write to database
    if not dry_run and new_offers:
        con = sqlite3.connect(db_path)
        con.execute("PRAGMA journal_mode=WAL")
        for offer in new_offers:
            try:
                domain = offer["url"].split("/")[2] if "/" in offer["url"] else ""
            except IndexError:
                domain = ""
            try:
                con.execute(
                    """INSERT OR IGNORE INTO jobs
                    (url, title, company, location, source, source_domain, category, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (offer["url"], offer["title"], offer["company"],
                     offer.get("location", ""), offer["source"], domain,
                     "portal-scan", "new"),
                )
            except Exception:
                pass
            try:
                con.execute(
                    "INSERT OR IGNORE INTO scan_history (url, title, company, portal) VALUES (?, ?, ?, ?)",
                    (offer["url"], offer["title"], offer["company"], offer["source"]),
                )
            except Exception:
                pass
        con.commit()
        con.close()

    # Print summary
    print(f"\n{'=' * 45}")
    print(f"Portal Scan — {date}")
    print(f"{'=' * 45}")
    print(f"Companies scanned:     {len(targets)}")
    print(f"Total jobs found:      {total_found}")
    print(f"Filtered by title:     {total_filtered} removed")
    print(f"Duplicates:            {total_dupes} skipped")
    print(f"New offers added:      {len(new_offers)}")

    if errors:
        print(f"\nErrors ({len(errors)}):")
        for e in errors:
            print(f"  x {e['company']}: {e['message']}")

    if new_offers:
        print("\nNew offers:")
        for o in new_offers:
            print(f"  + {o['company']} | {o['title']} | {o.get('location', 'N/A')}")

    return {
        "new_jobs": len(new_offers),
        "total_found": total_found,
        "filtered": total_filtered,
        "duplicates": total_dupes,
        "errors": len(errors),
        "companies_scanned": len(targets),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Portal Scanner")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing to DB")
    parser.add_argument("--company", type=str, help="Scan a single company by name")
    parser.add_argument("--companies", type=str, help="CSV file with companies to scan")
    parser.add_argument("--portals", type=str, default=DEFAULT_PORTALS_PATH, help="Path to portals.yml")
    parser.add_argument("--db", type=str, default=DEFAULT_DB_PATH, help="Path to jobs.db")
    args = parser.parse_args()

    extra = []
    if args.companies:
        extra = companies_from_csv(args.companies)
        print(f"Loaded {len(extra)} companies from {args.companies}")

    result = scan_portals(
        db_path=args.db,
        portals_path=args.portals,
        dry_run=args.dry_run,
        filter_company=args.company,
        extra_companies=extra if extra else None,
    )
    print(f"\nDone. {result['new_jobs']} new jobs added.")
