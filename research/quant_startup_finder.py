#!/usr/bin/env python3
"""
Quant-to-Startup Finder - Find startups that hired from quant shops.

Searches for:
1. Startups founded by ex-quant engineers
2. Startups actively recruiting from trading firms
3. X/Twitter posts about leaving quant for startups
4. Company pages mentioning quant firm alumni on their team

Then compiles a list of companies plus references for outreach research.

Usage:
    export EXA_API_KEY=your_key
    python3 quant_startup_finder.py --test      # 5 test queries
    python3 quant_startup_finder.py --all       # Full run
    python3 quant_startup_finder.py --v2        # Targeted v2 run
    python3 quant_startup_finder.py --twitter   # Twitter/X only

Output: CSV/JSON of companies with founder backgrounds, team pages, and job links.
"""

import argparse
import csv
import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timedelta
from typing import Iterable
from urllib.parse import urlparse, urlunparse

import requests


EXA_BASE = "https://api.exa.ai/search"
DEFAULT_DELAY_SECONDS = 1.5
DEFAULT_DAYS_BACK = 180
DEFAULT_COST_PER_QUERY = 0.017


# ============================================================
# Query Sets
# ============================================================

# Set 1: Ex-quant founders - search for startups built by former quant people.
FOUNDER_QUERIES = [
    # Firm-specific founder searches
    "startup founded by former Citadel engineer",
    "startup founded by ex-Jane Street developer",
    "ex-Two Sigma engineer building a startup",
    "former DE Shaw developer started a company",
    "former HRT engineer founding team startup",
    "ex-Jump Trading founder CEO startup",
    "left Citadel to build a startup",
    "left Jane Street to start a company",
    "former Five Rings developer building a company",
    "ex-DRW engineer started a startup",
    "former Optiver developer founded startup",
    "ex-SIG engineer building startup",
    "left Two Sigma to found a company",
    "former Point72 Cubist engineer startup",
    "ex-IMC Trading developer founded",
    # Generic quant-to-startup searches
    "startup founded by former quantitative developer",
    "ex-quant fund engineer startup founder",
    "startup team formerly at quantitative trading firms",
    "YC startup founded by former quant developer",
    "startup with team from Citadel Two Sigma Jane Street",
    "former quantitative developer now CEO founder",
    "ex-prop trading engineer building a startup",
    "left high frequency trading to start a company",
    "former algorithmic trading developer startup",
    "quant trader turned startup founder",
]

# Set 2: Startups actively hiring from quant.
HIRING_QUERIES = [
    "startup hiring quantitative developers from trading firms",
    "startup looking for ex-quant engineers",
    "we hire from Jane Street Citadel Two Sigma",
    "startup job posting C++ low latency ex-quant",
    "hiring engineers from prop trading firms",
    "startup recruiting from quantitative finance",
    "looking for engineers with trading systems experience startup",
    "hiring C++ developers from hedge funds",
    "startup wants engineers from quant firms low latency",
    "come work at our startup if you're tired of trading",
]

# Set 3: X/Twitter - people talking about leaving quant for startups.
TWITTER_QUERIES = [
    "left Citadel to join a startup",
    "left Jane Street building something new",
    "ex-Two Sigma startup",
    "quit quant trading to start a company",
    "leaving HFT for a startup",
    "former quant developer now building",
    "traded Wall Street for startup life",
    "left trading firm to build",
    "ex-quant engineer now founder",
    "hiring ex-quant engineers at my startup",
]

# Set 4: Blog posts and press about the quant-to-startup pipeline.
PRESS_QUERIES = [
    "startups founded by Wall Street quant engineers 2024 2025",
    "former trading firm engineers startups founded",
    "quant developers leaving for startups trend",
    "best startups founded by ex-quant traders engineers",
    "series A startup team from Citadel Jane Street Two Sigma",
    "startup raised funding team from quantitative trading",
    "ex-quant engineer startup raised seed Series A",
    "YC demo day former quant developer",
    "startup accelerator company founded by trading firm alumni",
    "quantitative finance to tech startup pipeline",
]

