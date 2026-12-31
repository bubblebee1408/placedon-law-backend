"""Opt-in, closed-form Companies Act example. No inference from free prose."""
from datetime import date
import hashlib
import re
from uuid import uuid4

from applicability import Result
from checker.company_profile import Figure, Money
from checker.obligations import csr_thresholds
from gateway import envelope as ev
from gateway.verbs.record_review import statute_passages

EXAMPLE = "CSR check for FY 2025-26 using FY 2024-25: turnover=850cr"
SECTION_HASH = "3d0bced79b390434d094b09002feb30f43d471d0eea05086aacf5e612b1b26b6"
# Freeze both the raw instrument and the reviewed parser spans. A correct
# section digest alone cannot detect a mislabelled sibling subsection.
_PASSAGES = {
    "135(1)": "6671a18a22c04ad2ee09cade53ca0fbadf964a01b418486df073be4c4ea113aa",
    "135(5)": "4f15ed87d2c7471b56b79014d3032465af65ab914087213405768cbbd34a29fb",
    "135(9)": "34d8c0dc4a997b136803f1c938a01028569e1c6980a7289f7766e87f9022ad6d",
}
_COMMAND = re.compile(r"CSR\s+check\s+for\s+FY\s+2025-26\s+using\s+FY\s+2024-25:\s*(.+)", re.I | re.ASCII)
_FIELD = re.compile(r"(turnover|net_worth|net_profit)=([0-9]{1,9})(?:\.([0-9]{1,7}))?cr", re.ASCII)
_LABEL = {
    Result.APPLIES: "At least one financial threshold is met.",
    Result.DOES_NOT_APPLY: "All three figures fall below the financial thresholds.",
    Result.INSUFFICIENT_DATA: "There is not enough information to decide.",
}


_DATED = re.compile(r"Does ₹([0-9]{1,9}(?:\.[0-9]{1,7})?) crore turnover in FY 2024-25 "
                    r"settle the Section 135 CSR test for FY 2025-26\?", re.I | re.ASCII)
_TURNOVER_ONLY = re.compile(
    r"(?:our client is a |a )?private (?:limited |ltd\.? )?company (?:with|has) (?:a )?turnover "
    r"(?:of )?(?:₹|rs\.? |inr )?\s*[0-9]{1,9}(?:\.[0-9]{1,7})? (?:crore|cr)\.? "
    r"is csr applicable\??", re.I | re.ASCII)


# Whole-question matching keeps extra qualifiers and other Acts out of the calculation.
_PLAIN = re.compile(
    r"(?:does csr apply|is csr applicable|is the section 135 threshold met) for FY 2025-26 "
    r"(?:if|with) (?:a |the )?(turnover|net worth|csr-adjusted net profit) "
    r"(?:of |was |is )?(?:₹|rs\.? |inr )\s*([0-9]{1,9}(?:\.[0-9]{1,7})?) (?:cr|crore) "
    r"(?:in|for) FY 2024-25\??", re.I | re.ASCII)


def matches(text):
    return bool(re.match(r"^\s*csr\s+check\b", text, re.I) or _TURNOVER_ONLY.fullmatch(text.strip())
                or _DATED.fullmatch(text.strip()) or _PLAIN.fullmatch(text.strip()))


def parse(text):
    plain = _PLAIN.fullmatch(text.strip())
    if plain:
        key = {"net worth": "net_worth", "turnover": "turnover",
               "csr-adjusted net profit": "net_profit"}[plain[1].lower()]
        text = EXAMPLE.replace("turnover=850cr", f"{key}={plain[2]}cr")
    dated = _DATED.fullmatch(text.strip())
    if dated:
        text = EXAMPLE.replace("850cr", dated[1] + "cr")
    request = _COMMAND.fullmatch(text.strip())
    if not request:
        return None
    fields = {}
    for item in request[1].lower().split():
        match = _FIELD.fullmatch(item)
        if not match or match[1] in fields:
            return None
        rupees = int(match[2]) * 10_000_000 + int((match[3] or "").ljust(7, "0"))
        fields[match[1]] = Figure(Money(rupees), "2024-25")
    return fields or None


