# Startup Job Finder

An Exa-powered job discovery tool that surfaces hidden internship and early-career roles at interesting startups — the ones that don't show up on LinkedIn or Indeed.

## What This Is

Most startup job listings live on Notion pages, Lever, Greenhouse, Ashby, YC job boards, and founders' personal sites. Standard job boards miss them. This tool uses the [Exa](https://exa.ai) semantic search API to hunt them down across 30+ targeted queries, deduplicate results, auto-reject stale listings, and present everything in a clean web dashboard.

## Features

- 30+ search queries across ops, growth, quant, engineering, design, and generalist categories
- Covers SF/Bay Area, NYC, Remote, LA, Toronto, Austin
- Filters out stale listings (closed, filled, expired language)
- Blacklist system for low-quality job portals
- US + Canada only filtering
- Auto-run mode for scheduled discovery
- Web dashboard with job cards, filters, and search

## Getting Started

Requires Python 3.10+ and an [Exa API key](https://exa.ai).

```bash
pip install -r requirements.txt
export EXA_API_KEY=your_key

# Run all queries (~$0.50-1.00 per run)
python startup_job_finder.py

# Test with 5 queries
python startup_job_finder.py --test

# Run a single category
python startup_job_finder.py --category growth

# Start the dashboard
python app.py
```

## Research Scripts

The `research/` folder contains additional one-off scripts:

- `quant_startup_finder.py` — find quant-to-startup transition companies
- `yc_company_researcher.py` — research YC companies and founders
- `enrich_swes.py` — LinkedIn profile enrichment

## Stack

- Python (requests, Flask)
- [Exa API](https://exa.ai) — semantic web search
- SQLite — job storage
- Vercel — web dashboard deployment

## Cost

A full run is approximately $0.50–1.00 (30 queries × 10 results at Exa pricing).

## License

MIT