EXCLUDE_DOMAINS = [
    # Career advice / interview prep
    "efinancialcareers.com",
    "efinancialcareers.co.uk",
    "efinancialcareers.sg",
    "efinancialcareers.de",
    "efinancialcareers.it",
    "efinancialcareers.my",
    "efinancialcareers-gulf.com",
    "efinancialcareers.co.za",
    "efinancialcareers.ch",
    "efinancialcareers-canada.com",
    "efinancialcareers.be",
    "efinancialcareers.hk",
    "efinancialcareers.dk",
    "efinancialcareers.ie",
    "quantbrainteasers.com",
    "quantblueprint.com",
    "quantt.co.uk",
    "techinterview.org",
    "myntbit.com",
    "metaintro.com",
    # Quant firm pages themselves
    "twosigma.com",
    "point72.com",
    "tower-research.com",
    "janestreet.com",
    "citadel.com",
    "jumptrading.com",
    # Job boards
    "linkedin.com",
    "indeed.com",
    "glassdoor.com",
    "simplify.jobs",
    "oxfordknight.co.uk",
    "adaptalent.com",
    "elityglobal.com",
    "canarywharfian.co.uk",
    "sailonchain.com",
    "hireza.wuaze.com",
    "comparably.com",
    "bitscale.ai",
    # Generic news / user-generated pages
    "wikipedia.org",
    "substack.com",
    "medium.com",
    # Harvard career services
    "careerservices.fas.harvard.edu",
    "careerservices.upenn.edu",
    "career.grinnell.edu",
    "capd.mit.edu",
    "career.calvin.edu",
    # V2 startup sourcing noise domains
    "ziprecruiter.com",
    "monster.com",
    "careerbuilder.com",
    "dice.com",
    "simplyhired.com",
    "internsg.com",
    "join.com",
    "shine.com",
    "ledigajobb.se",
    "euremotejobs.com",
    "talantix.io",
    "jobberman.com",
    "berlinstartupjobs.com",
    "internexxus.com",
    "flexionis.wuaze.com",
]

EXCLUDE_DOMAIN_SUBSTRINGS = [
    "efinancialcareers",
]

V2_QUERIES = [
    # AngelList / Crunchbase-style profiles of ex-quant founders
    "site:wellfound.com founder previously at Citadel",
    "site:wellfound.com founder previously at Jane Street",
    "site:wellfound.com founder previously at Two Sigma",
    "site:wellfound.com founder ex-quant trading firm",
    # YC companies with quant alumni
    "site:ycombinator.com/companies founded by former quant developer",
    "site:workatastartup.com team from trading firm",
    # Company about/team pages mentioning quant backgrounds
    "about us team previously at Citadel startup",
    "our team formerly at Jane Street startup",
    "founding team ex-Two Sigma building",
    "founding team previously at Hudson River Trading",
    "about us team from Jump Trading startup",
    "team page ex-DE Shaw startup",
    "our team from Five Rings Capital",
    "founding team formerly at IMC Trading",
    "founding team ex-DRW startup",
    "founding team ex-Optiver startup",
    "founding team ex-Point72 startup",
    # Specific fundraising announcements
    "seed round raised by former quant developer 2024 2025",
    "Series A startup founded by ex-trading firm engineer 2024 2025",
    "YC batch company founder ex-quantitative trading",
    "a16z backed startup founded by former quant",
    "Sequoia backed startup former trading firm engineer",
    # Twitter/X - founders talking about leaving quant
    "site:x.com I left Citadel to build",
    "site:x.com quit Jane Street starting a company",
    "site:x.com ex-Two Sigma founder building",
    "site:x.com hiring engineers from quant firms",
    "site:x.com ex-Hudson River Trading building",
    "site:x.com former jump trading startup",
    # Specific patterns - about page language
    "our engineers come from firms like Citadel Two Sigma Jane Street",
    "team includes alumni from quantitative trading firms",
    "engineering team from top prop trading firms",
    "built by engineers from Wall Street's top quant firms",
    # Crypto/DeFi - common ex-quant destination
    "crypto startup founded by former prop trader engineer",
    "DeFi protocol built by ex-quant trading firm developers",
    "crypto market maker founded by former Citadel Hudson River Trading Jump engineer",
    # The "just left" signal - recent departures
    "recently left Citadel to join startup 2025 2026",
    "recently left Jane Street building 2025 2026",
    "left Two Sigma for startup 2025 2026",
    "departed Jump Trading startup 2025",
    "quit Hudson River Trading to start 2025 2026",
]

