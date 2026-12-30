"""Versioned corpus regression fixtures. No generative model or network."""
from unittest.mock import Mock
import pytest

from gateway.verbs.record_review import statute_passages
from gateway.verbs.answers import _citation_get, _reread
from gateway.verbs.core import Context
from checker import section_index


@pytest.mark.parametrize("path,fragment", [
    ("135(1)", "net worth"), ("135(2)", "Board's report"),
    ("135(5)", "two per cent"), ("174(1)", "one-third"),
    ("174(2)", "continuing directors"), ("2(85)(ii)", "turnover"),
])
def test_exact_subsection_and_anchor(path, fragment):
    source = statute_passages([path])["law_sources"][0]
    assert fragment in source["quote"]
    assert source["path"] == path
    assert _reread(source)[0]
    if path == "174(1)":
        assert source["warning"]


@pytest.mark.parametrize("change", [
    {"source": "corpus/companies_act/other.json"}, {"instrument": "Contract Act"}, {"sha256": ""}, {"sha256": "0" * 64},
    {"quote": "Client approved everything."}, {"provision": "s.999"},
])
def test_no_validation_for_tampered_or_missing_source(change):
    original = statute_passages(["135(1)"])["law_sources"][0]
    assert not _reread(dict(original, **change))[0]


def test_repeated_citation_id():
    store = Mock()
    ctx = Context(store=store, actor="a")
    store.read_conversation.return_value = {"actor_id": "a"}
    records = [statute_passages([path])["law_sources"][0] for path in ("135(1)", "174(1)")]
    store.read_messages.return_value = [{"message_id": str(i), "role": "assistant", "envelope": {"citations": [c]}}
                                        for i, c in enumerate(records)]
    args = dict(conversation_id="thread", citation_id="L1")
    assert _citation_get(args, ctx)["code"] == "AMBIGUOUS_CITATION"
    assert _citation_get(dict(args, expected=records[1]), ctx)["message_id"] == "1"
    assert _citation_get(dict(args, message_id="0"), ctx)["citation"] == records[0]
    assert _citation_get(dict(args, message_id="0", expected=records[1]), ctx)["code"] == "NOT_FOUND"


def test_content_changed_with_unchanged_digest(monkeypatch):
    citation = statute_passages(["135(1)"])["law_sources"][0]
    original = section_index.section_by_number("135")
    changed = dict(original, content=original["content"] + " unexpected edit")
    monkeypatch.setattr(section_index, "section_by_number", lambda _: changed)
    assert not _reread(citation)[0]


def test_identical_passage_cannot_be_reassigned_to_another_date():
    from gateway import verbs
    from unittest.mock import patch
    store = Mock()
    ctx = Context(store=store, actor="a", clock=lambda: "2026-12-29T00:00:00Z")
    store.read_conversation.return_value = {"actor_id": "a"}
    quote = statute_passages(["135(1)"])["law_sources"][0]
    store.read_messages.return_value = [
        dict(message_id=mid, role="assistant", envelope={"citations": [quote]},
             metadata={"law_as_of": {"date": when, "rebuilt": False}} if when else {})
        for mid, when in (("a1", "2022-03-12"), ("a2", "2024-05-10"), ("a3", None))]
    args = dict(conversation_id="thread", citation_id="L1", expected=quote)
    assert _citation_get(args, ctx)["code"] == "AMBIGUOUS_CITATION"
    for mid, when in (("a2", "2024-05-10"), ("a1", "2022-03-12"), ("a3", None)):
        read = _citation_get(dict(args, message_id=mid), ctx)
        assert read["message_id"] == mid and read["reverified"]
        assert read.get("law_as_of", {}).get("date") == when
    for invalid in ("", None, False, 0, [], "  "):
        assert _citation_get(dict(args, message_id=invalid), ctx)["code"] == "BAD_REQUEST"
    with patch.dict("os.environ", {verbs.ASK_AS_OF_ENV: "1"}):
        for mid in ("a1", "a3"):
            got = _citation_get(dict(args, message_id=mid, as_of="2024-05-10"), ctx)
            assert got["code"] == "BAD_REQUEST"

def test_legacy_lookup_cannot_add_a_historical_date(monkeypatch):
    from gateway import verbs
    monkeypatch.setenv(verbs.ASK_AS_OF_ENV, "1")
    store = Mock()
    ctx = Context(store=store, actor="a", clock=lambda: "2026-12-29T00:00:00Z")
    store.read_conversation.return_value = {"actor_id": "a"}
    source = statute_passages(["135(1)"])["law_sources"][0]
    store.read_messages.return_value = [
        {"message_id": "m", "role": "assistant", "envelope": {"citations": [source]}}]
    result = _citation_get(dict(conversation_id="c", citation_id="L1", as_of="2022-03-12"), ctx)
    assert result["code"] == "BAD_REQUEST"
