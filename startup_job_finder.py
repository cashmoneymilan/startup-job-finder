"""
Exa Startup Job Finder — Find hidden internships at interesting startups

Searches for ops/growth/generalist internships at early-stage companies
that don't show up on LinkedIn or Indeed. Targets Notion pages, Lever,
Greenhouse, Ashby, YC, and other startup-native job sources.

Usage:
    export EXA_API_KEY=your_key
    python3 startup_job_finder.py                  # Run all queries
    python3 startup_job_finder.py --test            # Run 5 test queries
    python3 startup_job_finder.py --category growth # Run one category

Cost: ~$0.50-1.00 for a full run (30 queries × 10 results)
"""

import os
import json
import csv
import requests
import time
import sys
from datetime import datetime
from collections import defaultdict

EXA_API_KEY = os.environ.get('EXA_API_KEY', '')
if not EXA_API_KEY:
    print("ERROR: Set EXA_API_KEY environment variable")
    exit(1)

# ============================================================
# Query definitions — organized by what you're looking for
# ============================================================

QUERIES = {
    'ops_generalist': [
        # SF / Bay Area (5)
        'startup in San Francisco hiring an operations or business intern 2025 2026',
        'operations intern at a startup in the Bay Area, early stage company',
        'scrappy intern for operations and growth at a startup in San Francisco or Palo Alto',
        'hiring a business operations intern at a tech startup in Silicon Valley or SF',
        'chief of staff or operations associate intern at a YC startup in San Francisco',
        # NYC (5)
        'hiring operations intern at an early stage startup in New York City 2025 2026',
        'chief of staff intern or operations associate at a startup in NYC or Brooklyn',
        'generalist internship at a seed stage or Series A startup in Manhattan or Brooklyn',
        'startup in New York hiring an operations associate or business operations intern',
        'operations and growth intern at a venture-backed startup in NYC',
        # Remote (2)
        'remote operations internship at a startup, business operations generalist 2025 2026',
        'fully remote intern role at a startup, operations and growth, work from anywhere',
        # LA (1)
        'startup in Los Angeles hiring an operations intern, early stage',
        # Toronto (1)
        'startup in Toronto hiring an operations intern or generalist intern',
        # Austin (1)
        'operations intern at a startup in Austin Texas, early stage company',
    ],
    'growth': [
        # SF (4)
        'startup in San Francisco looking for a growth intern, experiment-driven 2025 2026',
        'growth internship at a YC startup in the Bay Area',
        'hiring growth intern at a seed stage startup in San Francisco, PLG or community-led',
        'growth marketing intern at a tech startup in the Bay Area, data-driven acquisition',
        # NYC (3)
        'growth intern at a startup in New York, help with acquisition and retention',
        'hiring a growth marketing intern at a tech startup in NYC 2025 2026',
        'growth hacker intern at a startup in Manhattan or Brooklyn, user acquisition',
        # Remote (1)
        'remote growth intern at a startup, data-driven marketing and user acquisition',
        # LA (1)
        'growth and marketing internship at a startup in Los Angeles or California',
        # Toronto (1)
        'growth intern at a startup in Toronto, go-to-market strategy',
    ],
    'biz_generalist': [
        # SF (3)
        'business intern at a small startup in San Francisco, operations strategy product',
        'early stage startup in the Bay Area hiring an intern for business development',
        'startup in SF hiring an intern who can do a little bit of everything, generalist',
        # NYC (3)
        'startup in New York City hiring an intern who can do a little bit of everything',
        'generalist intern at a startup in NYC or Brooklyn, wear many hats',
        'early stage company in Manhattan hiring a generalist or business intern, do everything',
        # Remote (1)
        'remote internship at a startup, generalist business role, work on everything',
        # Toronto (1)
        'business intern at a startup in Toronto, operations strategy, wear many hats',
    ],
    'product_strategy': [
        # SF (2)
        'strategy and product internship at a startup in San Francisco or Bay Area 2025 2026',
        'product management intern at a YC startup in San Francisco',
        # NYC (2)
        'product intern at an early stage startup in New York 2025 2026',
        'strategy intern at a startup in NYC, work directly with founders on product decisions',
        # Remote (1)
        'remote product or strategy intern at a seed or Series A startup',
        # Toronto (1)
        'startup in Toronto hiring a product or strategy intern',
    ],
    'interesting_companies': [
        # SF (4)
        'hiring intern at a defense tech startup in San Francisco or Bay Area 2025 2026',
        'YC company in San Francisco hiring an intern for business operations or growth',
        'robotics or hardtech startup in the Bay Area hiring a business intern',
        'AI infrastructure or developer tools startup in SF hiring an intern',
        # NYC (3)
        'AI startup in New York City hiring an operations or growth intern 2025 2026',
        'fintech startup in NYC or Manhattan looking for an intern in operations or growth',
        'defense tech or national security startup in New York hiring an intern',
        # Remote (1)
        'remote internship at a climate tech or deep tech startup in the US',
        # LA (1)
        'AI or hardtech startup in Los Angeles hiring a business or operations intern',
        # Austin (1)
        'defense tech or aerospace startup in Austin hiring an intern',
    ],
    'unconventional': [
        # SF (3)
        'looking for a hustler intern at a startup in San Francisco, no experience required',
        'tiny startup in SF hiring someone hungry, intern who wants to build something real',
        'startup in the Bay Area hiring their first intern, learn by doing, figure it out',
        # NYC (3)
        'we are hiring our first intern at a startup in New York City, learn by doing',
        'small startup in Brooklyn hiring an intern, no experience needed, just be sharp',
        'scrappy startup in Manhattan hiring an intern, unconventional role, smart people',
        # Remote (1)
        'remote internship at a startup you have never heard of, interesting problems',
        # Toronto (1)
        'startup in Toronto hiring an intern, scrappy, learn by doing, interesting work',
    ],
    'venture_capital': [
        # NYC (4)
        'venture capital intern or analyst at a VC firm in New York City 2025 2026',
        'VC fund in NYC hiring an intern for deal flow and due diligence',
        'angel fund or venture studio in New York hiring an intern',
        'early stage VC in Manhattan hiring an analyst intern, startup sourcing',
        # SF (3)
        'internship at a venture capital firm in San Francisco, early stage investing',
        'hiring an analyst intern at a seed stage venture fund in the Bay Area',
        'VC firm in San Francisco or Palo Alto hiring intern for portfolio support and research',
        # Remote (1)
        'remote VC internship, venture capital analyst, deal sourcing, portfolio support',
        # LA / Miami (1)
        'venture capital intern at a VC firm in Los Angeles or Miami, deal sourcing',
        # Toronto (1)
        'internship at a venture capital firm in Toronto, deal flow and portfolio support',
    ],
    'creative_ai_consumer': [
        # SF / LA (5)
        'hiring intern at an AI-native consumer startup in San Francisco, detail-oriented 2025 2026',
        'consumer social or creative AI startup in SF hiring intern, design taste culture',
        'early stage AI startup in the Bay Area hiring intern for user research, QA testing, community',
        'startup in San Francisco combining AI and consumer products, hiring creative intern',
        'startup in Los Angeles at the intersection of AI and culture, design, fashion, hiring intern',
        # NYC / Brooklyn (5)
        'AI startup in NYC or Brooklyn hiring intern, consumer product, design-driven, small team',
        'startup in New York combining AI and fashion or culture or creativity, hiring intern',
        'small team in Brooklyn hiring an intern, AI product, consumer app, taste-driven',
        'intern at a consumer AI company in Manhattan or Brooklyn, chronically online, creative',
        'hiring intern at a startup in NYC making AI products for consumers, user research QA community',
        # Remote (2)
        'remote internship at an AI startup building a consumer product, user research, community',
        'startup backed by top investors hiring generalist intern remotely, product and community',
        # Toronto (1)
        'AI consumer startup in Toronto hiring intern, product support, user interviews, QA',
    ],
    'founder_track': [
        # SF (3)
        'startup in San Francisco hiring an intern who wants to be a founder someday',
        'YC startup in the Bay Area hiring a high-agency intern, real ownership, not busywork',
        'internship at a startup in SF for future founders, work directly with CEO',
        # NYC (3)
        'internship for aspiring founders at a startup in New York City',
        'startup in NYC hiring an intern who thinks like a founder, own projects end-to-end',
        'early stage startup in Brooklyn hiring a high-agency intern, real work not busywork',
        # Remote (1)
        'remote intern at a startup where you will do real work not busy work',
        # Toronto (1)
        'early stage startup intern in Toronto, high agency, scrappy, figure things out',
    ],
}