def screen(text, today, *, enabled):
    def stop(status, message):
        return ev.build(status=status, task="RESEARCH_QUESTION", as_of=today,
                        text_blocks=[{"text": message, "citation_ids": []}])

    if not enabled:
        return stop(ev.ABSTAINED, "Select only the held Companies Act source for this example.")
    figures = parse(text)
    incomplete = bool(_TURNOVER_ONLY.fullmatch(text.strip()))
    if not figures and not incomplete:
        return stop(ev.NEEDS_CLARIFICATION, f"Use this example exactly, then edit the figures. {EXAMPLE}. "
                    "Add net_worth=100cr or net_profit=2cr with spaces. Use each field once. "
                    "Only the stated years and nonnegative crore values to whole rupees are supported.")
    paths = list(_PASSAGES)
    sources = statute_passages(paths).get("law_sources", [])
    if ([s["path"] for s in sources] != paths or any(
            s.get("sha256") != SECTION_HASH or s.get("warning")
            or s.get("fetched_at") != "2026-08-18T22:17:19+00:00"
            or hashlib.sha256(s["quote"].encode()).hexdigest() != _PASSAGES[s["path"]]
            or s.get("source") != "corpus/companies_act/1326.json" for s in sources)):
        return stop(ev.ABSTAINED, "The source version needs review. No financial test was run.")
    citations = [ev.citation(id="c" + uuid4().hex, **{k: s[k] for k in
                 ("instrument", "provision", "quote", "source", "sha256", "fetched_at")}) for s in sources]
    if incomplete:
        return ev.build(status=ev.NEEDS_CLARIFICATION, task="RESEARCH_QUESTION", as_of=today,
                        text_blocks=[
                            {"text": "Which financial year are you assessing, and which year does the turnover cover? "
                             "Confirm the currency and the company’s standalone figures. Section 135(1) uses the "
                             "immediately preceding financial year. If turnover is below ₹1,000 crore, "
                             "also check net worth and CSR-adjusted net profit.",
                             "citation_ids": [citations[0]["id"]]},
                            {"text": "For an April–March company assessing FY 2025–26, edit this example "
                             "with confirmed figures. " + EXAMPLE + " net_worth=100cr net_profit=2cr",
                             "citation_ids": []}], citations=citations[:1])
    result, basis = csr_thresholds(date(2025, 3, 31), figures)
    first, spend, committee = [c["id"] for c in citations]
    blocks = [
        {"text": f"FY 2025–26 · Section 135(1) financial screen. {_LABEL[result]}",
         "citation_ids": [first]},
        {"text": "This example assumes an Indian company with a completed April–March year. "
         "It uses only your entries as standalone amounts and assumes any profit is already "
         "adjusted for CSR. Check those assumptions against the accounts.", "citation_ids": []},
        {"text": "Meeting any one limit is sufficient for this test. The limits are ₹500 crore net worth, ₹1,000 crore "
         "turnover or ₹5 crore net profit in the immediately preceding financial year. " + basis.rstrip(".") + ".",
         "citation_ids": [first]},
        {"text": "Section 135(5) uses average net profits to work out spending. "
         "Section 135(9) addresses required spending of ₹50 lakh or less. This screen cannot "
         "decide committee duties. Check Rule 3 of the CSR Policy Rules and any balance in the "
         "Unspent CSR Account before relying on that exception.",
         "citation_ids": [spend, committee]},
        {"text": f"Held Companies Act copy retrieved {sources[0]['fetched_at'][:10]}. "
         "This exercise does not verify the historical text, later changes or full compliance.",
         "citation_ids": []},
    ]
    if result == Result.INSUFFICIENT_DATA:
        blocks.insert(3, {"text": "To check more figures, edit this fictional example and replace every value "
                          "with the corresponding confirmed figure. " + EXAMPLE + " net_worth=100cr net_profit=2cr",
                          "citation_ids": []})
    body_status = ev.B_NEED_FACT if result == Result.INSUFFICIENT_DATA else ev.B_ANSWERED
    return ev.build(status=ev.PARTIAL, task="RESEARCH_QUESTION", as_of=today, text_blocks=blocks,
                    bodies=[ev.body("CA2013", "Companies Act, 2013", body_status, "Financial screen only.")],
                    citations=citations)