# Known quant firms for matching.
QUANT_FIRMS = [
    "citadel",
    "jane street",
    "two sigma",
    "d.e. shaw",
    "flow traders",
    "jump trading",
    "hrt",
    "hudson river",
    "five rings",
    "imc",
    "drw",
    "sig",
    "susquehanna",
    "optiver",
    "point72",
    "cubist",
    "tower research",
    "old mission",
    "arrowstreet",
    "aqr",
    "millennium",
    "renaissance",
    "schonfeld",
    "squarepoint",
    "balyasny",
    "pdt partners",
    "worldquant",
    "virtu",
    "akuna",
    "belvedere",
    "wolverine",
    "chicago trading",
    "peak6",
    "headlands",
    "radix",
    "voleon",
    "quantlab",
]

QUANT_FIRM_ALIASES = {
    "d.e. shaw": ["d.e. shaw", "d. e. shaw", "de shaw"],
}

REFERENCE_DOMAINS = {
    "linkedin.com",
    "twitter.com",
    "x.com",
    "facebook.com",
    "reddit.com",
    "medium.com",
    "substack.com",
    "github.com",
    "youtube.com",
    "crunchbase.com",
    "pitchbook.com",
    "techcrunch.com",
    "bloomberg.com",
    "wsj.com",
    "news.ycombinator.com",
}


# ============================================================
# Exa API
# ============================================================

def get_exa_api_key() -> str:
    """Return a normalized Exa API key, or an empty string if unset."""
    return (os.environ.get("EXA_API_KEY") or "").strip().replace("\\n", "")


def search_exa(
    api_key: str,
    query: str,
    num_results: int = 10,
    include_domains: list[str] | None = None,
    exclude_domains: list[str] | None = None,
    days_back: int = DEFAULT_DAYS_BACK,
    timeout: int = 15,
) -> list[dict]:
    """Run a single Exa search."""
    headers = {
        "x-api-key": api_key,
        "Content-Type": "application/json",
    }

    since = (datetime.now() - timedelta(days=days_back)).strftime("%Y-%m-%dT00:00:00.000Z")
    payload = {
        "query": query,
        "num_results": num_results,
        "type": "neural",
        "use_autoprompt": True,
        "startPublishedDate": since,
        "contents": {
            "summary": {
                "query": (
                    "What company or startup is mentioned, who founded it, "
                    "what quant firm or trading firm did they come from, "
                    "what does the company do, and are they hiring?"
                )
            },
        },
    }

    if include_domains:
        payload["include_domains"] = include_domains
    if exclude_domains:
        payload["exclude_domains"] = exclude_domains

    try:
        resp = requests.post(EXA_BASE, headers=headers, json=payload, timeout=timeout)
        resp.raise_for_status()
        return resp.json().get("results", [])
    except Exception as exc:
        print(f"  ERROR: {exc}")
        return []


# ============================================================
# Result Processing
# ============================================================

def extract_quant_firms_mentioned(text: str) -> list[str]:
    """Find which quant firms are mentioned in text."""
    text_lower = text.lower()
    found = []
    seen = set()

    for firm in QUANT_FIRMS:
        aliases = QUANT_FIRM_ALIASES.get(firm, [firm])
        for alias in aliases:
            if has_whole_word_firm_match(text_lower, alias):
                if firm == "hrt" and not is_hrt_trading_context(text_lower):
                    continue
                if firm not in seen:
                    found.append(firm)
                    seen.add(firm)
                break

    return found