# Domains to INCLUDE — direct startup ATS pages and curated boards only
# This is the key filter. These are where startups actually post.
INCLUDE_DOMAINS = [
    # ATS platforms (direct company job pages)
    'jobs.ashbyhq.com',
    'boards.greenhouse.io',
    'jobs.lever.co',
    'apply.workable.com',
    'rippling-ats.com',
    'dover.com',
    # Startup-native job boards
    'wellfound.com',
    'workatastartup.com',
    'generalist.world',
    'climatebase.org',
    'underdog.io',
    'pallet.com',
    'contra.com',
    'otta.com',
    'hireclub.com',
    'techjobsforgood.com',
    # Company pages (Notion-based job pages)
    'notion.so',
    'notion.site',
    # YC
    'ycombinator.com',
]

# Domains to EXCLUDE — aggregators, international boards, oversaturated
EXCLUDE_DOMAINS = [
    'linkedin.com',
    'indeed.com',
    'ziprecruiter.com',
    'monster.com',
    'careerbuilder.com',
    'dice.com',
    'simplyhired.com',
    # International aggregators that polluted the first run
    'internsg.com',
    'join.com',
    'shine.com',
    'ledigajobb.se',
    'euremotejobs.com',
    'talantix.io',
    'jobberman.com',
    'berlinstartupjobs.com',
    'internexxus.com',
    'flexionis.wuaze.com',
    # University career pages (too generic)
    'careerservices.fas.harvard.edu',
    'careerservices.upenn.edu',
    'career.grinnell.edu',
    'capd.mit.edu',
    'career.calvin.edu',
]


