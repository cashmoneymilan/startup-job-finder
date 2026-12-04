import os
import sys


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import yc_company_researcher as ycr


SAMPLE_INPUT = """
Paste this before the company list:

Research each company below as a potential early-career startup to join.

P0: Search these first

Defense, drones, autonomy, space

GUILD — Defense supply chain.
Hop Aero — Rocket cargo delivery to contested environments.

Robotics and physical AI

Human Archive — Multimodal data provider for robotics and world modeling.

P1: Search after the first pass

Apollo Atomics — Compact nuclear machines.

Wildcards worth checking if Exa has strong signals

Mantis — Digital twins of humans.
"""


def test_parse_company_list_extracts_tiers_categories_and_order():
    companies = ycr.parse_company_list(SAMPLE_INPUT)

    assert [company.company_name for company in companies] == [
        "GUILD",
        "Hop Aero",
        "Human Archive",
        "Apollo Atomics",
        "Mantis",
    ]
    assert companies[0].tier == "P0"
    assert companies[0].category == "Defense, drones, autonomy, space"
    assert companies[2].category == "Robotics and physical AI"
    assert companies[3].tier == "P1"
    assert companies[4].tier == "WILDCARDS"
    assert companies[4].order == 5


def test_select_companies_filters_tier_and_limit():
    companies = ycr.parse_company_list(SAMPLE_INPUT)

    selected = ycr.select_companies(companies, "P0", 2)

    assert [company.company_name for company in selected] == ["GUILD", "Hop Aero"]


def test_parse_scores_handles_score_labels():
    text = """
    Founder quality: 8/10
    Market size - 7
    Traction: 4
    Non-technical role leverage: 6
    Equity upside: 9
    """

    scores = ycr.parse_scores(text)

    assert scores == {
        "founder_quality_score": 8,
        "market_size_score": 7,
        "traction_score": 4,
        "nontechnical_role_leverage_score": 6,
        "equity_upside_score": 9,
    }
    assert ycr.total_score(scores) == 34


def test_detect_name_collision_flags_off_target_results():
    company = ycr.Company("P0", "Defense", "GUILD", "Defense supply chain", 1)

    flags = ycr.detect_name_collision(
        company,
        [
            {"title": "GUILD - AI Procurement SaaS", "url": "https://guildai.co"},
            {"title": "Guilded: Chat for gaming communities", "url": "https://ycombinator.com/companies/guilded"},
            {"title": "Unrelated startup", "url": "https://example.com"},
        ],
    )

    assert len(flags) == 1
    assert "Unrelated startup" in flags[0]


def test_source_metrics_penalizes_collision_and_rewards_official_sources():
    company = ycr.Company("P0", "Defense", "GUILD", "Defense supply chain", 1)
    results = [
        {
            "title": "GUILD | Y Combinator",
            "url": "https://www.ycombinator.com/companies/guild",
            "summary": "GUILD defense supply chain",
        },
        {
            "title": "Unrelated job",
            "url": "https://zerogtalent.com/jobs/example",
            "summary": "A different company",
        },
    ]
    flags = ycr.detect_name_collision(company, results)

    metrics = ycr.source_metrics(company, results, flags)

    assert metrics["official_source_count"] == 1
    assert metrics["off_target_count"] == 1
    assert metrics["source_cleanliness_score"] < 10
    assert metrics["evidence_confidence_score"] > 0


def test_reachout_wedge_is_personal_fit_specific():
    company = ycr.Company("P0", "Defense", "Arlo Industries", "Passive aerial sensing for drones", 1)

    wedge = ycr.reachout_wedge(company, "counter-UAS defense customer discovery")

    assert "counter-uas" in wedge.lower()
    assert "nato" in wedge.lower()


def test_add_decision_fields_upgrades_cached_old_schema_row():
    row = {
        "tier": "P0",
        "category": "Defense",
        "company_name": "GUILD",
        "one_liner": "Defense supply chain",
        "order": 1,
        "raw_results": [
            {
                "title": "GUILD | Y Combinator",
                "url": "https://www.ycombinator.com/companies/guild",
                "summary": (
                    "Founder quality: 7. Market size: 8. Traction: 4. "
                    "Non-technical role leverage: 6. Equity upside: 8. "
                    "Defense procurement customer discovery."
                ),
            }
        ],
        "contents_results": [],
    }

    upgraded = ycr.add_decision_fields(row)

    assert upgraded["adjusted_total_score"] > 0
    assert upgraded["evidence_confidence_score"] > 0
    assert upgraded["milan_fit_score"] > 0
    assert upgraded["status"] in {"Deep Dive", "Deep Dive After Cleanup", "Source Retry", "Backlog / Kill"}
    assert upgraded["role_path"]
    assert upgraded["visa_clearance_friction"] in {"Low", "Medium", "High"}


def test_estimate_calls_by_depth():
    assert ycr.estimate_calls(10, "lean") == 10
    assert ycr.estimate_calls(10, "standard") == 20
    assert ycr.estimate_calls(10, "deep") == 30


def test_research_company_standard_uses_two_searches(monkeypatch):
    company = ycr.Company("P0", "Defense", "GUILD", "Defense supply chain", 1)
    calls = []

    def fake_search(api_key, query, summary_query, num_results, timeout):
        calls.append((query, summary_query))
        return {
            "requestId": f"request-{len(calls)}",
            "results": [
                {
                    "title": "GUILD - AI Procurement SaaS Platform",
                    "url": "https://guildai.co/",
                    "summary": (
                        "Founder quality: 7. Market size: 8. Traction: 4. "
                        "Non-technical role leverage: 6. Equity upside: 8."
                    ),
                }
            ],
        }

    monkeypatch.setattr(ycr, "exa_search", fake_search)

    row = ycr.research_company("key", company, "standard", 5, 45)

    assert len(calls) == 2
    assert row["company_name"] == "GUILD"
    assert row["total_score"] == 33
    assert row["adjusted_total_score"] > 0
    assert row["milan_fit_score"] > 0
    assert row["status"] in {"Deep Dive", "Deep Dive After Cleanup", "Source Retry", "Backlog / Kill"}
    assert row["exa_request_ids"] == ["request-1", "request-2"]
    assert row["evidence_urls"] == ["https://guildai.co/"]


def test_research_company_deep_fetches_top_urls(monkeypatch):
    company = ycr.Company("P0", "Defense", "GUILD", "Defense supply chain", 1)

    def fake_search(api_key, query, summary_query, num_results, timeout):
        return {
            "requestId": "search",
            "results": [
                {"title": "GUILD", "url": "https://guildai.co/", "summary": "Founder quality: 7"},
                {"title": "GUILD PlatoSeed", "url": "https://www.platoseed.com/companies/guild", "summary": ""},
            ],
        }

    def fake_contents(api_key, urls, timeout):
        assert urls[:2] == ["https://guildai.co/", "https://www.platoseed.com/companies/guild"]
        return {
            "requestId": "contents",
            "results": [
                {"title": "GUILD detail", "url": urls[0], "summary": "Market size: 8. Equity upside: 9."}
            ],
        }

    monkeypatch.setattr(ycr, "exa_search", fake_search)
    monkeypatch.setattr(ycr, "exa_contents", fake_contents)

    row = ycr.research_company("key", company, "deep", 5, 45)

    assert row["market_size_score"] == 8
    assert row["equity_upside_score"] == 9
    assert "GUILD detail" in row["deep_summary"]