def has_whole_word_firm_match(text_lower: str, alias: str) -> bool:
    """Match firm aliases as standalone words or phrases, not substrings."""
    escaped = re.escape(alias.lower()).replace(r"\ ", r"\s+")
    pattern = rf"(?<![a-z0-9]){escaped}(?![a-z0-9])"
    return bool(re.search(pattern, text_lower))


def is_hrt_trading_context(text_lower: str) -> bool:
    """Disambiguate HRT from hormone-replacement therapy."""
    if "hudson river" in text_lower:
        return True
    if "hormone" in text_lower:
        return False
    return any(
        term in text_lower
        for term in ("trading", "quant", "prop", "market maker", "high-frequency", "hft")
    )


def normalize_domain(url: str) -> str:
    """Extract a hostname without a leading www."""
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def normalize_url_for_dedupe(url: str) -> str:
    """Normalize a URL enough to dedupe references without collapsing domains."""
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/")
    return urlunparse((parsed.scheme.lower(), host, path, "", "", ""))


def is_reference_domain(domain: str) -> bool:
    """Return true for social, press, and generic domains."""
    return any(domain == item or domain.endswith(f".{item}") for item in REFERENCE_DOMAINS)


def is_excluded_domain(domain: str) -> bool:
    """Return true for domains that should not appear in saved results."""
    return (
        any(domain == item or domain.endswith(f".{item}") for item in EXCLUDE_DOMAINS)
        or any(fragment in domain for fragment in EXCLUDE_DOMAIN_SUBSTRINGS)
    )


def extract_company_info(result: dict) -> dict:
    """Extract startup company info from an Exa result."""
    title = result.get("title", "") or ""
    url = result.get("url", "") or ""
    summary = result.get("summary", "") or ""
    domain = normalize_domain(url)

    combined_text = f"{title} {summary}"
    quant_firms = extract_quant_firms_mentioned(combined_text)

    return {
        "title": title[:100],
        "url": url,
        "domain": domain,
        "summary": summary[:500],
        "quant_firms_mentioned": quant_firms,
        "has_quant_connection": bool(quant_firms),
        "is_reference": is_reference_domain(domain),
    }


def deduplicate_results(results: Iterable[dict]) -> list[dict]:
    """Dedup company pages by domain and reference pages by URL."""
    seen = set()
    unique = []

    for result in results:
        domain = (result.get("domain") or "").lower()
        url = result.get("url") or ""
        if not domain:
            continue
        if is_excluded_domain(domain):
            continue

        if result.get("is_reference"):
            key = ("reference", normalize_url_for_dedupe(url))
        else:
            key = ("company", domain)

        if key in seen:
            continue

        seen.add(key)
        unique.append(result)

    return unique


# ============================================================
# Main
# ============================================================

def run_queries(
    api_key: str,
    queries: list[str],
    label: str,
    num_results: int = 10,
    delay: float = DEFAULT_DELAY_SECONDS,
    days_back: int = DEFAULT_DAYS_BACK,
    timeout: int = 15,
    **kwargs,
) -> list[dict]:
    """Run a set of queries and collect results."""
    all_results = []
    for index, query in enumerate(queries):
        print(f"  [{index + 1}/{len(queries)}] {query[:65]}...")
        results = search_exa(
            api_key,
            query,
            num_results=num_results,
            days_back=days_back,
            timeout=timeout,
            **kwargs,
        )
        for result in results:
            info = extract_company_info(result)
            info["source_query"] = query
            info["source_category"] = label
            all_results.append(info)
        time.sleep(delay)
    return all_results


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Find startups founded by or hiring from quant shops using Exa."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--test", action="store_true", help="Run five low-cost test queries.")
    mode.add_argument("--twitter", action="store_true", help="Search only X/Twitter.")
    mode.add_argument("--v2", action="store_true", help="Run targeted v2 startup/team-page queries.")
    mode.add_argument("--all", action="store_true", help="Run all query sets. This is the default.")
    parser.add_argument("--num-results", type=int, default=10, help="Exa results per query.")
    parser.add_argument("--days-back", type=int, default=DEFAULT_DAYS_BACK, help="Published date window.")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS, help="Seconds between queries.")
    parser.add_argument("--timeout", type=int, default=15, help="Seconds to wait for each Exa request.")
    parser.add_argument("--output-dir", default="outputs", help="Directory for CSV/JSON output.")
    return parser


