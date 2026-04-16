"""
Startup Discovery -> Jobs Pipeline

Instead of searching for job postings (which pulls aggregator junk),
this finds interesting COMPANIES first, then checks their careers pages.

Two modes:
  1. discover  — Find startups by sector, funding, location
  2. jobs      — Take discovered companies and find their open roles

Usage:
    export EXA_API_KEY=your_key
    python3 startup_discovery.py --test              # Test 5 queries
    python3 startup_discovery.py discover             # Find companies
    python3 startup_discovery.py jobs --input companies.csv  # Find their jobs
    python3 startup_discovery.py all                  # Both steps

Cost: ~$2-3 for full run (100 company queries + 50 job page lookups)
"""

import os
import json
import csv
import requests
import time
import sys
from datetime import datetime, timedelta
from collections import defaultdict, Counter

EXA_API_KEY = os.environ.get('EXA_API_KEY', '')
if not EXA_API_KEY:
    print("ERROR: Set EXA_API_KEY environment variable")
    exit(1)


# ============================================================
# Step 1: Company Discovery Queries
# ============================================================

# Weighted: SF 33%, NYC 33%, Remote/other 34%
COMPANY_QUERIES = {
    'yc_recent': [
        'Y Combinator W26 batch startups San Francisco',
        'Y Combinator S25 batch startups New York',
        'YC W25 startups launched recently, seed stage',
        'Y Combinator startup batch 2025 2026 launched product',
        'new YC company hiring, just launched, small team',
    ],
    'recently_funded_sf': [
        'startup that just raised a seed round in San Francisco 2025 2026',
        'Series A startup in the Bay Area, founded 2023 2024, AI or tech',
        'pre-seed or seed stage AI startup in San Francisco, just raised funding',
        'new startup in Silicon Valley, recently funded, building something interesting',
        'early stage company in San Francisco that raised money in 2025 or 2026',
        'fast-growing startup in the Bay Area, under 20 employees, raised seed',
        'San Francisco startup seed funding announcement 2025 2026',
        'AI company in SF that just raised a round, small team, interesting product',
    ],
    'recently_funded_nyc': [
        'startup that just raised a seed round in New York City 2025 2026',
        'Series A startup in NYC, founded 2023 2024, tech or fintech',
        'pre-seed or seed stage startup in Brooklyn or Manhattan, just raised funding',
        'new startup in New York, recently funded, building something interesting',
        'early stage company in NYC that raised money in 2025 or 2026',
        'fast-growing startup in New York, under 20 employees, raised seed',
        'fintech or AI startup in NYC seed funding announcement 2025 2026',
        'Brooklyn startup just raised a round, small creative team',
    ],
    'ai_consumer': [
        'AI startup building consumer products, design-driven, small team, San Francisco or NYC',
        'startup combining AI and fashion or culture, recently launched, New York or Brooklyn',
        'consumer AI company, beautiful product, taste-driven, San Francisco',
        'AI startup making products for regular people, not enterprise, NYC or SF',
        'creative AI startup, intersection of technology and culture, recently funded',
        'AI company building for consumers, backed by top investors, small team',
    ],
    'defense_tech': [
        'defense tech startup in San Francisco or Bay Area, recently funded',
        'national security startup, raised funding, New York or DC',
        'defense technology company, seed or Series A, hiring, Bay Area',
        'government tech or defense startup, founded 2023 2024 2025',
    ],
    'fintech': [
        'fintech startup in New York City, recently raised funding 2025 2026',
        'financial technology company seed round NYC, small team',
        'fintech startup in San Francisco, just raised, payments or trading or banking',
        'new fintech company in NYC or SF, early stage, interesting product',
    ],
    'climate_hardtech': [
        'climate tech startup in San Francisco, recently funded 2025 2026',
        'deep tech or hardtech startup in the Bay Area, raised seed or Series A',
        'climate startup in New York, seed funding, interesting technology',
        'hardware or biotech startup in SF or NYC, small team, recently funded',
    ],
    'interesting_remote': [
        'remote-first startup, recently raised seed funding, interesting product 2025 2026',
        'fully remote startup, small team, just launched, hiring',
        'remote company building something weird and interesting, recently funded',
    ],
    'toronto': [
        'startup in Toronto that just raised funding 2025 2026',
        'AI or tech startup in Toronto, seed or Series A, recently funded',
        'Toronto startup, early stage, interesting company, recently launched',
    ],
    'la_austin_miami': [
        'startup in Los Angeles, recently raised seed funding 2025 2026, AI or tech',
        'Austin Texas startup, recently funded, interesting company',
        'Miami startup, seed or Series A, tech or fintech, 2025 2026',
    ],
}


# ============================================================
# Step 2: Job Page Discovery Queries (per company)
# ============================================================

def build_job_queries(company_name, company_domain):
    """Build queries to find a company's careers page and open roles."""
    return [
        f'{company_name} careers page hiring',
        f'{company_name} jobs open positions internship',
        f'site:{company_domain} careers OR jobs OR hiring',
    ]


# ============================================================
# Exa API calls
# ============================================================

