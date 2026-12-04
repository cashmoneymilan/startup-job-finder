# Personal Research

Personal Exa research workflows for job discovery, startup research, and profile enrichment.

Scripts:

- `quant_startup_finder.py`: quant-to-startup discovery.
- `yc_company_researcher.py`: YC company/founder research.
- `enrich_swes.py`: LinkedIn profile enrichment.

Folder conventions:

- `inputs/`: text or Markdown inputs.
- `outputs/`: generated CSV, JSON, and XLSX files.
- `caches/`: JSONL caches to avoid repeating Exa calls.

Examples:

```bash
cd /Users/milanmuriithi/startup-job-finder/research
python3 yc_company_researcher.py --input inputs/yc_companies.md --estimate-only
python3 quant_startup_finder.py --test
python3 enrich_swes.py
```

Tests:

```bash
python3 -m pytest personal/tests
```