def collect_results(args: argparse.Namespace, api_key: str) -> tuple[list[dict], int]:
    all_results = []

    if args.test:
        print("=== TEST MODE: 5 queries ===\n")
        test_queries = [
            "startup founded by former Citadel engineer",
            "ex-Jane Street developer building a startup",
            "startup hiring from quant trading firms",
            "left Two Sigma to start a company",
            "YC startup founded by former quant developer",
        ]
        results = run_queries(
            api_key,
            test_queries,
            "test",
            num_results=5,
            delay=args.delay,
            days_back=args.days_back,
            timeout=args.timeout,
        )
        all_results.extend(results)
        return all_results, len(test_queries)

    if args.twitter:
        print("=== TWITTER/X SEARCH ===\n")
        results = run_queries(
            api_key,
            TWITTER_QUERIES,
            "twitter",
            num_results=args.num_results,
            delay=args.delay,
            days_back=args.days_back,
            timeout=args.timeout,
            include_domains=["x.com", "twitter.com"],
        )
        all_results.extend(results)
        return all_results, len(TWITTER_QUERIES)

    if args.v2:
        print("=== V2 TARGETED STARTUP SEARCH ===\n")
        results = run_queries(
            api_key,
            V2_QUERIES,
            "v2",
            num_results=args.num_results,
            delay=args.delay,
            days_back=args.days_back,
            timeout=args.timeout,
            exclude_domains=EXCLUDE_DOMAINS,
        )
        all_results.extend(results)
        return all_results, len(V2_QUERIES)

    print("=== SET 1: Ex-Quant Founders ===\n")
    results = run_queries(
        api_key,
        FOUNDER_QUERIES,
        "founder",
        num_results=args.num_results,
        delay=args.delay,
        days_back=args.days_back,
        timeout=args.timeout,
        exclude_domains=EXCLUDE_DOMAINS,
    )
    all_results.extend(results)

    print("\n=== SET 2: Startups Hiring from Quant ===\n")
    results = run_queries(
        api_key,
        HIRING_QUERIES,
        "hiring",
        num_results=args.num_results,
        delay=args.delay,
        days_back=args.days_back,
        timeout=args.timeout,
        exclude_domains=EXCLUDE_DOMAINS,
    )
    all_results.extend(results)

    print("\n=== SET 3: Twitter/X Signals ===\n")
    results = run_queries(
        api_key,
        TWITTER_QUERIES,
        "twitter",
        num_results=args.num_results,
        delay=args.delay,
        days_back=args.days_back,
        timeout=args.timeout,
        include_domains=["x.com", "twitter.com"],
    )
    all_results.extend(results)

    print("\n=== SET 4: Press & Blog Posts ===\n")
    results = run_queries(
        api_key,
        PRESS_QUERIES,
        "press",
        num_results=args.num_results,
        delay=args.delay,
        days_back=args.days_back,
        timeout=args.timeout,
        exclude_domains=EXCLUDE_DOMAINS,
    )
    all_results.extend(results)

    total_queries = (
        len(FOUNDER_QUERIES)
        + len(HIRING_QUERIES)
        + len(TWITTER_QUERIES)
        + len(PRESS_QUERIES)
    )
    return all_results, total_queries


