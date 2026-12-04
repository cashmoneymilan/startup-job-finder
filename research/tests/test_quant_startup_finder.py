import os
import sys


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from quant_startup_finder import (
    EXCLUDE_DOMAINS,
    V2_QUERIES,
    deduplicate_results,
    extract_company_info,
    extract_quant_firms_mentioned,
    has_whole_word_firm_match,
    is_excluded_domain,
)


def test_extract_quant_firms_mentioned_matches_known_firms():
    firms = extract_quant_firms_mentioned("Former Jane Street and Citadel engineer building a startup")

    assert firms == ["citadel", "jane street"]


def test_extract_quant_firms_mentioned_matches_sig_as_token():
    firms = extract_quant_firms_mentioned("Former SIG engineer building a startup")

    assert firms == ["sig"]


def test_extract_quant_firms_mentioned_does_not_match_sig_inside_words():
    firms = extract_quant_firms_mentioned("A signals intelligence startup using Statsig and strong design")

    assert firms == []


def test_whole_word_firm_match_handles_short_aliases():
    text = "former sig engineer joined imc trading after writing signal processing code"

    assert has_whole_word_firm_match(text, "sig")
    assert has_whole_word_firm_match(text, "imc")
    assert not has_whole_word_firm_match("designing significant signal tools", "sig")


def test_extract_quant_firms_mentioned_canonicalizes_de_shaw_variants():
    firms = extract_quant_firms_mentioned("Former D. E. Shaw developer building a startup")

    assert firms == ["d.e. shaw"]


def test_extract_quant_firms_mentioned_does_not_match_hormone_hrt():
    firms = extract_quant_firms_mentioned("A personal blog about stopping HRT hormone replacement therapy")

    assert firms == []


def test_extract_quant_firms_mentioned_matches_hrt_trading_context():
    firms = extract_quant_firms_mentioned("Former HRT engineer from Hudson River Trading building a startup")

    assert firms == ["hrt", "hudson river"]


def test_extract_company_info_marks_reference_domains():
    result = extract_company_info({
        "title": "Founder post",
        "url": "https://x.com/example/status/123",
        "summary": "Left Two Sigma to build something new",
    })

    assert result["domain"] == "x.com"
    assert result["is_reference"] is True
    assert result["has_quant_connection"] is True


def test_deduplicate_results_collapses_company_domains():
    results = [
        {
            "title": "One",
            "url": "https://example.ai/team",
            "domain": "example.ai",
            "is_reference": False,
        },
        {
            "title": "Two",
            "url": "https://example.ai/jobs",
            "domain": "example.ai",
            "is_reference": False,
        },
    ]

    unique = deduplicate_results(results)

    assert len(unique) == 1
    assert unique[0]["title"] == "One"


def test_deduplicate_results_keeps_distinct_reference_urls_on_same_domain():
    results = [
        {
            "title": "Post one",
            "url": "https://x.com/example/status/123?utm=ignore",
            "domain": "x.com",
            "is_reference": True,
        },
        {
            "title": "Post two",
            "url": "https://x.com/example/status/456",
            "domain": "x.com",
            "is_reference": True,
        },
    ]

    unique = deduplicate_results(results)

    assert [item["title"] for item in unique] == ["Post one", "Post two"]


def test_v2_query_set_has_targeted_sources_and_noise_exclusions():
    assert "site:wellfound.com founder previously at Citadel" in V2_QUERIES
    assert "a16z backed startup founded by former quant" in V2_QUERIES
    assert "site:x.com ex-Hudson River Trading building" in V2_QUERIES
    assert "site:x.com ex-HRT building" not in V2_QUERIES
    assert "efinancialcareers.com" in EXCLUDE_DOMAINS
    assert "quantbrainteasers.com" in EXCLUDE_DOMAINS
    assert "twosigma.com" in EXCLUDE_DOMAINS
    assert "join.com" in EXCLUDE_DOMAINS
    assert "berlinstartupjobs.com" in EXCLUDE_DOMAINS
    assert "careerservices.upenn.edu" in EXCLUDE_DOMAINS


def test_excluded_domain_filters_country_specific_efinancialcareers_domains():
    assert is_excluded_domain("efinancialcareers-canada.com")
    assert is_excluded_domain("www.efinancialcareers.hk")
    assert not is_excluded_domain("example.ai")


def test_excluded_domain_filters_v2_job_board_noise_domains():
    assert is_excluded_domain("join.com")
    assert is_excluded_domain("jobs.berlinstartupjobs.com")
    assert is_excluded_domain("careerservices.upenn.edu")
    assert is_excluded_domain("capd.mit.edu")