def search_companies(query, num_results=10):
    """Search for companies using Exa."""
    thirty_days_ago = (datetime.now() - timedelta(days=60)).strftime('%Y-%m-%dT00:00:00.000Z')

    headers = {
        'x-api-key': EXA_API_KEY,
        'Content-Type': 'application/json',
    }
    payload = {
        'query': query,
        'num_results': num_results,
        'type': 'neural',
        'use_autoprompt': True,
        'startPublishedDate': thirty_days_ago,
        'exclude_domains': [
            # Job aggregators
            'linkedin.com', 'indeed.com', 'glassdoor.com', 'ziprecruiter.com',
            'monster.com', 'careerbuilder.com', 'dice.com', 'simplyhired.com',
            # International aggregators
            'internsg.com', 'join.com', 'shine.com', 'ledigajobb.se',
            'euremotejobs.com', 'talantix.io', 'jobberman.com',
            'berlinstartupjobs.com', 'internexxus.com', 'flexionis.wuaze.com',
            # University career pages
            'careerservices.fas.harvard.edu', 'careerservices.upenn.edu',
            'career.grinnell.edu', 'capd.mit.edu', 'career.calvin.edu',
        ],
        'contents': {
            'summary': {
                'query': "What is this company, what do they build, where are they based, how many employees, what stage (seed/Series A/etc), who are the founders, when were they founded, and have they raised funding recently?"
            },
        },
    }

    try:
        resp = requests.post('https://api.exa.ai/search', headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        return resp.json().get('results', [])
    except Exception as e:
        print(f"  ERROR: {e}")
        return []


def search_jobs_at_company(company_name, num_results=5):
    """Search for job postings at a specific company."""
    headers = {
        'x-api-key': EXA_API_KEY,
        'Content-Type': 'application/json',
    }

    # Only search on ATS platforms and company domains
    payload = {
        'query': f'{company_name} internship or associate or analyst hiring 2025 2026',
        'num_results': num_results,
        'type': 'neural',
        'use_autoprompt': True,
        'include_domains': [
            'jobs.ashbyhq.com',
            'boards.greenhouse.io',
            'jobs.lever.co',
            'apply.workable.com',
            'wellfound.com',
            'workatastartup.com',
        ],
        'contents': {
            'summary': {
                'query': "What is the role title, is it an internship or full-time, what is the salary, is it remote/hybrid/in-person and what city, when was it posted?"
            },
        },
    }

    try:
        resp = requests.post('https://api.exa.ai/search', headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        return resp.json().get('results', [])
    except Exception as e:
        print(f"  ERROR: {e}")
        return []


def find_similar_companies(url, num_results=10):
    """Use Exa's findSimilar to find companies like a given one."""
    headers = {
        'x-api-key': EXA_API_KEY,
        'Content-Type': 'application/json',
    }
    payload = {
        'url': url,
        'num_results': num_results,
        'exclude_domains': [
            'linkedin.com', 'indeed.com', 'glassdoor.com',
            'crunchbase.com', 'pitchbook.com',
        ],
        'contents': {
            'summary': {
                'query': "What is this company, what do they build, where are they based, what stage, and are they hiring?"
            },
        },
    }

    try:
        resp = requests.post('https://api.exa.ai/findSimilar', headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        return resp.json().get('results', [])
    except Exception as e:
        print(f"  ERROR: {e}")
        return []


# ============================================================
# Dedup and filtering
# ============================================================

TARGET_LOCATIONS = [
    'san francisco', 'sf', 'bay area', 'palo alto', 'silicon valley', 'mountain view',
    'menlo park', 'south san francisco', 'redwood city',
    'new york', 'nyc', 'brooklyn', 'manhattan',
    'los angeles', 'la', 'santa monica', 'venice',
    'toronto',
    'austin', 'dallas', 'texas',
    'miami',
    'remote',
]

def is_target_location(text):
    """Check if text mentions a target location."""
    t = text.lower()
    return any(loc in t for loc in TARGET_LOCATIONS)

def deduplicate(results):
    """Deduplicate by URL."""
    seen = set()
    unique = []
    for r in results:
        url = r.get('url', '').lower().rstrip('/')
        # Also dedup by domain (one result per company)
        try:
            domain = url.split('/')[2]
        except:
            domain = url
        if domain not in seen:
            seen.add(domain)
            unique.append(r)
    return unique


# ============================================================
# Main
# ============================================================

def run_discover(test_mode=False):
    """Step 1: Discover companies."""
    if test_mode:
        queries_to_run = [
            ('yc_recent', 'Y Combinator W26 batch startups San Francisco'),
            ('recently_funded_sf', 'startup that just raised a seed round in San Francisco 2025 2026'),
            ('recently_funded_nyc', 'startup that just raised a seed round in New York City 2025 2026'),
            ('ai_consumer', 'AI startup building consumer products, design-driven, small team, San Francisco or NYC'),
            ('defense_tech', 'defense tech startup in San Francisco or Bay Area, recently funded'),
        ]
    else:
        queries_to_run = []
        for cat, qs in COMPANY_QUERIES.items():
            for q in qs:
                queries_to_run.append((cat, q))

    print(f"Discovering companies: {len(queries_to_run)} queries")
    print(f"Estimated cost: ~${len(queries_to_run) * 0.017:.2f}")
    print()

    all_results = []
    for i, (cat, query) in enumerate(queries_to_run):
        print(f"[{i+1}/{len(queries_to_run)}] ({cat}) {query[:65]}...")
        results = search_companies(query, num_results=10)
        print(f"  -> {len(results)} results")
        for r in results:
            r['_category'] = cat
            r['_query'] = query
        all_results.extend(results)
        time.sleep(1)

    unique = deduplicate(all_results)
    print(f"\nTotal: {len(all_results)}, Unique companies: {len(unique)}")

    # Filter to target locations
    in_target = [r for r in unique if is_target_location(r.get('summary', '') + ' ' + r.get('title', ''))]
    not_target = [r for r in unique if not is_target_location(r.get('summary', '') + ' ' + r.get('title', ''))]
    print(f"In target locations: {len(in_target)}")
    print(f"Unknown/other locations: {len(not_target)}")

    # Save
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    csv_path = f'discovered_companies_{timestamp}.csv'
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['Company/Title', 'URL', 'Summary', 'Category', 'In Target Location', 'Source Domain'])
        for r in unique:
            try:
                domain = r.get('url', '').split('/')[2]
            except:
                domain = ''
            in_loc = is_target_location(r.get('summary', '') + ' ' + r.get('title', ''))
            writer.writerow([
                r.get('title', ''),
                r.get('url', ''),
                r.get('summary', ''),
                r.get('_category', ''),
                'Yes' if in_loc else 'No',
                domain,
            ])

    print(f"\nSaved: {csv_path}")
    return unique, csv_path


def run_jobs(companies_csv=None, companies_list=None):
    """Step 2: Find jobs at discovered companies."""
    companies = []
    if companies_csv:
        with open(companies_csv, encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                companies.append(row)
    elif companies_list:
        companies = [{'Company/Title': r.get('title', ''), 'URL': r.get('url', '')} for r in companies_list]

    if not companies:
        print("No companies to search jobs for")
        return

    target_companies = [c for c in companies if c.get('In Target Location', 'Yes') == 'Yes']
    print(f"Searching jobs at {len(target_companies)} companies in target locations...")

    all_jobs = []
    for i, company in enumerate(target_companies[:50]):
        name = company.get('Company/Title', '').split('|')[0].split('-')[0].strip()[:30]
        print(f"[{i+1}/{min(len(target_companies), 50)}] {name}...")
        jobs = search_jobs_at_company(name, num_results=3)
        for j in jobs:
            j['_company'] = name
            j['_company_url'] = company.get('URL', '')
        all_jobs.extend(jobs)
        time.sleep(1)

    print(f"\nTotal job postings found: {len(all_jobs)}")

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    csv_path = f'company_jobs_{timestamp}.csv'
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['Company', 'Company URL', 'Job Title', 'Job URL', 'Summary', 'Source Domain'])
        for j in all_jobs:
            try:
                domain = j.get('url', '').split('/')[2]
            except:
                domain = ''
            writer.writerow([
                j.get('_company', ''),
                j.get('_company_url', ''),
                j.get('title', ''),
                j.get('url', ''),
                j.get('summary', ''),
                domain,
            ])

    print(f"Saved: {csv_path}")
    return all_jobs


def main():
    test_mode = '--test' in sys.argv
    mode = 'all'

    if 'discover' in sys.argv:
        mode = 'discover'
    elif 'jobs' in sys.argv:
        mode = 'jobs'
    elif 'similar' in sys.argv:
        mode = 'similar'

    if mode == 'discover' or mode == 'all':
        companies, csv_path = run_discover(test_mode)

        if mode == 'all' and not test_mode:
            print(f"\n{'='*60}")
            print("Step 2: Finding jobs at discovered companies...")
            print(f"{'='*60}\n")
            run_jobs(companies_list=companies)

    elif mode == 'jobs':
        input_csv = None
        for i, arg in enumerate(sys.argv):
            if arg == '--input' and i + 1 < len(sys.argv):
                input_csv = sys.argv[i + 1]
        if not input_csv:
            print("Usage: python3 startup_discovery.py jobs --input companies.csv")
            exit(1)
        run_jobs(companies_csv=input_csv)

    elif mode == 'similar':
        url = None
        for i, arg in enumerate(sys.argv):
            if arg == '--url' and i + 1 < len(sys.argv):
                url = sys.argv[i + 1]
        if not url:
            print("Usage: python3 startup_discovery.py similar --url https://doji.com")
            exit(1)
        print(f"Finding companies similar to: {url}")
        results = find_similar_companies(url)
        for r in results:
            print(f"\n  {r.get('title', '')[:60]}")
            print(f"  {r.get('url', '')}")
            print(f"  {r.get('summary', '')[:200]}")


if __name__ == '__main__':
    main()