def print_report(unique: list[dict], total_raw: int) -> list[dict]:
    print(f"\n{'=' * 60}")
    print(f"RAW RESULTS: {total_raw}")
    print(f"{'=' * 60}")

    company_pages = [result for result in unique if not result.get("is_reference")]
    reference_pages = [result for result in unique if result.get("is_reference")]
    with_quant = [result for result in unique if result.get("has_quant_connection")]

    print(f"Unique entries: {len(unique)}")
    print(f"Company pages: {len(company_pages)}")
    print(f"Reference articles/posts: {len(reference_pages)}")
    print(f"With quant firm connection: {len(with_quant)}")

    by_source = Counter(result["source_category"] for result in unique)
    print("\nBy source:")
    for source, count in by_source.most_common():
        print(f"  {source:<15} {count}")

    all_firms_mentioned = Counter()
    for result in unique:
        for firm in result.get("quant_firms_mentioned", []):
            all_firms_mentioned[firm] += 1

    print("\nQuant firms mentioned:")
    for firm, count in all_firms_mentioned.most_common(15):
        print(f"  {firm:<20} {count}")

    print(f"\n{'=' * 60}")
    print(f"TOP RESULTS - Startups with Quant Connections ({len(with_quant)})")
    print(f"{'=' * 60}")

    for result in sorted(with_quant, key=lambda item: -len(item.get("quant_firms_mentioned", []))):
        firms = ", ".join(result.get("quant_firms_mentioned", []))
        print(f"\n  {result['title'][:70]}")
        print(f"  {result['url'][:80]}")
        print(f"  Quant firms: {firms}")
        print(f"  Summary: {result['summary'][:200]}")

    return with_quant


def write_outputs(unique: list[dict], with_quant: list[dict], output_dir: str) -> tuple[str, str, str]:
    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    csv_path = os.path.join(output_dir, f"quant_startups_{timestamp}.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow([
            "Company/Title",
            "URL",
            "Domain",
            "Quant Firms Mentioned",
            "Has Quant Connection",
            "Is Company Page",
            "Source Category",
            "Summary",
        ])
        for result in unique:
            writer.writerow([
                result["title"],
                result["url"],
                result["domain"],
                "; ".join(result.get("quant_firms_mentioned", [])),
                result.get("has_quant_connection", False),
                not result.get("is_reference", False),
                result.get("source_category", ""),
                result["summary"][:300],
            ])

    json_path = os.path.join(output_dir, f"quant_startups_{timestamp}.json")
    with open(json_path, "w", encoding="utf-8") as output:
        json.dump(unique, output, indent=2, default=str)

    summary_path = os.path.join(output_dir, f"quant_startups_summary_{timestamp}.csv")
    with open(summary_path, "w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow(["Company/Title", "Domain", "Ex-Quant Firms", "Summary"])
        for result in sorted(with_quant, key=lambda item: -len(item.get("quant_firms_mentioned", []))):
            writer.writerow([
                result["title"][:60],
                result["domain"],
                "; ".join(result.get("quant_firms_mentioned", [])),
                result["summary"][:200],
            ])

    return csv_path, json_path, summary_path


def main() -> int:
    parser = build_arg_parser()
    args = parser.parse_args()
    api_key = get_exa_api_key()

    if not api_key:
        print("ERROR: Set EXA_API_KEY environment variable")
        return 1

    all_results, total_queries = collect_results(args, api_key)
    unique = deduplicate_results(all_results)
    with_quant = print_report(unique, len(all_results))

    csv_path, json_path, summary_path = write_outputs(unique, with_quant, args.output_dir)
    print(f"\nSaved: {csv_path}")
    print(f"Saved: {json_path}")
    print(f"Saved: {summary_path}")

    print(f"\nTotal queries: {total_queries}")
    print(f"Estimated cost using ${DEFAULT_COST_PER_QUERY:.3f}/query: ~${total_queries * DEFAULT_COST_PER_QUERY:.2f}")
    print("\nNext step: take the top companies from this list and search LinkedIn")
    print("for their current engineers - these are ex-quant people who already")
    print("made the jump once and are most likely to jump again.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
