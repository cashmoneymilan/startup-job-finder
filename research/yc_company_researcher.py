#!/usr/bin/env python3
"""
Research a tiered YC-style company list with Exa.

Usage:
    export EXA_API_KEY=your_key
    python3 yc_company_researcher.py --input yc_companies.md --estimate-only
    python3 yc_company_researcher.py --input yc_companies.md --tier P0 --limit 20

Input format:
    P0: Search these first

    Defense, drones, autonomy, space

    GUILD — Defense supply chain.
    Hop Aero — Rocket cargo delivery to contested environments.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

import requests
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill


EXA_SEARCH_URL = "https://api.exa.ai/search"
EXA_CONTENTS_URL = "https://api.exa.ai/contents"
DEFAULT_DELAY_SECONDS = 1.0
DEFAULT_SEARCH_RESULTS = 5
DEFAULT_DEEP_URLS = 3
DEFAULT_COST_PER_CALL = 0.017

TIER_RE = re.compile(r"^(P\d+)\s*:|^(Wildcards)\b", re.IGNORECASE)
COMPANY_RE = re.compile(r"^(.+?)\s+[—-]\s+(.+?)\s*$")
SCORE_RE = re.compile(r"(?P<label>founder quality|market size|traction|non[- ]technical role leverage|equity upside)[^0-9]{0,40}(?P<score>10|[1-9])\b", re.IGNORECASE)
OFFICIAL_SOURCE_DOMAINS = {
    "ycombinator.com",
    "workatastartup.com",
    "github.com",
    "linkedin.com",
    "x.com",
    "twitter.com",
}
OFF_TARGET_DOMAINS = {
    "zerogtalent.com",
    "indeed.com",
    "glassdoor.com",
}
OPERATOR_TERMS = {
    "gtm",
    "go-to-market",
    "business development",
    "partnership",
    "sales",
    "customer",
    "operations",
    "ops",
    "strategy",
    "recruiting",
    "founder",
    "chief of staff",
    "government",
    "defense",
    "procurement",
    "supply chain",
    "marketplace",
    "data",
}
ROLE_PATH_TERMS = {
    "Founder Office": ("founder office", "founder's office", "chief of staff", "strategy"),
    "GTM": ("gtm", "go-to-market", "sales", "growth", "outbound"),
    "BD / Partnerships": ("business development", "bd", "partnership", "partner"),
    "Ops": ("operations", "ops", "procurement", "supply chain", "customer discovery"),
    "Recruiting": ("recruiting", "talent", "hiring"),
}
TECHNICAL_ONLY_TERMS = {
    "propulsion",
    "aerospace engineer",
    "robotics engineer",
    "mechanical engineer",
    "embedded",
    "firmware",
    "ml engineer",
    "research scientist",
}
CLEARANCE_TERMS = {
    "itar",
    "us person",
    "clearance",
    "classified",
    "defense",
    "military",
    "dod",
    "aerospace",
    "missile",
    "drone",
    "uas",
    "nato",
}

RESEARCH_PROMPT = (
    "Research this company as a potential early-career startup to join for maximum "
    "salary, equity upside, and career leverage. Find founders, founder LinkedIns, "
    "previous employers, prior startups or exits, technical credibility, founder-market "
    "fit, investor/backer quality, public traction, customers, hiring activity, open "
    "roles, headcount, social presence, product demos, and signs of revenue or user love. "
    "Score 1-10 on founder quality, market size, traction, non-technical role leverage, "
    "and equity upside. Prioritize founder's office, GTM, growth, BD, partnerships, "
    "recruiting, ops, strategy, customer development, and research roles. Distinguish "
    "direct page evidence from inference, and flag missing evidence."
)

HIRING_PROMPT = (
    "Find hiring and non-technical role leverage signals for this exact company only. "
    "Prioritize founder's office, GTM, growth, BD, partnerships, recruiting, ops, "
    "strategy, customer development, and research. Separate confirmed company openings "
    "from adjacent market or competitor role examples. Flag if no confirmed roles are found."
)

CONTENTS_PROMPT = (
    "For this exact company only, extract founder backgrounds, LinkedIns if visible, "
    "prior employers, product details, traction/customer/hiring/revenue signals, and "
    "score founder quality, market size, traction, non-technical role leverage, and "
    "equity upside from 1-10. Distinguish direct page evidence from inference."
)


@dataclass
class Company:
    tier: str
    category: str
    company_name: str
    one_liner: str
    order: int


def get_exa_api_key() -> str:
    return (os.environ.get("EXA_API_KEY") or "").strip().replace("\\n", "").strip('"')


def parse_company_list(text: str) -> list[Company]:
    tier = ""
    category = ""
    companies: list[Company] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        tier_match = TIER_RE.match(line)
        if tier_match:
            tier = (tier_match.group(1) or tier_match.group(2)).upper()
            category = ""
            continue
        if line.lower().startswith("paste this before") or line.lower().startswith("research each"):
            continue
        company_match = COMPANY_RE.match(line)
        if company_match and tier:
            companies.append(
                Company(
                    tier=tier,
                    category=category,
                    company_name=company_match.group(1).strip(),
                    one_liner=company_match.group(2).strip().rstrip("."),
                    order=len(companies) + 1,
                )
            )
            continue
        if tier and not line.endswith(".") and len(line) < 90:
            category = line

    return companies


def normalize_key(company: Company) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", company.company_name.lower()).strip("-")
    return f"{company.tier}:{slug}:{company.one_liner.lower()}"


def build_exact_query(company: Company, suffix: str) -> str:
    return (
        f'"{company.company_name}" "{company.one_liner}" YC startup '
        f"{company.category} founders founder LinkedIn previous employers investors "
        f"traction customers hiring roles headcount demos revenue user love {suffix}"
    ).strip()


def exa_search(
    api_key: str,
    query: str,
    summary_query: str,
    num_results: int,
    timeout: int,
) -> dict:
    payload = {
        "query": query,
        "num_results": num_results,
        "type": "neural",
        "use_autoprompt": True,
        "contents": {"summary": {"query": summary_query}},
    }
    response = requests.post(
        EXA_SEARCH_URL,
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()
    return response.json()


def exa_contents(api_key: str, urls: list[str], timeout: int) -> dict:
    payload = {
        "urls": urls,
        "summary": {"query": CONTENTS_PROMPT},
    }
    response = requests.post(
        EXA_CONTENTS_URL,
        headers={"x-api-key": api_key, "Content-Type": "application/json"},
        json=payload,
        timeout=timeout,
    )
    response.raise_for_status()
    return response.json()


def result_text(results: Iterable[dict]) -> str:
    parts = []
    for result in results:
        parts.append(result.get("title") or "")
        parts.append(result.get("summary") or "")
    return "\n".join(parts)


def parse_scores(text: str) -> dict[str, int | None]:
    scores = {
        "founder_quality_score": None,
        "market_size_score": None,
        "traction_score": None,
        "nontechnical_role_leverage_score": None,
        "equity_upside_score": None,
    }
    label_map = {
        "founder quality": "founder_quality_score",
        "market size": "market_size_score",
        "traction": "traction_score",
        "non-technical role leverage": "nontechnical_role_leverage_score",
        "non technical role leverage": "nontechnical_role_leverage_score",
        "equity upside": "equity_upside_score",
    }
    for match in SCORE_RE.finditer(text or ""):
        label = match.group("label").lower().replace("-", " ")
        key = label_map.get(label)
        if key and scores[key] is None:
            scores[key] = int(match.group("score"))
    return scores


def total_score(scores: dict[str, int | None]) -> int:
    return sum(value or 0 for value in scores.values())


def normalize_domain(url: str) -> str:
    host = urlparse(url or "").netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def normalized_company_tokens(name: str) -> list[str]:
    return [token for token in re.split(r"[^a-z0-9]+", name.lower()) if len(token) > 1]


def is_company_match(company: Company, result: dict) -> bool:
    haystack = f"{result.get('title', '')} {result.get('url', '')} {result.get('summary', '')}".lower()
    tokens = normalized_company_tokens(company.company_name)
    if not tokens:
        return False
    if company.company_name.lower() in haystack:
        return True
    return all(token in haystack for token in tokens)


def is_official_source(company: Company, result: dict) -> bool:
    domain = normalize_domain(result.get("url", ""))
    url = (result.get("url") or "").lower()
    if any(domain == item or domain.endswith(f".{item}") for item in OFFICIAL_SOURCE_DOMAINS):
        return is_company_match(company, result)
    company_slug = re.sub(r"[^a-z0-9]+", "", company.company_name.lower())
    domain_slug = re.sub(r"[^a-z0-9]+", "", domain.split(".")[0])
    return bool(company_slug and (company_slug in domain_slug or domain_slug in company_slug))


def source_metrics(company: Company, results: list[dict], collision_flags: list[str]) -> dict:
    official_count = sum(1 for result in results if is_official_source(company, result))
    matched_count = sum(1 for result in results if is_company_match(company, result))
    off_target_count = len(collision_flags)
    source_count = len({result.get("url") for result in results if result.get("url")})
    source_cleanliness_score = max(0, min(10, 10 - off_target_count * 2 + official_count))
    evidence_confidence_score = max(
        0,
        min(10, official_count * 3 + matched_count + min(source_count, 3) - off_target_count * 2),
    )
    return {
        "official_source_count": official_count,
        "matched_source_count": matched_count,
        "source_count": source_count,
        "off_target_count": off_target_count,
        "source_cleanliness_score": source_cleanliness_score,
        "evidence_confidence_score": evidence_confidence_score,
    }


def term_count(text: str, terms: set[str]) -> int:
    lower = text.lower()
    return sum(1 for term in terms if term in lower)


def milan_fit_score(company: Company, text: str, metrics: dict, base_role_score: int | None) -> int:
    operator_hits = term_count(text, OPERATOR_TERMS)
    technical_hits = term_count(text, TECHNICAL_ONLY_TERMS)
    score = (base_role_score or 0) + min(4, operator_hits) - min(3, technical_hits)
    if company.category and any(term in company.category.lower() for term in ("gtm", "supply chain", "finance", "industrial", "defense")):
        score += 1
    if metrics["off_target_count"]:
        score -= 2
    return max(0, min(10, score))


def reachout_wedge(company: Company, text: str) -> str:
    lower = f"{company.category} {company.one_liner} {text}".lower()
    name = company.company_name.lower()
    if name == "guild":
        return "Map defense manufacturers, procurement portals, bid categories, and supplier bottlenecks."
    if "arlo" in name:
        return "Map counter-UAS integrators, Ukrainian/Eastern European operators, critical infrastructure buyers, and NATO-adjacent procurement paths."
    if "lakonia" in name:
        return "Map police, emergency services, campus security, military comms teams, and public-safety radio workflows."
    if "human archive" in name or "cortex" in name:
        return "Map robotics labs, embodied AI teams, humanoid companies, warehouse robotics startups, data vendors, and real-world data collection partners."
    if "defense" in lower or "drone" in lower or "uas" in lower or "missile" in lower:
        return "Build a specific buyer map of defense primes, integrators, end users, and procurement channels."
    if "robot" in lower or "humanoid" in lower:
        return "Map robotics labs, pilot customers, and data/ops partners they could use for distribution."
    if "supply chain" in lower or "manufacturing" in lower or "procurement" in lower:
        return "Create a customer discovery list of operators, manufacturers, and workflow pain points."
    if "gtm" in lower or "sales" in lower or "outbound" in lower:
        return "Send a concise GTM teardown with ICP hypotheses and 50 high-fit prospect accounts."
    if "finance" in lower or "trading" in lower or "investment" in lower:
        return "Write a market map of target funds, workflows, and wedge use cases for an operator hire."
    return "Send a one-page founder memo: target users, outreach list, and one concrete distribution experiment."


def role_path(company: Company, text: str) -> str:
    lower = f"{company.one_liner} {company.category} {text}".lower()
    matches = [label for label, terms in ROLE_PATH_TERMS.items() if any(term in lower for term in terms)]
    if matches:
        return " / ".join(matches[:3])
    if term_count(lower, TECHNICAL_ONLY_TERMS) >= 2:
        return "Technical-only"
    return "Unknown"


def visa_clearance_friction(company: Company, text: str) -> str:
    lower = f"{company.one_liner} {company.category} {text}".lower()
    hits = term_count(lower, CLEARANCE_TERMS)
    if any(term in lower for term in ("itar", "us person", "security clearance", "classified")):
        return "High"
    if hits >= 3:
        return "High"
    if hits >= 1:
        return "Medium"
    return "Low"


def founder_verified(text: str) -> str:
    lower = text.lower()
    if "founder" in lower and ("linkedin" in lower or "previous" in lower or "prior" in lower or "ex-" in lower):
        return "Partial"
    if "founder" in lower:
        return "Partial"
    return "No"


def hiring_signal(text: str) -> str:
    lower = text.lower()
    if any(term in lower for term in ("open roles", "hiring", "jobs", "careers")):
        if any(term in lower for term in ("gtm", "operations", "business development", "growth", "sales", "partnership")):
            return "Active relevant roles"
        return "Active technical-only roles"
    return "Unknown"


def source_decision(metrics: dict) -> str:
    if metrics["off_target_count"] >= 3 or metrics["source_cleanliness_score"] < 5:
        return "Contaminated"
    if metrics["off_target_count"] in (1, 2) or metrics["source_cleanliness_score"] < 8:
        return "Minor cleanup"
    return "Clean"


def gap_labels(text: str, collision_flags: list[str], role: str, friction: str) -> str:
    lower = text.lower()
    labels = []
    if collision_flags:
        labels.append("Source contamination")
    if "customer" not in lower and "pilot" not in lower and "contract" not in lower:
        labels.append("Customer proof missing")
    if "founder" not in lower or "linkedin" not in lower:
        labels.append("Founder background missing")
    if role == "Unknown":
        labels.append("Hiring / role path missing")
    if "revenue" not in lower and "contract" not in lower:
        labels.append("Revenue or contract proof missing")
    if friction == "High":
        labels.append("Clearance / citizenship friction")
    if role == "Technical-only":
        labels.append("Too technical for Milan right now")
    if "technical feasibility" in lower or "unclear" in lower:
        labels.append("Technical feasibility unclear")
    return "; ".join(labels[:4]) if labels else "No major lean-pass gap beyond deeper verification"


def status_bucket(adjusted_score: int, fit_score: int, metrics: dict, source_call: str, role: str, friction: str) -> str:
    if source_call == "Contaminated":
        return "Source Retry"
    if fit_score < 4 or role == "Technical-only":
        return "Backlog / Kill"
    if friction == "High" and fit_score < 6:
        return "Backlog / Kill"
    if adjusted_score >= 32 and fit_score >= 7 and metrics["evidence_confidence_score"] >= 8:
        if source_call == "Minor cleanup":
            return "Deep Dive After Cleanup"
        return "Deep Dive"
    if adjusted_score >= 28 and fit_score >= 6:
        return "Deep Dive After Cleanup" if source_call == "Minor cleanup" else "Deep Dive"
    return "Backlog / Kill"


def why_interesting_sentence(company: Company, row_text: str, gaps: str) -> str:
    product = company.one_liner[:1].lower() + company.one_liner[1:] if company.one_liner else "the product"
    first_gap = (gaps.split(";")[0] if gaps else "deeper verification needed").strip().lower()
    return (
        f"Interesting because {company.company_name} targets {product}, with lean-pass evidence in "
        f"{company.category or 'its category'}, but {first_gap} still needs verification."
    )


def build_triage_fields(company: Company, row_text: str, metrics: dict, collision_flags: list[str]) -> dict:
    role = role_path(company, row_text)
    friction = visa_clearance_friction(company, row_text)
    source_call = source_decision(metrics)
    main_gap = gap_labels(row_text, collision_flags, role, friction)

    return {
        "why_interesting": why_interesting_sentence(company, row_text, main_gap),
        "key_evidence": f"{metrics['official_source_count']} official/source-like matches, {metrics['matched_source_count']} matched sources, {metrics['off_target_count']} off-target results.",
        "main_gap": main_gap,
        "milan_wedge": reachout_wedge(company, row_text),
        "reachout_artifact": reachout_wedge(company, row_text),
        "role_path": role,
        "visa_clearance_friction": friction,
        "founder_verified": founder_verified(row_text),
        "hiring_signal": hiring_signal(row_text),
        "source_decision": source_call,
    }


def add_decision_fields(row: dict) -> dict:
    company = Company(
        tier=row.get("tier", ""),
        category=row.get("category", ""),
        company_name=row.get("company_name", ""),
        one_liner=row.get("one_liner", ""),
        order=int(row.get("order") or 0),
    )
    all_results = row.get("raw_results") or []
    contents_results = row.get("contents_results") or []
    score_text = result_text(all_results) + "\n" + result_text(contents_results)
    scores = parse_scores(score_text)
    for key, value in scores.items():
        row[key] = row.get(key) if row.get(key) is not None else value

    collision_flags = detect_name_collision(company, all_results)
    metrics = source_metrics(company, all_results, collision_flags)
    fit_score = milan_fit_score(
        company,
        score_text,
        metrics,
        row.get("nontechnical_role_leverage_score"),
    )
    company_quality_score = total_score({
        "founder_quality_score": row.get("founder_quality_score"),
        "market_size_score": row.get("market_size_score"),
        "traction_score": row.get("traction_score"),
        "equity_upside_score": row.get("equity_upside_score"),
    })
    career_fit_score = fit_score + (row.get("nontechnical_role_leverage_score") or 0)
    adjusted_total_score = max(
        0,
        company_quality_score + career_fit_score + metrics["evidence_confidence_score"] - metrics["off_target_count"] * 3,
    )
    triage = build_triage_fields(company, score_text, metrics, collision_flags)
    triage["status"] = status_bucket(
        adjusted_total_score,
        fit_score,
        metrics,
        triage["source_decision"],
        triage["role_path"],
        triage["visa_clearance_friction"],
    )
    if triage["status"] == "Deep Dive":
        triage["next_action"] = "Run deep mode, verify founders/open roles/customer proof, then draft outreach artifact."
    elif triage["status"] == "Deep Dive After Cleanup":
        triage["next_action"] = "Clean source matches, then run deep mode and draft the reachout artifact."
    elif triage["status"] == "Source Retry":
        triage["next_action"] = "Rerun with exact YC URL/company domain and exclude contaminated domains before scoring."
    else:
        triage["next_action"] = "Keep in backlog unless a direct operator role or strong founder response appears."
    row.update({
        "name_collision_flags": collision_flags,
        "total_score": total_score({
            "founder_quality_score": row.get("founder_quality_score"),
            "market_size_score": row.get("market_size_score"),
            "traction_score": row.get("traction_score"),
            "nontechnical_role_leverage_score": row.get("nontechnical_role_leverage_score"),
            "equity_upside_score": row.get("equity_upside_score"),
        }),
        "company_quality_score": company_quality_score,
        "career_fit_score": career_fit_score,
        "milan_fit_score": fit_score,
        "adjusted_total_score": adjusted_total_score,
        **metrics,
        **triage,
    })
    return row


def summarize_results(results: list[dict], limit: int = 3) -> str:
    summaries = []
    for result in results[:limit]:
        title = (result.get("title") or "").strip()
        summary = (result.get("summary") or "").strip()
        if title or summary:
            summaries.append(f"{title}: {summary}")
    return "\n\n".join(summaries)


def detect_name_collision(company: Company, results: list[dict]) -> list[str]:
    flags = []
    expected = company.company_name.lower()
    for result in results:
        title = (result.get("title") or "").lower()
        url = (result.get("url") or "").lower()
        if expected and expected not in title and expected not in url:
            flags.append(f"possible off-target result: {result.get('title', '')} ({result.get('url', '')})")
    return flags[:5]


def load_cache(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    cache = {}
    with path.open(encoding="utf-8") as input_file:
        for line in input_file:
            if not line.strip():
                continue
            row = json.loads(line)
            key = row.get("cache_key")
            if key:
                cache[key] = row
    return cache


def append_cache(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as output:
        output.write(json.dumps(row, ensure_ascii=True) + "\n")


def estimate_calls(company_count: int, depth: str) -> int:
    if depth == "lean":
        return company_count
    if depth == "standard":
        return company_count * 2
    return company_count * 3


def research_company(
    api_key: str,
    company: Company,
    depth: str,
    num_results: int,
    timeout: int,
) -> dict:
    request_ids = []
    all_results = []
    search_response = exa_search(
        api_key,
        build_exact_query(company, ""),
        RESEARCH_PROMPT,
        num_results,
        timeout,
    )
    request_ids.append(search_response.get("requestId"))
    all_results.extend(search_response.get("results") or [])

    role_results = []
    if depth in {"standard", "deep"}:
        role_response = exa_search(
            api_key,
            build_exact_query(company, "jobs careers founder office GTM growth BD partnerships ops"),
            HIRING_PROMPT,
            num_results,
            timeout,
        )
        request_ids.append(role_response.get("requestId"))
        role_results = role_response.get("results") or []
        all_results.extend(role_results)

    contents_results = []
    if depth == "deep":
        urls = []
        seen = set()
        for result in all_results:
            url = result.get("url")
            if url and url not in seen:
                urls.append(url)
                seen.add(url)
            if len(urls) >= DEFAULT_DEEP_URLS:
                break
        if urls:
            contents_response = exa_contents(api_key, urls, timeout)
            request_ids.append(contents_response.get("requestId"))
            contents_results = contents_response.get("results") or []

    scores = parse_scores(result_text(all_results) + "\n" + result_text(contents_results))
    evidence_urls = []
    for result in [*all_results, *contents_results]:
        url = result.get("url")
        if url and url not in evidence_urls:
            evidence_urls.append(url)

    row = {
        **asdict(company),
        "depth": depth,
        "summary": summarize_results(all_results),
        "role_summary": summarize_results(role_results),
        "deep_summary": summarize_results(contents_results),
        "evidence_urls": evidence_urls,
        "exa_request_ids": [item for item in request_ids if item],
        **scores,
        "raw_results": all_results,
        "contents_results": contents_results,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "cache_key": normalize_key(company),
    }
    return add_decision_fields(row)


def select_companies(companies: list[Company], tier: str | None, limit: int | None) -> list[Company]:
    selected = companies
    if tier:
        selected = [company for company in selected if company.tier.lower() == tier.lower()]
    if limit:
        selected = selected[:limit]
    return selected


def write_json(rows: list[dict], output_dir: Path, timestamp: str) -> Path:
    path = output_dir / f"yc_company_research_{timestamp}.json"
    with path.open("w", encoding="utf-8") as output:
        json.dump(rows, output, indent=2, ensure_ascii=True)
    return path


def write_csv(rows: list[dict], output_dir: Path, timestamp: str) -> Path:
    path = output_dir / f"yc_company_research_{timestamp}.csv"
    columns = [
        "tier",
        "category",
        "company_name",
        "one_liner",
        "adjusted_total_score",
        "company_quality_score",
        "career_fit_score",
        "evidence_confidence_score",
        "source_cleanliness_score",
        "milan_fit_score",
        "status",
        "role_path",
        "visa_clearance_friction",
        "reachout_artifact",
        "founder_verified",
        "hiring_signal",
        "source_decision",
        "why_interesting",
        "key_evidence",
        "main_gap",
        "milan_wedge",
        "next_action",
        "total_score",
        "founder_quality_score",
        "market_size_score",
        "traction_score",
        "nontechnical_role_leverage_score",
        "equity_upside_score",
        "official_source_count",
        "matched_source_count",
        "off_target_count",
        "evidence_urls",
        "name_collision_flags",
        "summary",
        "role_summary",
        "deep_summary",
    ]
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for row in sorted(rows, key=lambda item: item.get("adjusted_total_score") or 0, reverse=True):
            writer.writerow({column: format_cell(row.get(column)) for column in columns})
    return path


def format_cell(value) -> str:
    if isinstance(value, list):
        return "\n".join(str(item) for item in value)
    if value is None:
        return ""
    return str(value)


def write_xlsx(rows: list[dict], output_dir: Path, timestamp: str) -> Path:
    path = output_dir / f"yc_company_research_{timestamp}.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Triage"
    triage_headers = [
        "Rank",
        "Tier",
        "Category",
        "Company",
        "One-liner",
        "Decision",
        "Company Quality",
        "Career Fit",
        "Confidence",
        "Cleanliness",
        "Milan Fit",
        "Status",
        "Role Path",
        "Visa / Clearance",
        "Why Interesting",
        "Next Action",
    ]
    ws.append(triage_headers)
    style_header(ws)

    sorted_rows = sorted(rows, key=lambda item: item.get("adjusted_total_score") or 0, reverse=True)
    for rank, row in enumerate(sorted_rows, 1):
        ws.append([
            rank,
            row.get("tier", ""),
            row.get("category", ""),
            row.get("company_name", ""),
            row.get("one_liner", ""),
            row.get("adjusted_total_score", ""),
            row.get("company_quality_score", ""),
            row.get("career_fit_score", ""),
            row.get("evidence_confidence_score", ""),
            row.get("source_cleanliness_score", ""),
            row.get("milan_fit_score", ""),
            row.get("status", ""),
            row.get("role_path", ""),
            row.get("visa_clearance_friction", ""),
            row.get("why_interesting", ""),
            row.get("next_action", ""),
        ])

    research = wb.create_sheet("Research Notes")
    research_headers = [
        "Rank",
        "Company",
        "Status",
        "Why Interesting",
        "Key Evidence",
        "Main Gap",
        "Milan Wedge",
        "Reachout Artifact",
        "Founder Verified",
        "Hiring Signal",
        "Source Decision",
        "Evidence URLs",
        "Flags",
    ]
    research.append(research_headers)
    style_header(research)
    for rank, row in enumerate(sorted_rows, 1):
        research.append([
            rank,
            row.get("company_name", ""),
            row.get("status", ""),
            row.get("why_interesting", ""),
            row.get("key_evidence", ""),
            row.get("main_gap", ""),
            row.get("milan_wedge", ""),
            row.get("reachout_artifact", ""),
            row.get("founder_verified", ""),
            row.get("hiring_signal", ""),
            row.get("source_decision", ""),
            format_cell(row.get("evidence_urls", [])),
            format_cell(row.get("name_collision_flags", [])),
        ])

    raw = wb.create_sheet("Raw Evidence")
    raw_headers = [
        "Rank",
        "Company",
        "Raw Total",
        "Founder",
        "Market",
        "Traction",
        "Role Leverage",
        "Equity",
        "Official Sources",
        "Matched Sources",
        "Off-target",
        "Summary",
        "Roles",
        "Deep Evidence",
        "Request IDs",
        "Fetched At",
        "Cache Key",
    ]
    raw.append(raw_headers)
    style_header(raw)
    for rank, row in enumerate(sorted_rows, 1):
        raw.append([
            rank,
            row.get("company_name", ""),
            row.get("total_score", ""),
            row.get("founder_quality_score", ""),
            row.get("market_size_score", ""),
            row.get("traction_score", ""),
            row.get("nontechnical_role_leverage_score", ""),
            row.get("equity_upside_score", ""),
            row.get("official_source_count", ""),
            row.get("matched_source_count", ""),
            row.get("off_target_count", ""),
            row.get("summary", ""),
            row.get("role_summary", ""),
            row.get("deep_summary", ""),
            format_cell(row.get("exa_request_ids", [])),
            row.get("fetched_at", ""),
            row.get("cache_key", ""),
        ])

    configure_sheet(ws, {
        "A": 8, "B": 10, "C": 28, "D": 24, "E": 38, "F": 10, "G": 16, "H": 12,
        "I": 12, "J": 12, "K": 10, "L": 24, "M": 28, "N": 16, "O": 58, "P": 52,
    })
    configure_sheet(research, {
        "A": 8, "B": 24, "C": 24, "D": 60, "E": 44, "F": 36, "G": 58,
        "H": 58, "I": 18, "J": 24, "K": 18, "L": 56, "M": 44,
    })
    configure_sheet(raw, {
        "A": 8, "B": 24, "C": 10, "D": 10, "E": 10, "F": 10, "G": 14,
        "H": 10, "I": 14, "J": 14, "K": 10, "L": 80, "M": 60, "N": 60,
        "O": 36, "P": 20, "Q": 46,
    })

    wb.save(path)
    return path


def style_header(ws) -> None:
    header_fill = PatternFill(fill_type="solid", fgColor="1F4E78")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center")


def configure_sheet(ws, widths: dict[str, int]) -> None:
    for column, width in widths.items():
        ws.column_dimensions[column].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Research YC-style company lists with Exa.")
    parser.add_argument("--input", required=True, help="Markdown/text company list to parse.")
    parser.add_argument("--output-dir", default="outputs", help="Directory for JSON/CSV/XLSX outputs.")
    parser.add_argument("--cache-file", default="caches/yc_company_research_cache.jsonl")
    parser.add_argument("--tier", default="P0", help="Tier to process, e.g. P0, P1, WILDCARDS. Use 'all' for all tiers.")
    parser.add_argument("--limit", type=int, default=20, help="Maximum companies to process after tier filtering.")
    parser.add_argument("--depth", choices=["lean", "standard", "deep"], default="lean")
    parser.add_argument("--num-results", type=int, default=DEFAULT_SEARCH_RESULTS)
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS)
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--estimate-only", action="store_true")
    parser.add_argument("--refresh", action="store_true", help="Ignore cached rows.")
    return parser


def main() -> int:
    args = build_arg_parser().parse_args()
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"ERROR: input file not found: {input_path}")
        return 1

    companies = parse_company_list(input_path.read_text(encoding="utf-8"))
    tier = None if args.tier.lower() == "all" else args.tier
    selected = select_companies(companies, tier, args.limit)
    if not selected:
        print("ERROR: no companies selected. Check --tier and input format.")
        return 1

    calls = estimate_calls(len(selected), args.depth)
    print(f"Parsed companies: {len(companies)}")
    print(f"Selected companies: {len(selected)}")
    print(f"Depth: {args.depth}")
    print(f"Estimated Exa calls: {calls}")
    print(f"Estimated cost at ${DEFAULT_COST_PER_CALL:.3f}/call: ~${calls * DEFAULT_COST_PER_CALL:.2f}")
    if args.estimate_only:
        return 0

    api_key = get_exa_api_key()
    if not api_key:
        print("ERROR: Set EXA_API_KEY environment variable.")
        return 1

    cache_path = Path(args.cache_file)
    cache = {} if args.refresh else load_cache(cache_path)
    rows = []
    for index, company in enumerate(selected, 1):
        key = normalize_key(company)
        if key in cache:
            row = add_decision_fields(cache[key])
            print(f"[{index}/{len(selected)}] cached {company.company_name}")
        else:
            print(f"[{index}/{len(selected)}] researching {company.company_name}")
            row = research_company(api_key, company, args.depth, args.num_results, args.timeout)
            append_cache(cache_path, row)
            time.sleep(args.delay)
        rows.append(row)

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = write_json(rows, output_dir, timestamp)
    csv_path = write_csv(rows, output_dir, timestamp)
    xlsx_path = write_xlsx(rows, output_dir, timestamp)

    print(f"\nSaved: {json_path}")
    print(f"Saved: {csv_path}")
    print(f"Saved: {xlsx_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
