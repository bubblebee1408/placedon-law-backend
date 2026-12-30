"""Mechanical oracle for the financial screen, independent of parser and rule constants."""
from datetime import date
from itertools import product

import pytest

from applicability import Result
from checker.company_profile import CompanyProfile, Figure, Money
from checker.obligations import _csr_applies
from gateway.verbs.record_review import statute_passages


def profile(**kw):
    return CompanyProfile(**dict(dict(company_class="private", incorporation_date=date(2012, 1, 1),
                                      as_of=date(2025, 4, 1)), **kw))


@pytest.mark.parametrize("cases", list(product(("missing", "low", "equal", "high", "old"), repeat=3)))
def test_limits(cases):
    figures = {}
    for (key, n), case in zip((("net_worth", 5000000000), ("turnover", 10000000000),
                               ("net_profit", 50000000)), cases):
        if case != "missing":
            figures[key] = Figure(Money(n + {"low": -1, "equal": 0, "high": 1, "old": 1}[case]),
                                  "2023-24" if case == "old" else "2024-25")
    expected = (Result.APPLIES if {"equal", "high"}.intersection(cases)
                else Result.DOES_NOT_APPLY if set(cases) == {"low"} else Result.INSUFFICIENT_DATA)
    assert _csr_applies(profile(**figures))[0] == expected


def test_fy_and_first_year():
    f = Figure(Money(50000000), "2024-25")
    assert _csr_applies(profile(net_profit=f, as_of=date(2025, 3, 31)))[0] == Result.INSUFFICIENT_DATA
    assert _csr_applies(profile(net_profit=f, incorporation_date=date(2025, 1, 1)))[0] == Result.INSUFFICIENT_DATA
    assert _csr_applies(profile(net_profit=f, as_of=date(2026, 3, 31)))[0] == Result.APPLIES
    assert _csr_applies(profile(turnover=Figure(Money(8500000000), "2024-25")))[0] == Result.INSUFFICIENT_DATA


def test_amended_subsection_boundaries():
    a,b,c = statute_passages(["135(1)", "135(8)", "135(9)"])["law_sources"]
    assert "immediately preceding financial year" in a["quote"]
    assert "fifty lakh" not in b["quote"] and "fifty lakh" in c["quote"]
    assert "directions" in b["quote"] and "directions" not in c["quote"]


def send(text, ctx=None, **kwargs):
    from gateway.verbs import Context
    from gateway.store import MemoryBackend
    from gateway.verbs.conversation import _conversation_send
    from unittest.mock import Mock

    ctx = ctx or Context(store=MemoryBackend(), tenant="test", actor="lawyer",
                         model_for=Mock(side_effect=AssertionError("unexpected model")), queue=object())
    return _conversation_send(dict(text=text, **kwargs), ctx)


def test_open_sources_across_repeated_turns():
    from gateway.verbs import Context
    from gateway.store import MemoryBackend
    from gateway.verbs.answers import _citation_get
    from gateway.verbs.csr import EXAMPLE

    ctx = Context(store=MemoryBackend(), actor="lawyer", tenant="demo", queue=object())
    cid = None
    for data, match in [("", "not enough"), (" net_profit=5cr", "is met"),
                        (" net_worth=0cr net_profit=4.9999999cr", "fall below")]:
        row = send(EXAMPLE + data, ctx, conversation_id=cid, sources=["held", "vault"])
        cid = row["conversation_id"]
        env = row["envelope"]
        assert env["status"] == "PARTIAL" and match in env["text_blocks"][0]["text"]
        assert not row["run_id"] and len(env["citations"]) == 3
        for c in env["citations"]:
            item = _citation_get(dict(conversation_id=cid, citation_id=c["id"], expected=c), ctx)
            section = item["section"]
            assert item["reverified"] and item["message_id"] == row["message_id"]
            assert section["text"][section["start"]:section["end"]] == c["quote"]


def test_no_silent_assumptions():
    from gateway.verbs.csr import EXAMPLE
    env = send("Our client is a private limited company with a turnover of ₹850 crore. Is CSR applicable?")["envelope"]
    assert env["status"] == "NEEDS_CLARIFICATION"
    assert "Which financial year" in env["text_blocks"][0]["text"]
    assert "immediately preceding" in env["citations"][0]["quote"]
    assert send(EXAMPLE, file_ids=["x"])["code"] == "BAD_REQUEST"
    for sources in ([], ["vault"], ["held", "other"]):
        assert send(EXAMPLE, sources=sources)["envelope"]["status"] == "ABSTAINED"


@pytest.mark.parametrize("bad", ["FY 2023-24: turnover=900cr", "FY 2024-25: turnover=2cr turnover=2000cr",
                                  "FY 2024-25: net_profit=4.99999999cr", "FY 2024-25: net_profit=5",
                                  "FY 2024-25: net_profit=-1cr", "FY 2024-25: net_profit=5cr and rule 8"])
def test_bad_templates(bad):
    env = send("CSR check for FY 2025-26 using " + bad)["envelope"]
    assert env["status"] == "NEEDS_CLARIFICATION" and not env["citations"]


def test_digest_drift(monkeypatch):
    from gateway.verbs import csr
    monkeypatch.setattr(csr, "SECTION_HASH", "0" * 64)
    env = send(csr.EXAMPLE)["envelope"]
    assert env["status"] == "ABSTAINED" and not env["citations"]


def test_reader_question():
    env = send("Does ₹850 crore turnover in FY 2024-25 settle the Section 135 CSR test for FY 2025-26?",
               sources=["held", "vault"])["envelope"]
    assert "not enough" in env["text_blocks"][0]["text"]
    assert "₹850 crore" in env["text_blocks"][2]["text"]


@pytest.mark.parametrize("words,outcome", [
    ("turnover of ₹850 crore", "not enough"), ("net worth was ₹500 crore", "is met"),
    ("CSR-adjusted net profit is INR 5 cr", "is met"), ("turnover of ₹1000 crore", "is met")])
def test_plain_question(words, outcome):
    row = send(f"Is CSR applicable for FY 2025-26 if {words} in FY 2024-25?", sources=["held", "vault"])
    assert outcome in row["envelope"]["text_blocks"][0]["text"]
    assert row["sources"]["searched"] == ["held"]
    assert row["sources"]["report"][1]["outcome"] == "NOT_SEARCHED"


def test_sibling_quote_mixup_abstains(monkeypatch):
    from gateway.verbs import csr
    sources = statute_passages(["135(1)", "135(5)", "135(9)"])
    sources["law_sources"][2]["quote"] = sources["law_sources"][0]["quote"]
    monkeypatch.setattr(csr, "statute_passages", lambda _: sources)
    assert send(csr.EXAMPLE)["envelope"]["status"] == "ABSTAINED"


def test_calendar_figure_input():
    from gateway.verbs import Context
    from gateway.verbs.company import _calendar_upcoming
    ctx = Context(clock=lambda: "2025-04-07T00:00:00Z")
    company = dict(company_class="private", incorporation_date="2016-05-10",
                   turnover=dict(rupees=8500000000, financial_year="2024-25"))
    assert "due" in _calendar_upcoming(dict(company=company), ctx)
    for amount in (True, -1, 0.5, "1000"):
        company["turnover"]["rupees"] = amount
        assert _calendar_upcoming(dict(company=company), ctx)["code"] == "BAD_REQUEST"