def search_exa(query, num_results=10):
    """Run a single Exa search with summary mode + 30-day recency filter."""
    from datetime import timedelta
    thirty_days_ago = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%dT00:00:00.000Z')

    headers = {
        'x-api-key': EXA_API_KEY,
        'Content-Type': 'application/json',
    }
    payload = {
        'query': query,
        'num_results': num_results,
        'type': 'neural',
        'use_autoprompt': True,
        'include_domains': INCLUDE_DOMAINS,
        'exclude_domains': EXCLUDE_DOMAINS,
        'startPublishedDate': thirty_days_ago,
        'contents': {
            'summary': {
                'query': "What company is hiring, what is the role title, what is the salary or compensation, is it remote/hybrid/in-person and what city, do they sponsor visas, when was it posted, what stage is the company (seed/Series A/etc), and how do you apply?"
            },
        },
    }

    try:
        resp = requests.post('https://api.exa.ai/search', headers=headers, json=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        return data.get('results', [])
    except Exception as e:
        print(f"  ERROR: {e}")
        return []


def deduplicate(results):
    """Deduplicate by URL."""
    seen = set()
    unique = []
    for r in results:
        url = r.get('url', '').lower().rstrip('/')
        if url not in seen:
            seen.add(url)
            unique.append(r)
    return unique


def main():
    test_mode = '--test' in sys.argv
    category_filter = None
    for i, arg in enumerate(sys.argv):
        if arg == '--category' and i + 1 < len(sys.argv):
            category_filter = sys.argv[i + 1]

    # Select queries
    if test_mode:
        queries_to_run = [
            ('test', 'hiring operations intern at an early stage startup 2025 2026'),
            ('test', 'growth intern at a startup, help us figure out acquisition and retention'),
            ('test', 'startup hiring an intern who can do a little bit of everything'),
            ('test', 'hiring intern at a defense tech startup or national security startup'),
            ('test', 'YC company hiring an intern for business operations or growth'),
        ]
    elif category_filter:
        if category_filter not in QUERIES:
            print(f"Unknown category: {category_filter}")
            print(f"Available: {', '.join(QUERIES.keys())}")
            exit(1)
        queries_to_run = [(category_filter, q) for q in QUERIES[category_filter]]
    else:
        queries_to_run = []
        for cat, qs in QUERIES.items():
            for q in qs:
                queries_to_run.append((cat, q))

    print(f"Running {len(queries_to_run)} queries...")
    print(f"Estimated cost: ~${len(queries_to_run) * 0.017:.2f}")
    print()

    all_results = []

    for i, (cat, query) in enumerate(queries_to_run):
        print(f"[{i+1}/{len(queries_to_run)}] ({cat}) {query[:70]}...")
        results = search_exa(query, num_results=10)
        print(f"  -> {len(results)} results")

        for r in results:
            r['_category'] = cat
            r['_query'] = query
        all_results.extend(results)
        time.sleep(1)

    # Deduplicate
    unique = deduplicate(all_results)
    print(f"\nTotal results: {len(all_results)}, Unique: {len(unique)}")

    # Group by source domain
    by_domain = defaultdict(int)
    for r in unique:
        url = r.get('url', '')
        try:
            domain = url.split('/')[2]
        except IndexError:
            domain = 'unknown'
        by_domain[domain] += 1

    print(f"\nResults by source:")
    for domain, count in sorted(by_domain.items(), key=lambda x: -x[1])[:20]:
        print(f"  {domain:<40} {count}")

    # Display results
    print(f"\n{'='*80}")
    print(f"JOBS FOUND ({len(unique)})")
    print(f"{'='*80}")

    for i, r in enumerate(unique):
        title = r.get('title', 'No title')[:70]
        url = r.get('url', '')
        summary = r.get('summary', '')
        score = r.get('score', 0)
        cat = r.get('_category', '')

        print(f"\n--- [{i+1}] [{cat}] ---")
        print(f"  {title}")
        print(f"  {url}")
        if summary:
            summary_clean = summary.strip()[:300]
            print(f"  Summary: {summary_clean}")
        print(f"  Relevance: {score:.2f}")

    # Save results
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')

    # CSV
    csv_path = f'startup_jobs_{timestamp}.csv'
    with open(csv_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['Title', 'URL', 'Summary', 'Category', 'Query', 'Relevance Score', 'Source Domain'])
        for r in unique:
            try:
                domain = r.get('url', '').split('/')[2]
            except IndexError:
                domain = ''
            writer.writerow([
                r.get('title', ''),
                r.get('url', ''),
                r.get('summary', ''),
                r.get('_category', ''),
                r.get('_query', ''),
                r.get('score', 0),
                domain,
            ])
    print(f"\nSaved: {csv_path}")

    # JSON (full data)
    json_path = f'startup_jobs_{timestamp}.json'
    with open(json_path, 'w') as f:
        json.dump(unique, f, indent=2, default=str)
    print(f"Saved: {json_path}")

    print(f"\nTotal queries: {len(queries_to_run)}")
    print(f"Unique jobs found: {len(unique)}")
    print(f"Estimated Exa cost: ~${len(queries_to_run) * 0.017:.2f}")


if __name__ == '__main__':
    main()
