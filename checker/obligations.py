"""The obligation register — rows generated from a company, not from documents.

This is the inversion the whole product rests on, and it is worth stating
before the code:

    In tabular contract review a row is A DOCUMENT YOU HAVE.
    In a compliance matrix a row is AN OBLIGATION THE LAW IMPOSES.

The consequence is that the most valuable rows are the ones with NO document
behind them. A company that has held no board meeting all year still gets a
row saying so, and that row is the one a director needs. A document-mass
architecture cannot generate it: a corpus can only be asked about what is in
it. This register is generated from a `CompanyProfile` alone, so a company that
has uploaded nothing still gets a complete matrix.

## Every row is one of five things, and they are not interchangeable

    APPLIES_SATISFIED       the duty attaches and the evidence shows it met
    APPLIES_NOT_SATISFIED   the duty attaches and the evidence shows it unmet
    APPLIES_UNDETERMINED    the duty attaches; we cannot say whether it is met
    DOES_NOT_APPLY          the duty does not attach to this company
    CANNOT_DETERMINE        we cannot say whether the duty even attaches

The last two are the ones a careless system collapses. "This does not apply to
you" and "I cannot tell whether this applies to you" are different sentences,
and only one of them is safe to act on. `applicability.Result` already keeps
INSUFFICIENT_DATA distinct from DOES_NOT_APPLY; this module keeps that
distinction all the way to the row.

## No obligation states its own threshold

An obligation names its provision and the checker that answers it. Amounts and
dates come from `prescribed_thresholds`, which refuses what it has not
acquired. So a register row can be blocked by a missing Rule, and it says which
one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Callable

from applicability import Result
from checker.company_profile import CompanyProfile

# Row states. Deliberately five, not three.
APPLIES_SATISFIED = "APPLIES_SATISFIED"
APPLIES_NOT_SATISFIED = "APPLIES_NOT_SATISFIED"
APPLIES_UNDETERMINED = "APPLIES_UNDETERMINED"
DOES_NOT_APPLY = "DOES_NOT_APPLY"
CANNOT_DETERMINE = "CANNOT_DETERMINE"

ROW_STATES = (APPLIES_SATISFIED, APPLIES_NOT_SATISFIED, APPLIES_UNDETERMINED,
              DOES_NOT_APPLY, CANNOT_DETERMINE)

# A PERIOD marker, not a row state: the period a periodic duty is measured over has not
# ended on the read date, so a count so far is not a shortfall (A-012 NEW-5; founder rule
# 3, 2026-09-30; contract.md D24). The row keeps a state from ROW_STATES -- a client that
# knows only those still reads it as not-a-defect -- and carries `period` beside it.
IN_PROGRESS = "IN_PROGRESS"

# States in which a reviewer must look. A row nobody has to read is a row that
# can be wrong quietly.
NEEDS_ATTENTION = (APPLIES_NOT_SATISFIED, APPLIES_UNDETERMINED, CANNOT_DETERMINE)


@dataclass(frozen=True)
class Evidence:
    """What the user has told us actually happened. Facts, never conclusions.

    Absent is not zero. `board_meetings=None` means "we were not told"; an empty
    list means "we were told there were none", and those are different rows. A
    system that folded them together would tell a company that filed nothing the
    same thing it tells a company that held no meetings, and only one of those
    is a finding.
    """
    agm_dates: tuple[date, ...] | None = None
    financial_year_end: date | None = None
    board_meetings: tuple[date, ...] | None = None
    calendar_year: int | None = None
    total_board_strength: int | None = None
    special_resolution_for_excess_directors: bool | None = None
    first_financial_year_end: date | None = None   # s.96(1) first proviso
    aoc4_filed_on: date | None = None              # s.137(1)
    annual_return_filed_on: date | None = None     # s.92(4)
    resident_director_days: int | None = None      # s.149(3): max days-in-India
                                                   # among the directors, this FY
    # WHICH financial year those days were counted in. s.149(3) is a duty about one year,
    # and it is not always the year the FIGURES are for: a diligence pack filed in
    # October 2026 carries FY 2025-26 accounts and residency counted so far in 2026-27.
    # Reading the period off `profile.latest_financial_year` made the decider test the
    # days against an ALREADY-CLOSED year, so a part-year count came back as a shortfall.
    # Absent falls back to the profile's, which is right when they are the same year.
    residency_financial_year: str | None = None
    incorporated_this_financial_year: bool | None = None  # s.149(3) proviso
    # The date the evidence is READ on: the earlier of as_of and the day the answer is
    # made. A periodic duty whose period ends after it is IN_PROGRESS. None = not told.
    read_on: date | None = None

    # ── transaction evidence for the s.185/186/188 controls (all Optional) ──
    # None means "we were not told"; an empty tuple means "we were told there are
    # none". The deciders below refuse (UNDETERMINED) on None and assess a tuple.
    entity_graph: "object | None" = None           # a checker.entity_graph.EntityGraph
    loans_s185: "tuple | None" = None              # tuple[s185.LoanFacts]
    rpts_s188: "tuple | None" = None               # tuple[s188.TxnFacts]
    investments_s186: "tuple | None" = None        # tuple[s186.InvestmentFacts]
    borrowings_s180: "tuple | None" = None         # tuple[s180.BorrowingFacts]
    director_contracts_s184: "tuple | None" = None  # tuple[(director, counterparty)]

    # ── expansion batch 2 ──
    annual_return_filed_fys: tuple[str, ...] | None = None   # s.164(2)(a)
    first_auditor_appointed_on: date | None = None           # s.139(6)
    special_resolutions_s117: "tuple | None" = None          # s.117(1): (passed, filed|None)
    financials_sent_on: date | None = None                   # s.136(1)
    charges_s77: "tuple | None" = None                       # s.77(1): (created, registered|None)
    registered_office_from: date | None = None               # s.12(3)


# A decider answers "was it complied with", given the profile and the evidence.
# It returns None when the evidence does not settle it — which is the common
# case and must never be mistaken for a pass.
Decider = Callable[[CompanyProfile, Evidence], "tuple[bool | str | None, str]"]
# ...or (IN_PROGRESS, why): the period has not ended, so neither answer is available yet.


@dataclass(frozen=True)
class Obligation:
    """One duty under the Act, and how this system decides it."""
    obligation_id: str
    duty: str                     # in a practitioner's words, not the statute's
    provision: str                # instrument-qualified citation
    applies_when: Callable[[CompanyProfile], tuple[Result, str]]
    evidence_needed: tuple[str, ...] = ()
    note: str = ""
    decided_by: Decider | None = None
    # Limbs of the provision this system does NOT decide. A duty with any
    # undecided limb can never render APPLIES_SATISFIED, because a partial pass
    # under a green badge reads as a full pass -- which is how a tool tells a
    # director their year is fine when it is not.
    limbs_not_decided: tuple[str, ...] = ()


@dataclass
class Row:
    """One obligation against one company at one date."""
    obligation_id: str
    duty: str
    provision: str
    state: str
    basis: str                            # why the row says what it says
    missing_facts: tuple[str, ...] = ()
    blocked_by: str = ""                  # a task id, where a source is missing
    evidence: tuple[str, ...] = field(default_factory=tuple)
    period: str = ""                      # IN_PROGRESS when the duty's period is running

    @property
    def needs_attention(self) -> bool:
        return self.state in NEEDS_ATTENTION


def _small_company(p: CompanyProfile) -> tuple[Result, str]:
    from checker.classify import small_company
    verdict, trace = small_company(p)
    return verdict, trace.detail


def _every_company(p: CompanyProfile) -> tuple[Result, str]:
    return Result.APPLIES, "applies to every company registered under the Act"


def _audit_committee(p: CompanyProfile) -> tuple[Result, str]:
    """s.177(1): every LISTED PUBLIC company (Act text) and a prescribed class.

    The Act's own trigger — a listed public company — is decided. The prescribed
    class for everyone else is set by Rule 6 of the Companies (Meetings of Board
    and its Powers) Rules, 2014, which is held but not reviewed, so it refuses
    (S-177-RULES) rather than guessing which unlisted companies fall in.
    """
    if p.company_class == "public" and p.is_listed is True:
        return Result.APPLIES, ("a listed public company must constitute an Audit "
                                "Committee (s.177(1))")
    if p.is_listed is None and p.company_class == "public":
        return (Result.INSUFFICIENT_DATA,
                "a public company whose listing status is unknown: a listed public "
                "company must have an Audit Committee (s.177(1)); the prescribed class "
                "for others is Rule 6, not yet reviewed (S-177-RULES)")
    return (Result.INSUFFICIENT_DATA,
            "not a listed public company: whether an Audit Committee is required turns "
            "on the prescribed class under Rule 6 of the Companies (Meetings of Board "
            "and its Powers) Rules, 2014, held but not reviewed (S-177-RULES)")


def _kmp(p: CompanyProfile) -> tuple[Result, str]:
    """s.203(1): whole-time KMP for a PRESCRIBED class of companies.

    s.203 has no Act-stated trigger — the class is entirely prescribed by the
    Companies (Appointment and Remuneration of Managerial Personnel) Rules, 2014,
    which this corpus does not hold. So the obligation exists but its applicability
    cannot be decided until that rule is acquired and reviewed (S-203-RULES).
    """
    return (Result.INSUFFICIENT_DATA,
            "the whole-time KMP requirement applies to a prescribed class of "
            "companies; that class is set by the Companies (Appointment and "
            "Remuneration of Managerial Personnel) Rules, 2014, not held or reviewed "
            "(S-203-RULES)")


def _not_opc_single_director(p: CompanyProfile) -> tuple[Result, str]:
    # s.173(5) proviso disapplies s.173 for a one-person company with a single
    # director. We do not hold director counts for every profile, so this
    # refuses rather than assuming a board exists.
    if p.company_class != "opc":
        return Result.APPLIES, "not a one-person company, so s.173 applies in full"
    if p.director_count is None:
        return (Result.INSUFFICIENT_DATA,
                "a one-person company with only one director is outside s.173; "
                "the director count is not on the profile")
    if p.director_count == 1:
        return Result.DOES_NOT_APPLY, "one-person company with a single director"
    return Result.APPLIES, "one-person company with more than one director"


# s.135(1) thresholds, verbatim from our corpus: "net worth of rupees five
# hundred crore or more, or turnover of rupees one thousand crore or more or a
# net profit of rupees five crore or more during the immediately preceding
# financial year". Held here as amounts because they are stated in the Act
# itself, not delegated to a rule -- the first threshold obligation this system
# can decide today, and the reason it is not blocked like s.203 or s.177.
from checker.company_profile import Figure as _Figure, Money as _Money
_CSR_TESTS = (("net_worth", _Money.crore(500)),
              ("turnover", _Money.crore(1000)),
              ("net_profit", _Money.crore(5)))


def _csr_applies(p: CompanyProfile) -> tuple[Result, str]:
    """Ordinary domestic April–March financial screen. Never determine committee duties."""
    if (p.company_class not in ("private", "public", "opc")
            or type(p.as_of) is not date or type(p.incorporation_date) is not date
            or p.as_of.year < 1902):
        return Result.INSUFFICIENT_DATA, "Confirm the domestic company class and financial cycle."
    end = date(p.as_of.year - int(p.as_of.month < 4), 3, 31)
    if p.incorporation_date >= date(end.year, 1, 1):
        return Result.INSUFFICIENT_DATA, "Confirm the first completed financial year."
    return csr_thresholds(end, {name: getattr(p, name) for name, _ in _CSR_TESTS})


def _csr_amount(rupees: int) -> str:
    whole, fraction = divmod(rupees, 10_000_000)
    digits = f"{whole:,}.{fraction:07}".rstrip("0").rstrip(".")
    return f"₹{digits} crore"


def csr_thresholds(end: date, figures: dict[str, _Figure]) -> tuple[Result, str]:
    """Single comparison path shared by the register and the explicit example."""
    period = f"FY {end.year - 1}-{end.year % 100:02}"
    met, unknown, below = [], [], []
    for name, limit in _CSR_TESTS:
        fig = figures.get(name)
        label = name.replace("_", " ")
        if (not isinstance(fig, _Figure) or not isinstance(fig.amount, _Money)
                or not isinstance(fig.financial_year, str) or _fy_end(fig.financial_year) != end):
            unknown.append(label)
        elif fig.amount.rupees >= limit.rupees:
            met.append(f"{label} {_csr_amount(fig.amount.rupees)} reaches {limit}")
        else:
            below.append(f"{label} {_csr_amount(fig.amount.rupees)} is below {limit}")
    basis = period + ". " + ". ".join(met + below)
    if unknown:
        basis = basis.rstrip() + (". " if met or below else " ") + "Missing or wrong year for " + ", ".join(unknown)
    if met:
        return Result.APPLIES, basis + ". Check committee exceptions separately."
    if unknown:
        return Result.INSUFFICIENT_DATA, basis + ". Any missing figure could cross its threshold."
    return Result.DOES_NOT_APPLY, basis + ". All three are below their thresholds."


def _agm_applies(p: CompanyProfile) -> tuple[Result, str]:
    # s.96(1) opens "Every company other than a One Person Company".
    if p.company_class == "opc":
        return Result.DOES_NOT_APPLY, "s.96(1) excludes a One Person Company"
    return Result.APPLIES, "s.96(1) reaches every company other than an OPC"


# s.173(1): "not more than one hundred and twenty days shall intervene between two
# consecutive meetings of the Board". Named, because it is used mid-year to settle a gap
# that is already complete.
_S173_MAX_GAP_DAYS = 120


def _decide_board(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.173 count and spacing, from the dates the user supplied.

    Delegates to checker.s173_slice, which already holds the ceiling-vs-floor
    distinction and surfaces quorum as an open question rather than assuming it.
    A COMPLIANT there is a genuine pass; anything else is not a fail, because
    s173_slice returns INDETERMINATE for things it deliberately does not decide.
    """
    if ev.board_meetings is None:
        return None, "no board meeting dates were supplied"
    if ev.calendar_year is None:
        return None, "board meeting dates were supplied without the year they belong to"

    from checker.classify import small_company
    from checker.s173_slice import COMPLIANT, NOT_COMPLIANT, review

    verdict, _ = small_company(p)
    if verdict is Result.APPLIES:
        cls = "small_company"
    elif verdict is Result.DOES_NOT_APPLY:
        cls = "other"
    else:
        # The relaxed regime turns on a classification that refuses. Running the
        # standard regime anyway would impose the stricter duty on a company
        # that may not owe it, so this declines instead.
        return None, ("the s.173(5) regime depends on small-company status, "
                      "which cannot be determined")

    year_end = date(ev.calendar_year, 12, 31)
    if ev.read_on is not None and year_end > ev.read_on:
        held = sorted(d for d in ev.board_meetings
                      if d.year == ev.calendar_year and d <= ev.read_on)
        # A gap between two meetings that have BOTH already happened is complete: no
        # later meeting can shorten it. s.173(1)'s ceiling of 120 days between
        # consecutive meetings is therefore decidable mid-year, and hiding it behind
        # IN_PROGRESS reports a certain breach as an open question.
        #
        # Only under the STANDARD regime. s.173(5) relaxes small companies to one meeting
        # per half-year with a minimum gap, and there is no 120-day ceiling to breach --
        # applying one would impose a duty the company does not owe, which is the same
        # error the small-company refusal above exists to avoid.
        if cls == "other" and len(held) >= 2:
            gaps = [(b - a).days for a, b in zip(held, held[1:])]
            worst = max(gaps)
            if worst > _S173_MAX_GAP_DAYS:
                a, b = next((a, b) for a, b in zip(held, held[1:])
                            if (b - a).days == worst)
                return False, (
                    f"s.173(1) allows not more than {_S173_MAX_GAP_DAYS} days between two "
                    f"consecutive board meetings, and {a.isoformat()} to {b.isoformat()} "
                    f"is {worst} days. Both meetings have already happened, so the gap is "
                    f"complete and no later meeting can shorten it -- the breach is "
                    f"certain now, not once the year ends")
        n = len([d for d in ev.board_meetings if d.year == ev.calendar_year])
        return IN_PROGRESS, (
            f"calendar year {ev.calendar_year} has not ended on {ev.read_on.isoformat()}. "
            f"s.173 sets a minimum for the whole year, so {n} meeting(s) so far is not a "
            f"shortfall; it is decided once the year ends. No completed gap between "
            f"meetings held so far exceeds {_S173_MAX_GAP_DAYS} days")

    r = review(company_class=cls, calendar_year=ev.calendar_year,
               meetings=list(ev.board_meetings),
               total_board_strength=ev.total_board_strength)
    if r.status == COMPLIANT:
        return True, f"{len(ev.board_meetings)} meetings; {r.regime}"
    if r.status == NOT_COMPLIANT:
        failed = [f.rule for f in r.findings if f.satisfied is False]
        return False, ("; ".join(failed) if failed else "s.173 not satisfied")
    open_q = r.open_questions[0] if r.open_questions else "not determined"
    return None, open_q


def _add_months(d: date, months: int) -> date:
    """d plus n calendar months. Statutory periods are months, not day counts."""
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
    last = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return date(y, m, min(d.day, last))


def _decide_agm(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.96 — did an AGM happen, and inside the fifteen-month gap.

    The gap limb only. The first-AGM deadline and the Registrar's extension are
    separate limbs of s.96 and are NOT decided here; a company whose gap is fine
    can still have missed the first-AGM deadline, so a pass on this limb is
    reported as a pass on this limb.
    """
    if ev.agm_dates is None:
        return None, "no AGM dates were supplied"
    ds = sorted(ev.agm_dates)
    if not ds:
        # s.96(1) allows six months from the close of the year (nine for the first).
        # Before that deadline passes, no AGM yet is not a breach (founder rule 3).
        # The first AGM has nine months, and with none held yet this may be the first --
        # the same precedence the held-AGM branch below gives first_financial_year_end.
        due = (_add_months(ev.first_financial_year_end, 9) if ev.first_financial_year_end
               else _add_months(ev.financial_year_end, 6) if ev.financial_year_end
               else None)
        if due is not None and ev.read_on is not None and ev.read_on <= due:
            return IN_PROGRESS, (f"no annual general meeting yet, and s.96(1) allows "
                                 f"until {due.isoformat()}; on {ev.read_on.isoformat()} "
                                 f"that is not a breach")
        return False, "no annual general meeting was held"

    # s.96(1) requires an AGM "in each year". Two meetings can sit inside the
    # fifteen-month gap and still skip a calendar year entirely -- 31-12-2023 to
    # 31-01-2025 is 397 days and holds no AGM in 2024 at all. Checking the gap
    # alone reported that as compliant.
    years = {d.year for d in ds}
    span = range(min(years), max(years) + 1)
    missed = [y for y in span if y not in years]
    if missed:
        return False, (f"no annual general meeting was held in "
                       f"{', '.join(str(y) for y in missed)}; s.96(1) requires "
                       f"one in each year")

    # s.96(1) first proviso, verbatim from our corpus: the first AGM "shall be
    # held within a period of nine months from the date of closing of the first
    # financial year", and "in any other case, within a period of six months,
    # from the date of closing of the financial year".
    fy_end = ev.financial_year_end
    first_end = ev.first_financial_year_end
    latest = ds[-1]
    is_first = len(ds) == 1 and first_end is not None

    # Every limb is evaluated before anything is returned. A limb that cannot be
    # decided must not short-circuit one that can: a company whose gap plainly
    # exceeds fifteen months has failed s.96 whether or not we know its
    # financial year end, and an earlier version returned UNDETERMINED there.
    undecided: list[str] = []

    if is_first:
        limit = _add_months(first_end, 9)
        if latest > limit:
            return False, (f"the first annual general meeting was held on "
                           f"{latest}, past the nine-month limit of {limit} "
                           f"from the close of the first financial year")
    elif fy_end is not None:
        limit = _add_months(fy_end, 6)
        if latest > limit:
            return False, (f"the annual general meeting was held on {latest}, "
                           f"past the six-month limit of {limit} from the close "
                           f"of the financial year")
    else:
        undecided.append("the six-month deadline, which runs from the close of "
                         "the financial year and was not supplied")

    if len(ds) < 2:
        note = ("only one AGM date is on record; the fifteen-month gap needs "
                "the previous one as well")
        return None, (f"{note}; also {'; '.join(undecided)}" if undecided else note)
    gap = (ds[-1] - ds[-2]).days
    # s.96(1): "not more than fifteen months shall elapse between the date of
    # one annual general meeting and that of the next". Fifteen months is not a
    # fixed number of days, so this is computed on the calendar, not on 450.
    prev = ds[-2]
    m = prev.month - 1 + 15
    limit_year, limit_month = prev.year + m // 12, m % 12 + 1
    day = min(prev.day, [31, 29 if limit_year % 4 == 0 and
                         (limit_year % 100 != 0 or limit_year % 400 == 0) else 28,
                         31, 30, 31, 30, 31, 31, 30, 31, 30, 31][limit_month - 1])
    limit = date(limit_year, limit_month, day)
    if ds[-1] <= limit:
        passed = (f"gap of {gap} days from {prev} to {ds[-1]}, within the "
                  f"fifteen-month limit of {limit}")
        if undecided:
            return None, f"{passed}; but {'; '.join(undecided)}"
        return True, passed
    return False, (f"gap of {gap} days from {prev} to {ds[-1]} exceeds the "
                   f"fifteen-month limit of {limit}")


# s.149(1)(a), quoted from our corpus of the Act:
#   "a minimum number of three directors in the case of a public company, two
#    directors in the case of a private company, and one director in the case
#    of a One Person Company"
_MINIMUM_DIRECTORS = {"public": 3, "private": 2, "opc": 1}
_MAXIMUM_DIRECTORS = 15          # s.149(1)(b)


def _decide_board_size(p: CompanyProfile, ev: Evidence) -> tuple[bool | None, str]:
    """s.149(1) — enough directors, and not too many without a special resolution.

    Three limbs behaving three different ways, which is why this obligation is
    worth having: the minimum is decidable outright, the maximum is gated by a
    proviso, and the woman-director requirement is delegated to rules we do not
    hold and is therefore never decided here — it is surfaced instead.
    """
    n = p.director_count
    if n is None:
        return None, "the number of directors is not on the profile"

    floor = _MINIMUM_DIRECTORS.get(p.company_class)
    if floor is None:
        return None, f"no statutory minimum is registered for {p.company_class!r}"

    if n < floor:
        return False, (f"{n} director{'s' if n != 1 else ''} against the "
                       f"s.149(1)(a) minimum of {floor} for a "
                       f"{p.company_class} company")

    if n > _MAXIMUM_DIRECTORS:
        sr = ev.special_resolution_for_excess_directors
        if sr is True:
            return True, (f"{n} directors, above the s.149(1)(b) maximum of "
                          f"{_MAXIMUM_DIRECTORS}, permitted by the special "
                          f"resolution recorded (numbers limbs only)")
        if sr is False:
            return False, (f"{n} directors exceeds the s.149(1)(b) maximum of "
                           f"{_MAXIMUM_DIRECTORS} and no special resolution was "
                           f"passed")
        return None, (f"{n} directors is above the s.149(1)(b) maximum of "
                      f"{_MAXIMUM_DIRECTORS}, which the first proviso permits "
                      f"after a special resolution — we were not told whether "
                      f"one was passed")

    return True, (f"{n} directors: at or above the minimum of {floor} and not "
                  f"above the maximum of {_MAXIMUM_DIRECTORS} "
                  f"(numbers limbs only)")


def _decide_aoc4(p: CompanyProfile, ev: Evidence) -> tuple[bool | None, str]:
    """s.137(1) — financial statements filed "within thirty days of the date of
    annual general meeting". Thirty days, not a month: the section says days."""
    if not ev.agm_dates:
        return None, "the thirty days run from the AGM, and no AGM date was given"
    agm = sorted(ev.agm_dates)[-1]
    due = agm + timedelta(days=30)
    if ev.aoc4_filed_on is None:
        return None, (f"the filing was due by {due} (thirty days from the AGM on "
                      f"{agm}); we were not told whether it was filed")
    if ev.aoc4_filed_on <= due:
        return True, (f"filed {ev.aoc4_filed_on}, within thirty days of the AGM "
                      f"on {agm} (due {due})")
    late = (ev.aoc4_filed_on - due).days
    return False, (f"filed {ev.aoc4_filed_on}, {late} day{'s' if late != 1 else ''} "
                   f"after the thirty-day limit of {due}")


def _decide_annual_return(p: CompanyProfile, ev: Evidence) -> tuple[bool | None, str]:
    """s.92(4) — annual return within sixty days of the AGM, "or where no annual
    general meeting is held in any year within sixty days from the date on which
    the annual general meeting should have been held".

    That second limb is the one a company in default most needs and most often
    misses: missing the AGM does not postpone the return, it starts the clock
    from the date the AGM was due. It is only computable when the financial year
    end is known, so it refuses rather than assuming one.
    """
    if ev.agm_dates:
        agm = sorted(ev.agm_dates)[-1]
        due = agm + timedelta(days=60)
        basis = f"sixty days from the AGM on {agm}"
    elif ev.agm_dates is not None and ev.financial_year_end is not None:
        # Told there was none. The clock runs from when it should have been held.
        should = _add_months(ev.financial_year_end, 6)
        due = should + timedelta(days=60)
        basis = (f"no AGM was held, so s.92(4) runs sixty days from {should}, "
                 f"the date it should have been held")
    else:
        return None, ("the sixty days run from the AGM, or from the date one "
                      "should have been held; neither is established")

    if ev.annual_return_filed_on is None:
        return None, f"the annual return was due by {due} ({basis}); we were " \
                     f"not told whether it was filed"
    if ev.annual_return_filed_on <= due:
        return True, f"filed {ev.annual_return_filed_on}, within {basis} (due {due})"
    late = (ev.annual_return_filed_on - due).days
    return False, (f"filed {ev.annual_return_filed_on}, {late} day"
                   f"{'s' if late != 1 else ''} after the limit of {due} ({basis})")


_FY = re.compile(r"\s*(\d{4})\s*[-\u2013\u2014/]\s*(\d{2}|\d{4})\s*")


def _fy_end(fy: str | None) -> date | None:
    """31 March closing an Indian financial year ("2026-27", "2026-2027", "2026/27"), or
    None when the string is not one: the second year must follow the first, and the year
    must be one a date can hold. User text; it never raises."""
    m = _FY.fullmatch(fy or "")
    if not m:
        return None
    first, second = int(m.group(1)), m.group(2)
    nxt = first + 1
    if (int(second) != nxt % 100 if len(second) == 2 else int(second) != nxt) \
            or not 1900 <= first <= 9998:
        return None
    return date(nxt, 3, 31)


def _decide_resident_director(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.149(3), verbatim from our corpus: "Every company shall have at least
    one director who stays in India for a total period of not less than one
    hundred and eighty-two days during the financial year".

    The proviso is not silently dropped: "in case of a newly incorporated
    company the requirement ... shall apply proportionately at the end of the
    financial year in which it is incorporated". A day count against a flat 182
    is the wrong test for a company that did not exist for the whole year, so
    this refuses rather than applying the full-year figure to a part year.
    """
    days = ev.resident_director_days
    if days is None:
        return None, ("no director's days-in-India were supplied; s.149(3) needs "
                      "at least one director present 182 days in the year")
    if ev.incorporated_this_financial_year is True:
        return None, (f"the most-present director was in India {days} days, but "
                      f"this company was incorporated during the financial year, "
                      f"so s.149(3)'s proviso applies the requirement "
                      f"PROPORTIONATELY -- a flat 182-day test would be wrong and "
                      f"the proportionate figure is not computed here")
    if days >= 182:
        return True, (f"a director was resident in India {days} days, at or above "
                      f"the 182-day minimum")
    # Days only accumulate, so a pass mid-year is final; a shortfall is not until the
    # year closes (founder rule 3) -- UNLESS the arithmetic has already settled it.
    fy = ev.residency_financial_year or p.latest_financial_year
    end = _fy_end(fy)
    if end is not None and ev.read_on is not None and ev.read_on < end:
        remaining = (end - ev.read_on).days
        if days + remaining < 182:
            # IN_PROGRESS is for a question the year has not answered yet. This one it
            # HAS: even if the director is in India every remaining day, the total cannot
            # reach 182. Waiting for 31 March to say so tells the reader nothing they
            # could act on, and a row that reads "not decided yet" about a breach that is
            # already certain is the most misleading state this matrix can show.
            return False, (
                f"the most-present director was in India {days} days, and only "
                f"{remaining} days of financial year {fy} remain after "
                f"{ev.read_on.isoformat()} -- so the total CANNOT reach the 182 days "
                f"s.149(3) requires, whatever happens next. The shortfall is already "
                f"certain, not merely likely")
        return IN_PROGRESS, (f"financial year {fy} has not ended on "
                             f"{ev.read_on.isoformat()} (it closes {end.isoformat()}); "
                             f"{days} days so far is not a shortfall of the 182 s.149(3) "
                             f"requires during the year, and {remaining} days remain in "
                             f"which to reach it")
    return False, (f"the most-present director was in India {days} days, short of "
                   f"the 182-day minimum in s.149(3)")


# ── the transaction-control deciders (s.185/186/188) ────────────────────────
# These sections are prohibitions/conditions on TRANSACTIONS, so a company-level
# row cannot say "compliant" from company facts alone. Without the company's
# transactions the honest state is APPLIES_UNDETERMINED naming what to supply;
# with them, the row reflects the worst finding the per-transaction decider
# returns. A clear s.185(1) prohibition is a real breach (False); the rest mostly
# resolve to UNDETERMINED because the sections state a REQUIREMENT (board/member
# resolution, special resolution) whose fulfilment is a further fact.

def _decide_s185(p: CompanyProfile, ev: "Evidence") -> tuple[bool | None, str]:
    if ev.loans_s185 is None:
        return None, ("no loans supplied: give the company's loans, guarantees and "
                      "securities, with the director/relative graph, to assess s.185")
    if ev.entity_graph is None:
        return None, "an entity graph of directors and relatives is needed to assess s.185"
    from checker.s185 import (assess, PROHIBITED, PERMITTED_WITH_CONDITIONS,
                              CANNOT_DETERMINE as CD)
    results = [assess(loan, ev.entity_graph) for loan in ev.loans_s185]
    prohibited = [r for r in results if r.status == PROHIBITED]
    if prohibited:
        return False, (f"{len(prohibited)} loan(s) PROHIBITED under s.185(1) — "
                       f"{prohibited[0].reason}")
    if any(r.status in (PERMITTED_WITH_CONDITIONS, CD) for r in results):
        return None, ("a loan is an interested-person or undetermined case under s.185; "
                      "its special-resolution / principal-business conditions are not established")
    return True, "no supplied loan is caught by the s.185 prohibition"


def _decide_s188(p: CompanyProfile, ev: "Evidence") -> tuple[bool | None, str]:
    if ev.rpts_s188 is None:
        return None, ("no related-party transactions supplied: give the company's "
                      "contracts of the s.188(1) types to assess")
    if ev.entity_graph is None:
        return None, "an entity graph is needed to assess related-party status (s.2(76))"
    from checker.s188 import assess, NOT_CAUGHT, EXEMPT
    results = [assess(t, ev.entity_graph) for t in ev.rpts_s188]
    caught = [r for r in results if r.status not in (NOT_CAUGHT, EXEMPT)]
    if caught:
        return None, (f"{len(caught)} related-party transaction(s) require approval under "
                      f"s.188; whether the board/member resolutions were obtained is not "
                      f"established (and the members' threshold rule is unacquired)")
    return True, "no supplied transaction requires approval under s.188"


def _decide_s186(p: CompanyProfile, ev: "Evidence") -> tuple[bool | None, str]:
    if ev.investments_s186 is None:
        return None, ("no loans/investments supplied: give the company's loans, "
                      "guarantees, securities and acquisitions to test the s.186(2) limit")
    from checker.s186 import assess, WITHIN_LIMIT, EXEMPT, EXCEEDS_NEEDS_SPECIAL_RESOLUTION
    results = [assess(i) for i in ev.investments_s186]
    exceeds = [r for r in results if r.status == EXCEEDS_NEEDS_SPECIAL_RESOLUTION]
    if exceeds:
        return None, ("an investment exceeds the s.186(2) limit; a prior special "
                      "resolution is required and its passing is not established")
    if any(r.status not in (WITHIN_LIMIT, EXEMPT) for r in results):
        return None, "a balance-sheet figure is unknown, so the s.186(2) ceiling is not testable"
    return True, "all supplied loans/investments are within the s.186(2) limit"


def _decide_s180(p: CompanyProfile, ev: "Evidence") -> tuple[bool | None, str]:
    """s.180(1)(c): the Board may borrow past the capital+reserves+premium
    aggregate only with a special resolution.

    An excess is never NOT_SATISFIED on its own: exceeding the limit is lawful
    if the members passed the special resolution, and whether they did is not
    something this system can see. So an excess is UNDETERMINED with the reason
    named, which is the same discipline s.186 uses for its ceiling.
    """
    if ev.borrowings_s180 is None:
        return None, ("no borrowings supplied: give the company's proposed and existing "
                      "borrowings, with paid-up capital, free reserves and securities "
                      "premium, to test the s.180(1)(c) limit")
    from checker.s180 import (assess, WITHIN_BORROWING_LIMIT, EXEMPT,
                              EXCEEDS_NEEDS_SPECIAL_RESOLUTION)
    results = [assess(b) for b in ev.borrowings_s180]
    exceeds = [r for r in results if r.status == EXCEEDS_NEEDS_SPECIAL_RESOLUTION]
    if exceeds:
        return None, ("a borrowing exceeds the s.180(1)(c) aggregate of paid-up capital, "
                      "free reserves and securities premium; a special resolution is "
                      "required and its passing is not established")
    if any(r.status not in (WITHIN_BORROWING_LIMIT, EXEMPT) for r in results):
        return None, ("a borrowing or balance-sheet figure is unknown, so the "
                      "s.180(1)(c) limit is not testable")
    return True, "all supplied borrowings are within the s.180(1)(c) limit"


def _decide_s184(p: CompanyProfile, ev: "Evidence") -> tuple[bool | None, str]:
    """s.184(2): an interested director must disclose and abstain.

    An interested contract is UNDETERMINED, never NOT_SATISFIED: the duty is
    discharged BY disclosing, and whether the disclosure was made at the Board
    meeting is a minute-book fact this system does not hold.
    """
    if ev.director_contracts_s184 is None:
        return None, ("no director contracts supplied: give the (director, counterparty) "
                      "pairs for the company's contracts, with the entity graph, to "
                      "assess s.184(2)")
    if ev.entity_graph is None:
        return None, "an entity graph is needed to assess a director's interest (s.184)"
    from checker.s184 import assess, NOT_INTERESTED
    results = [assess(d, c, ev.entity_graph) for d, c in ev.director_contracts_s184]
    caught = [r for r in results if r.status != NOT_INTERESTED]
    if caught:
        return None, (f"{len(caught)} contract(s) engage a director's interest under "
                      f"s.184(2); whether the interest was disclosed at the Board meeting "
                      f"and the director abstained is not established")
    return True, "no supplied contract engages a director's interest under s.184(2)"


# ── expansion batch 2 deciders ────────────────────────────────────────────

def _decide_s164_disq(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.164(2)(a): directors of a company that hasn't filed annual returns for
    any continuous period of three financial years are disqualified."""
    if ev.annual_return_filed_fys is None:
        return None, ("no information on which financial years have annual returns filed; "
                      "s.164(2)(a) disqualifies directors after three continuous years of "
                      "non-filing by the company")
    fy = p.latest_financial_year
    if not fy:
        return None, "the latest financial year is needed to identify the relevant 3-year window"
    end = _fy_end(fy)
    if end is None:
        return None, f"cannot parse financial year {fy!r}"
    filed = set(ev.annual_return_filed_fys)
    fys: list[str] = []
    yr = end.year
    for i in range(5):
        label = f"{yr - 1 - i}-{(yr - i) % 100:02d}"
        fys.append(label)
    fys.reverse()
    streak = 0
    max_streak = 0
    streak_start = 0
    best_start = 0
    for idx, f in enumerate(fys):
        if f not in filed:
            if streak == 0:
                streak_start = idx
            streak += 1
            if streak > max_streak:
                max_streak = streak
                best_start = streak_start
        else:
            streak = 0
    if max_streak >= 3:
        gap_fys = fys[best_start:best_start + max_streak]
        return False, (f"annual returns not filed for {max_streak} continuous financial "
                       f"years ({', '.join(gap_fys[:4])}); s.164(2)(a) disqualifies every "
                       f"person from being appointed as a director of any company")
    return True, (f"no continuous period of three financial years without annual returns "
                  f"in the last five years ({', '.join(fys)})")


def _decide_s139_auditor(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.139(6): the first auditor shall be appointed by the Board within thirty
    days from the date of registration of the company."""
    if ev.first_auditor_appointed_on is None:
        return None, ("no first-auditor appointment date supplied; s.139(6) requires "
                      "the Board to appoint within thirty days of incorporation")
    if p.incorporation_date is None:
        return None, "incorporation date is needed to compute the s.139(6) deadline"
    due = p.incorporation_date + timedelta(days=30)
    if ev.first_auditor_appointed_on <= due:
        return True, (f"first auditor appointed {ev.first_auditor_appointed_on}, within "
                      f"thirty days of incorporation on {p.incorporation_date} (due {due})")
    late = (ev.first_auditor_appointed_on - due).days
    return False, (f"first auditor appointed {ev.first_auditor_appointed_on}, {late} day"
                   f"{'s' if late != 1 else ''} after the thirty-day limit of {due} "
                   f"from incorporation on {p.incorporation_date}")


def _decide_s117_special_res(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.117(1): a copy of every special resolution shall be filed with the
    Registrar within thirty days of the passing thereof."""
    if ev.special_resolutions_s117 is None:
        return None, ("no special resolutions supplied; s.117(1) requires filing within "
                      "thirty days of passing")
    if not ev.special_resolutions_s117:
        return True, "no special resolutions were passed (told)"
    late: list[str] = []
    for passed_on, filed_on in ev.special_resolutions_s117:
        due = passed_on + timedelta(days=30)
        if filed_on is None:
            late.append(f"passed {passed_on}: not filed (due {due})")
        elif filed_on > due:
            days = (filed_on - due).days
            late.append(f"passed {passed_on}: filed {filed_on}, {days} day"
                        f"{'s' if days != 1 else ''} late")
    if late:
        return False, (f"{len(late)} of {len(ev.special_resolutions_s117)} special "
                       f"resolution(s) not filed within thirty days; {late[0]}")
    return True, (f"all {len(ev.special_resolutions_s117)} special resolution(s) filed "
                  f"within thirty days")


def _decide_s136_circulate(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.136(1): financial statements shall be sent to every member not less than
    twenty-one days before the date of the annual general meeting."""
    if ev.financials_sent_on is None:
        return None, ("no date supplied for when financial statements were sent to members; "
                      "s.136(1) requires not less than twenty-one days before the AGM")
    if ev.agm_dates is None or not ev.agm_dates:
        return None, ("the AGM date is needed to compute the s.136(1) deadline; "
                      "statements must be sent not less than twenty-one days before it")
    agm = sorted(ev.agm_dates)[-1]
    gap = (agm - ev.financials_sent_on).days
    if gap >= 21:
        return True, (f"financial statements sent {ev.financials_sent_on}, {gap} days before "
                      f"the AGM on {agm} (minimum twenty-one)")
    return False, (f"financial statements sent {ev.financials_sent_on}, only {gap} day"
                   f"{'s' if gap != 1 else ''} before the AGM on {agm}; s.136(1) requires "
                   f"not less than twenty-one")


def _decide_s77_charge(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.77(1): every company creating a charge shall register the particulars
    with the Registrar within thirty days."""
    if ev.charges_s77 is None:
        return None, ("no charges supplied; s.77(1) requires registration within thirty "
                      "days of creation")
    if not ev.charges_s77:
        return True, "no charges were created (told)"
    late: list[str] = []
    for created_on, registered_on in ev.charges_s77:
        due = created_on + timedelta(days=30)
        if registered_on is None:
            late.append(f"created {created_on}: not registered (due {due})")
        elif registered_on > due:
            days = (registered_on - due).days
            late.append(f"created {created_on}: registered {registered_on}, {days} day"
                        f"{'s' if days != 1 else ''} late")
    if late:
        return False, (f"{len(late)} of {len(ev.charges_s77)} charge(s) not registered "
                       f"within thirty days; {late[0]}")
    return True, f"all {len(ev.charges_s77)} charge(s) registered within thirty days"


def _decide_s12_reg_office(p: CompanyProfile, ev: Evidence) -> tuple[bool | str | None, str]:
    """s.12(3)(a): on and from the thirtieth day after its incorporation, a
    company shall have a registered office."""
    if ev.registered_office_from is None:
        return None, ("no date supplied for when the registered office was established; "
                      "s.12(3) requires one from the thirtieth day after incorporation")
    if p.incorporation_date is None:
        return None, "incorporation date is needed to compute the s.12(3) deadline"
    due = p.incorporation_date + timedelta(days=30)
    if ev.registered_office_from <= due:
        return True, (f"registered office established {ev.registered_office_from}, within "
                      f"thirty days of incorporation on {p.incorporation_date} (due {due})")
    late = (ev.registered_office_from - due).days
    return False, (f"registered office established {ev.registered_office_from}, {late} day"
                   f"{'s' if late != 1 else ''} after the thirty-day deadline of {due} "
                   f"from incorporation on {p.incorporation_date}")


REGISTER: tuple[Obligation, ...] = (
    Obligation(
        "CA13-S96-AGM",
        "Hold an annual general meeting, and within the statutory gap",
        "Companies Act 2013, s.96(1)",
        _agm_applies,
        evidence_needed=("date of the last AGM", "date of this AGM",
                         "date of closing of the financial year",
                         "date of closing of the first financial year, for a "
                         "company holding its first AGM"),
        note="the first AGM has its own deadline; the gap between successive "
             "AGMs and the Registrar's extension are separate limbs",
        decided_by=_decide_agm,
        limbs_not_decided=(
            "any extension of up to three months granted by the Registrar under "
            "the third proviso, which we cannot see",)),
    Obligation(
        "CA13-S173-BOARD",
        "Hold the minimum number of board meetings, correctly spaced",
        "Companies Act 2013, s.173(1)",
        _not_opc_single_director,
        evidence_needed=("dates of every board meeting in the year",),
        note="the s.173(5) relaxed regime turns on small-company status, so "
             "this row can be blocked by an unacquired Rule",
        decided_by=_decide_board),
    Obligation(
        "CA13-S149-BOARD-SIZE",
        "Have enough directors, and not more than the maximum",
        "Companies Act 2013, s.149(1)",
        _every_company,
        evidence_needed=("number of directors",
                         "whether a special resolution was passed, if there "
                         "are more than fifteen"),
        note="the numbers limbs only. The second proviso requires at least one "
             "woman director for prescribed classes, and that prescription is "
             "delegated legislation this system does not hold, so it is "
             "surfaced and never decided here",
        decided_by=_decide_board_size,
        limbs_not_decided=(
            "whether a woman director is required, which the second proviso "
            "delegates to rules this system does not hold",)),
    Obligation(
        "CA13-S149-3-RESIDENT",
        "Have at least one director resident in India for 182 days",
        "Companies Act 2013, s.149(3)",
        _every_company,
        evidence_needed=("days in India this financial year of the most-present "
                         "director",
                         "whether the company was incorporated during this "
                         "financial year"),
        note="a flat 182-day test, except for a company incorporated during the "
             "year, where the proviso applies it proportionately -- which this "
             "row surfaces rather than computes",
        decided_by=_decide_resident_director),
    Obligation(
        "CA13-S137-AOC4",
        "File the financial statements with the Registrar in time",
        "Companies Act 2013, s.137(1)",
        _every_company,
        evidence_needed=("date of the annual general meeting",
                         "date the financial statements were filed"),
        note="thirty days, counted in days rather than months because the "
             "section says days; the additional-fee regime for a late filing is "
             "a separate consequence this row does not compute",
        decided_by=_decide_aoc4),
    Obligation(
        "CA13-S92-RETURN",
        "File the annual return with the Registrar in time",
        "Companies Act 2013, s.92(4)",
        _every_company,
        evidence_needed=("date of the annual general meeting, or the date one "
                         "should have been held",
                         "date the annual return was filed"),
        note="missing the AGM does not postpone the return: where none is held, "
             "the sixty days run from the date it should have been held",
        decided_by=_decide_annual_return),
    Obligation(
        "CA13-S135-CSR",
        "Check the CSR financial thresholds for the preceding year",
        "Companies Act 2013, s.135(1)",
        _csr_applies,
        evidence_needed=("net worth, turnover or net profit for the immediately "
                         "preceding financial year",
                         "number of directors, and whether one is independent"),
        note="Use standalone figures and statutory net profit. Check s.135(9), applicable rules and unspent amounts separately.",
        limbs_not_decided=(
            "whether the CSR committee was in fact constituted",
            "its composition, including the independent-director requirement",
            "the s.135(5) spend of two per cent of average net profits")),
    Obligation(
        "CA13-S2-85-SMALL",
        "Establish whether the company is a small company",
        "Companies Act 2013, s.2(85)",
        _small_company,
        evidence_needed=("paid-up share capital", "turnover for the "
                         "immediately preceding financial year",
                         "holding or subsidiary status"),
        note="a classification, not a duty — but it gates the regime of "
             "several duties, so it earns a row"),
    Obligation(
        "CA13-S185-LOANS-DIRECTORS",
        "Ensure no loan/guarantee/security is given to a director or connected person",
        "Companies Act 2013, s.185",
        _every_company,
        evidence_needed=("the company's loans, guarantees and securities, and the "
                         "director/relative/partner graph, to assess against s.185",),
        decided_by=_decide_s185,
        note="a transaction prohibition, not a periodic duty: it binds every "
             "company but can only be tested against the company's actual loans"),
    Obligation(
        "CA13-S186-LOAN-INVESTMENT",
        "Keep loans/investments within the s.186(2) limit, or authorise the excess",
        "Companies Act 2013, s.186",
        _every_company,
        evidence_needed=("the company's loans, guarantees, securities and acquisitions, "
                         "with paid-up capital, free reserves and securities premium",),
        decided_by=_decide_s186,
        limbs_not_decided=(
            "s.186(1): investment through not more than two layers of investment companies",
            "s.186(5): the Board resolution with all directors present",
            "whether any required special resolution was in fact passed")),
    Obligation(
        "CA13-S188-RPT",
        "Obtain the required approvals for related-party transactions",
        "Companies Act 2013, s.188",
        _every_company,
        evidence_needed=("the company's contracts of the s.188(1) types with related "
                         "parties, and the s.2(76) relationship graph",),
        decided_by=_decide_s188,
        limbs_not_decided=(
            "the prescribed members'-approval threshold (delegated rule, S-188-RULES)",
            "whether the required Board / members' resolutions were in fact obtained")),
    Obligation(
        "CA13-S177-AUDIT-CTTE",
        "Constitute an Audit Committee, if required",
        "Companies Act 2013, s.177",
        _audit_committee,
        evidence_needed=("listing status; and, for the prescribed class, Rule 6 of "
                         "the Board Powers Rules (paid-up capital / turnover / "
                         "outstanding-loan thresholds), which must be reviewed",),
        note="a listed public company is caught by the Act itself; the class for "
             "others is a delegated rule this system has not reviewed",
        limbs_not_decided=(
            "whether the committee was in fact constituted",
            "its composition — minimum three directors, independent-director "
            "majority (s.177(2))")),
    Obligation(
        "CA13-S203-KMP",
        "Appoint whole-time key managerial personnel, if in the prescribed class",
        "Companies Act 2013, s.203",
        _kmp,
        evidence_needed=("the Companies (Appointment and Remuneration of Managerial "
                         "Personnel) Rules, 2014 (the prescribed KMP class), which "
                         "this system does not hold",),
        note="s.203 has no Act-stated trigger — the class is entirely prescribed, "
             "so applicability refuses until that rule is acquired and reviewed"),
    Obligation(
        "CA13-S180-BORROWING-LIMIT",
        "Keep borrowings within the s.180(1)(c) limit, or authorise the excess",
        "Companies Act 2013, s.180(1)(c)",
        _every_company,
        evidence_needed=("the company's proposed and existing borrowings, with paid-up "
                         "share capital, free reserves and securities premium",),
        decided_by=_decide_s180,
        note="a Board-power restriction, not a periodic duty: it binds every company "
             "but can only be tested against the company's actual borrowings",
        limbs_not_decided=(
            "s.180(1)(a): sale/lease/disposal of the whole or substantially the whole "
            "of an undertaking",
            "s.180(1)(b): investment of compensation received on a merger or amalgamation",
            "s.180(1)(d): remission or giving of time for a debt due by a director",
            "whether any required special resolution was in fact passed")),
    Obligation(
        "CA13-S184-DIRECTOR-INTEREST",
        "Ensure an interested director discloses and abstains",
        "Companies Act 2013, s.184",
        _every_company,
        evidence_needed=("the (director, counterparty) pairs for the company's contracts, "
                         "with the s.184 interest graph",),
        decided_by=_decide_s184,
        note="the duty is discharged BY disclosure, so an interested contract is a "
             "question to answer from the minute book, not a defect on its face",
        limbs_not_decided=(
            "whether the disclosure was in fact made at the Board meeting (s.184(2))",
            "whether the interested director in fact abstained from participating",
            "s.184(1): the annual general disclosure of interest in Form MBP-1")),

    # ── expansion batch 2 ─────────────────────────────────────────────────
    Obligation(
        "CA13-S164-2A-DISQ",
        "Avoid director disqualification by filing annual returns every year",
        "Companies Act 2013, s.164(2)(a)",
        _every_company,
        evidence_needed=("the financial years for which annual returns have been filed",),
        note="the company-level check: has THIS company's non-filing put its directors "
             "at risk of disqualification under s.164(2)(a)?",
        decided_by=_decide_s164_disq,
        limbs_not_decided=(
            "filing of financial statements (s.164(2)(a) triggers on annual returns OR "
            "financial statements; only annual returns are checked here)",)),
    Obligation(
        "CA13-S139-AUDITOR",
        "Appoint the first auditor within thirty days of incorporation",
        "Companies Act 2013, s.139(6)",
        _every_company,
        evidence_needed=("date the first auditor was appointed by the Board",),
        decided_by=_decide_s139_auditor,
        limbs_not_decided=(
            "s.139(1): appointment of auditor at the AGM for a five-year term",
            "s.139(2): rotation of auditor for prescribed classes of companies")),
    Obligation(
        "CA13-S117-SPECIAL-RES",
        "File every special resolution with the Registrar within thirty days",
        "Companies Act 2013, s.117(1)",
        _every_company,
        evidence_needed=("date each special resolution was passed",
                         "date each was filed with the Registrar"),
        decided_by=_decide_s117_special_res),
    Obligation(
        "CA13-S136-CIRCULATE-FS",
        "Send financial statements to members at least twenty-one days before the AGM",
        "Companies Act 2013, s.136(1)",
        _every_company,
        evidence_needed=("date the financial statements were sent to members",
                         "date of the annual general meeting"),
        decided_by=_decide_s136_circulate),
    Obligation(
        "CA13-S77-CHARGE-REG",
        "Register every charge with the Registrar within thirty days of creation",
        "Companies Act 2013, s.77(1)",
        _every_company,
        evidence_needed=("date each charge was created",
                         "date each was registered with the Registrar"),
        decided_by=_decide_s77_charge),
    Obligation(
        "CA13-S12-REG-OFFICE",
        "Have a registered office from the thirtieth day after incorporation",
        "Companies Act 2013, s.12(3)(a)",
        _every_company,
        evidence_needed=("date the registered office was established",),
        decided_by=_decide_s12_reg_office),
)


def build(profile: CompanyProfile,
          register: tuple[Obligation, ...] = REGISTER,
          evidence: Evidence | None = None) -> list[Row]:
    """The matrix for one company. Generated from facts, not from documents.

    `evidence` is what the user says happened. Without it every applicable row
    is APPLIES_UNDETERMINED, which is the honest answer: the register knows the
    duty attaches and nothing about whether it was met.
    """
    ev = evidence or Evidence()
    if ev.read_on is None and profile.as_of is not None:
        ev = replace(ev, read_on=profile.as_of)
    # A-014 second-check(b): a financial year that has not ended cannot be assessed.
    _ceiling = ev.read_on or date.today()
    if ev.financial_year_end is not None and ev.financial_year_end > _ceiling:
        raise ValueError(
            f"financial_year_end {ev.financial_year_end} is after the read date "
            f"{_ceiling}: a year that has not closed cannot be assessed")
    rows: list[Row] = []
    for ob in register:
        verdict, basis = ob.applies_when(profile)

        if verdict is Result.DOES_NOT_APPLY:
            rows.append(Row(ob.obligation_id, ob.duty, ob.provision,
                            DOES_NOT_APPLY, basis))
            continue

        if verdict is Result.INSUFFICIENT_DATA:
            import re as _re
            # The blocker is whichever acquisition task the basis itself names.
            # This was pinned to S-002, which stopped being the answer the moment
            # G.S.R. 880(E) superseded 700(E): the row went on reporting a task
            # that was already complete, sending a reader to acquire an instrument
            # we already hold. A blocker tag that names the wrong task is worse
            # than none -- it looks actionable and wastes the action.
            _m = _re.search(r"S-\d{3}(?:-RULES)?", basis)
            blocked = _m.group(0) if _m else ""
            # What THIS obligation needs to be decided -- its own evidence_needed
            # -- not every unknown field on the profile. Dumping all unknowns
            # buried the one fact that mattered under a dozen that did not, which
            # in a diligence pack is noise where a reader needs a checklist.
            need = ob.evidence_needed or tuple(profile.unknowns())
            rows.append(Row(ob.obligation_id, ob.duty, ob.provision,
                            CANNOT_DETERMINE, basis,
                            missing_facts=need,
                            blocked_by=blocked))
            continue

        # The duty attaches. Whether it is MET is a separate question, answered
        # only by evidence the user supplied. A decider returning None does NOT
        # mean satisfied — it means the evidence did not settle it, and that
        # distinction is the whole failure mode this product exists to avoid.
        met, why = (ob.decided_by(profile, ev) if ob.decided_by
                    else (None, "no decision procedure is registered for this duty"))

        if met == IN_PROGRESS:
            # Neither a pass nor a shortfall, and not a data gap either: nothing is missing
            # that the user could supply. The period simply has not ended.
            rows.append(Row(ob.obligation_id, ob.duty, ob.provision,
                            APPLIES_UNDETERMINED, f"IN PROGRESS: {basis}. {why}",
                            period=IN_PROGRESS))
        elif met is True and ob.limbs_not_decided:
            # Everything we CAN check passed. That is not the same as compliance,
            # and the row must not say it is.
            rows.append(Row(ob.obligation_id, ob.duty, ob.provision,
                            APPLIES_UNDETERMINED,
                            f"{basis}. {why} — but this system does not decide "
                            f"{'; '.join(ob.limbs_not_decided)}, so compliance "
                            f"with the whole provision is not established",
                            missing_facts=ob.limbs_not_decided,
                            evidence=(why,)))
        elif met is True:
            rows.append(Row(ob.obligation_id, ob.duty, ob.provision,
                            APPLIES_SATISFIED, f"{basis}. {why}",
                            evidence=(why,)))
        elif met is False:
            rows.append(Row(ob.obligation_id, ob.duty, ob.provision,
                            APPLIES_NOT_SATISFIED, f"{basis}. {why}",
                            evidence=(why,)))
        else:
            rows.append(Row(ob.obligation_id, ob.duty, ob.provision,
                            APPLIES_UNDETERMINED,
                            f"{basis}; {why}",
                            missing_facts=ob.evidence_needed))
    return rows


def render(profile: CompanyProfile, rows: list[Row]) -> str:
    L = ["=" * 74,
         "COMPLIANCE MATRIX — generated from company facts, not from documents",
         "=" * 74,
         f"  company class : {profile.company_class}",
         f"  as of         : {profile.as_of}",
         f"  financial year: {profile.latest_financial_year or 'not set'}",
         ""]
    for r in rows:
        flag = "!" if r.needs_attention else " "
        L.append(f" {flag} {r.obligation_id}")
        L.append(f"     duty      : {r.duty}")
        L.append(f"     provision : {r.provision}")
        L.append(f"     state     : {r.state}")
        L.append(f"     basis     : {r.basis[:150]}")
        if r.missing_facts:
            L.append(f"     needs     : {', '.join(r.missing_facts[:4])}")
        if r.blocked_by:
            L.append(f"     BLOCKED   : {r.blocked_by}")
        L.append("")
    n = sum(1 for r in rows if r.needs_attention)
    L += [f"  {n} of {len(rows)} rows need attention.",
          "  No row claims compliance. Establishing that a duty was MET needs",
          "  the documents, and that is the workflow, not the register.",
          "=" * 74]
    return "\n".join(L)


def _test() -> None:
    ok = fail = 0

    def check(cond: bool, label: str) -> None:
        nonlocal ok, fail
        if cond:
            ok += 1
            print(f"  [PASS] {label}")
        else:
            fail += 1
            print(f"  [FAIL] {label}")

    print("obligations")
    from checker.company_profile import Figure, Money

    common = dict(incorporation_date=date(2019, 6, 1), as_of=date(2026, 8, 31),
                  latest_financial_year="2024-25", is_holding_company=False,
                  is_subsidiary_company=False, is_section_8=False,
                  governed_by_special_act=False)

    # A company that has uploaded nothing still gets a full matrix. This is the
    # inversion: rows come from the law, not from a corpus.
    bare = CompanyProfile(company_class="private", **common)
    rows = build(bare)
    check(len(rows) == len(REGISTER),
          f"a company with no documents still gets every row ({len(rows)})")
    check(all(r.provision for r in rows), "every row carries its provision")
    check(all(r.state in ROW_STATES for r in rows), "every row state is known")
    check(all(r.basis for r in rows), "every row says why")

    # DOES_NOT_APPLY and CANNOT_DETERMINE must never collapse into each other.
    opc = CompanyProfile(company_class="opc", director_count=1, **common)
    agm = [r for r in build(opc) if r.obligation_id == "CA13-S96-AGM"][0]
    check(agm.state == DOES_NOT_APPLY,
          f"an OPC is definitively outside s.96 ({agm.state})")
    check(not agm.needs_attention, "...and a definitive exclusion needs no attention")

    board = [r for r in build(opc) if r.obligation_id == "CA13-S173-BOARD"][0]
    check(board.state == DOES_NOT_APPLY,
          f"a single-director OPC is outside s.173 ({board.state})")

    opc_unknown = CompanyProfile(company_class="opc", **common)   # no director count
    b2 = [r for r in build(opc_unknown) if r.obligation_id == "CA13-S173-BOARD"][0]
    check(b2.state == CANNOT_DETERMINE,
          f"an OPC with unknown director count cannot be decided ({b2.state})")
    check(b2.needs_attention, "...and that row needs attention")
    check(b2.state != DOES_NOT_APPLY,
          "'cannot tell if it applies' never becomes 'does not apply'")

    # A blocked source must be named on the row, not hidden in a basis string.
    # Forced unacquired via the stub so this does not depend on the live 700(E)
    # attestation state (once attested, this row resolves instead of blocking).
    import scripts.register_gsr700e as _reg
    from checker.prescribed_thresholds import all_acquired as _all_acquired
    from checker.prescribed_thresholds import none_acquired as _none_acquired
    priv = CompanyProfile(company_class="private",
                          paid_up_capital=Figure(Money.crore(2), "2024-25"),
                          turnover=Figure(Money.crore(30), "2024-25"), **common)
    with _none_acquired():
        small = [r for r in build(priv) if r.obligation_id == "CA13-S2-85-SMALL"][0]
        check(small.state == CANNOT_DETERMINE,
              f"small-company status refuses while the Rule is unacquired ({small.state})")
        check(small.blocked_by == "S-003",
              f"...and names the task actually blocking it — S-003, the instrument "
              f"governing this date, not the one it superseded ({small.blocked_by!r})")
        check(small.blocked_by in small.basis,
              "...and that task is named in the row's own basis, so the tag cannot "
              "drift from the evidence behind it")
    # ...and resolves once the Rule is attested.
    with _all_acquired():
        small_ok = [r for r in build(priv) if r.obligation_id == "CA13-S2-85-SMALL"][0]
        check(small_ok.state != CANNOT_DETERMINE,
              f"small-company status resolves once 700(E) is attested ({small_ok.state})")

    # A public company resolves without any threshold.
    pub = CompanyProfile(company_class="public", **common)
    s2 = [r for r in build(pub) if r.obligation_id == "CA13-S2-85-SMALL"][0]
    check(s2.state == DOES_NOT_APPLY,
          f"a public company is definitively not small ({s2.state})")
    check(not s2.blocked_by, "...and is not blocked on the unacquired Rule")

    # NO row may claim compliance without a factual basis. Note the shape of
    # this: some duties ARE decidable from the profile alone -- s.149(1) asks
    # how many directors there are, which is what the company IS rather than
    # something that happened -- so the invariant is not "no Evidence object"
    # but "no facts". A profile carrying none of the relevant facts must
    # produce no pass anywhere.
    factless = (bare, priv, pub)          # no director_count, no evidence
    for prof in factless:
        for r in build(prof):
            if r.state == APPLIES_SATISFIED:
                check(False, f"{r.obligation_id} claimed compliance with no facts")
                break
    else:
        check(True, "no row claims compliance when the facts are absent")

    # ...and where the facts ARE present, a pass is legitimate and must carry
    # what settled it.
    opc_row = [r for r in build(opc) if r.obligation_id == "CA13-S149-BOARD-SIZE"][0]
    check(opc_row.evidence and "1 director" in opc_row.evidence[0],
          f"one director meets the OPC minimum ({opc_row.evidence})")
    check(opc_row.state == APPLIES_UNDETERMINED,
          f"...but the row is not SATISFIED, because the woman-director limb is "
          f"delegated to rules we do not hold ({opc_row.state})")

    # An applicable duty must say what evidence would settle it.
    appl = [r for r in build(pub) if r.state == APPLIES_UNDETERMINED]
    check(bool(appl), "some duties do attach to a public company")
    check(all(r.missing_facts for r in appl),
          "every undetermined duty names the evidence that would settle it")

    # ── evidence resolves rows, and only when it actually settles them ──────
    LIMITS_OK = dict(company_class="public", **common)

    # s.96: two AGMs inside fifteen months.
    ev_ok = Evidence(agm_dates=(date(2024, 8, 20), date(2025, 9, 15)))
    agm_row = [r for r in build(CompanyProfile(**LIMITS_OK), evidence=ev_ok)
               if r.obligation_id == "CA13-S96-AGM"][0]
    check("within the fifteen-month limit" in agm_row.basis,
          "an AGM inside the gap passes that limb")
    check(agm_row.state == APPLIES_UNDETERMINED,
          f"...and the row stays undetermined, because the six-month and "
          f"first-AGM deadlines are not decided ({agm_row.state})")

    # Sixteen months apart — over the limit.
    ev_late = Evidence(agm_dates=(date(2024, 8, 20), date(2025, 12, 30)))
    late = [r for r in build(CompanyProfile(**LIMITS_OK), evidence=ev_late)
            if r.obligation_id == "CA13-S96-AGM"][0]
    check(late.state == APPLIES_NOT_SATISFIED,
          f"a gap beyond fifteen months fails ({late.state})")
    check("exceeds" in late.basis, "...and the basis says by reference to what")

    # One AGM alone cannot settle a GAP. It must not read as a pass.
    ev_one = Evidence(agm_dates=(date(2025, 9, 15),))
    one = [r for r in build(CompanyProfile(**LIMITS_OK), evidence=ev_one)
           if r.obligation_id == "CA13-S96-AGM"][0]
    check(one.state == APPLIES_UNDETERMINED,
          f"a single AGM date cannot settle the gap ({one.state})")

    # Told there were none is a FINDING; not told is not.
    none_held = [r for r in build(CompanyProfile(**LIMITS_OK),
                                  evidence=Evidence(agm_dates=()))
                 if r.obligation_id == "CA13-S96-AGM"][0]
    check(none_held.state == APPLIES_NOT_SATISFIED,
          f"'no AGM was held' is a finding, not an unknown ({none_held.state})")
    silent = [r for r in build(CompanyProfile(**LIMITS_OK))
              if r.obligation_id == "CA13-S96-AGM"][0]
    check(silent.state == APPLIES_UNDETERMINED,
          "...while saying nothing stays undetermined")
    check(none_held.state != silent.state,
          "an empty answer and no answer are different rows")

    # s.173: four well-spaced meetings on a public company.
    ev_board = Evidence(board_meetings=(date(2025, 2, 10), date(2025, 6, 5),
                                        date(2025, 9, 30), date(2025, 12, 20)),
                        calendar_year=2025)
    b = [r for r in build(CompanyProfile(**LIMITS_OK), evidence=ev_board)
         if r.obligation_id == "CA13-S173-BOARD"][0]
    check(b.state in (APPLIES_SATISFIED, APPLIES_UNDETERMINED),
          f"four spaced meetings resolve or abstain, never fail ({b.state})")

    three = Evidence(board_meetings=(date(2025, 3, 1), date(2025, 7, 20),
                                     date(2025, 11, 15)), calendar_year=2025)
    b2 = [r for r in build(CompanyProfile(**LIMITS_OK), evidence=three)
          if r.obligation_id == "CA13-S173-BOARD"][0]
    check(b2.state == APPLIES_NOT_SATISFIED,
          f"three meetings fail the s.173(1) floor ({b2.state})")

    # Dates without the year they belong to cannot be assessed.
    noyear = Evidence(board_meetings=(date(2025, 3, 1),))
    b3 = [r for r in build(CompanyProfile(**LIMITS_OK), evidence=noyear)
          if r.obligation_id == "CA13-S173-BOARD"][0]
    check(b3.state == APPLIES_UNDETERMINED,
          f"meeting dates without their year are not assessed ({b3.state})")

    # A private company whose regime is blocked must NOT be assessed on the
    # stricter standard — that would impose a duty it may not owe.
    priv_ev = CompanyProfile(company_class="private",
                             paid_up_capital=Figure(Money.crore(2), "2024-25"),
                             turnover=Figure(Money.crore(30), "2024-25"), **common)
    with _none_acquired():
        b4 = [r for r in build(priv_ev, evidence=three)
              if r.obligation_id == "CA13-S173-BOARD"][0]
        check(b4.state == APPLIES_UNDETERMINED,
              f"a blocked regime declines rather than applying the stricter one "
              f"({b4.state})")
        check("small-company status" in b4.basis,
              "...and says the regime is what is missing")

    # THE GATE: an EVENT duty may never pass without evidence of the event.
    # s.149 is excluded deliberately — it is decided from company composition,
    # not from an event — and excluding it is recorded here rather than left
    # implicit, so nobody later widens the exclusion by accident.
    EVENT_DUTIES = {"CA13-S96-AGM", "CA13-S173-BOARD"}
    for prof in (bare, priv, pub, opc, CompanyProfile(**LIMITS_OK)):
        for r in build(prof):
            if r.obligation_id in EVENT_DUTIES and r.state == APPLIES_SATISFIED:
                check(False, f"{r.obligation_id} passed with no evidence at all")
                break
    else:
        check(True, "no event duty reaches APPLIES_SATISFIED without evidence")

    # A satisfied row must carry the evidence it rested on.
    filed = [r for r in build(
        CompanyProfile(company_class="public", **common),
        evidence=Evidence(agm_dates=(date(2025, 9, 15),),
                          aoc4_filed_on=date(2025, 10, 10)))
        if r.obligation_id == "CA13-S137-AOC4"][0]
    check(filed.state == APPLIES_SATISFIED and filed.evidence and filed.evidence[0],
          f"a satisfied row carries the evidence that settled it ({filed.evidence})")

    # ── a partial pass may never render as a full pass ──────────────────────
    # Found by adversarial review: AGMs on 2023-12-31 and 2025-01-31 are 397
    # days apart, inside the fifteen-month gap, and the company held NO AGM in
    # 2024 at all. The gap limb alone reported that as satisfied, under a green
    # badge, with the caveat in body text.
    skipped = [r for r in build(CompanyProfile(company_class="private", **common),
                                evidence=Evidence(agm_dates=(date(2023, 12, 31),
                                                             date(2025, 1, 31))))
               if r.obligation_id == "CA13-S96-AGM"][0]
    check(skipped.state == APPLIES_NOT_SATISFIED,
          f"a year with no AGM fails even inside the gap ({skipped.state})")
    check("2024" in skipped.basis and "each year" in skipped.basis,
          "...naming the year missed and the limb it breached")

    # And a clean gap is still not a full pass, because limbs remain undecided.
    clean = [r for r in build(CompanyProfile(company_class="private", **common),
                              evidence=Evidence(agm_dates=(date(2024, 8, 20),
                                                           date(2025, 9, 15))))
             if r.obligation_id == "CA13-S96-AGM"][0]
    check(clean.state == APPLIES_UNDETERMINED,
          f"a clean gap is not compliance with the whole provision ({clean.state})")
    check("six-month deadline" in clean.basis or "does not decide" in clean.basis,
          f"...and the row says which limb was not reached ({clean.basis[-70:]})")

    check(all(all(x.strip() for x in o.limbs_not_decided) for o in REGISTER),
          "a declared undecided limb is never an empty string")
    check(any(o.limbs_not_decided for o in REGISTER),
          "at least one obligation declares a limb it cannot reach")

    # THE INVARIANT: no obligation with an undecided limb may ever be SATISFIED.
    partial = [o.obligation_id for o in REGISTER if o.limbs_not_decided]
    for prof in (bare, priv, pub, opc, CompanyProfile(**LIMITS_OK)):
        for e in (None, Evidence(agm_dates=(date(2024, 8, 20), date(2025, 9, 15)))):
            for r in build(prof, evidence=e):
                if r.obligation_id in partial and r.state == APPLIES_SATISFIED:
                    check(False, f"{r.obligation_id} rendered a partial pass as full")
                    break
    check(True, "no obligation with an undecided limb renders APPLIES_SATISFIED")

    # ── s.96 deadline limbs, s.137 and s.92 ─────────────────────────────────
    PUB = dict(company_class="public", **common)

    def row(oid, **ev):
        return [r for r in build(CompanyProfile(**PUB), evidence=Evidence(**ev))
                if r.obligation_id == oid][0]

    # First AGM: nine months from the close of the FIRST financial year.
    late_first = row("CA13-S96-AGM", agm_dates=(date(2025, 2, 1),),
                     first_financial_year_end=date(2024, 3, 31))
    check(late_first.state == APPLIES_NOT_SATISFIED,
          f"a first AGM past nine months fails ({late_first.state})")
    check("nine-month limit of 2024-12-31" in late_first.basis,
          f"...on a calendar-month limit ({late_first.basis[-60:]})")
    ok_first = row("CA13-S96-AGM", agm_dates=(date(2024, 12, 1),),
                   first_financial_year_end=date(2024, 3, 31))
    check(ok_first.state != APPLIES_NOT_SATISFIED,
          "a first AGM inside nine months does not fail")

    # Any other AGM: six months from the close of the financial year.
    late_other = row("CA13-S96-AGM", agm_dates=(date(2024, 8, 20), date(2025, 11, 5)),
                     financial_year_end=date(2025, 3, 31))
    check(late_other.state == APPLIES_NOT_SATISFIED,
          f"an AGM past six months fails ({late_other.state})")
    check("six-month limit of 2025-09-30" in late_other.basis,
          f"...naming the limit ({late_other.basis[-55:]})")

    no_fy = row("CA13-S96-AGM", agm_dates=(date(2024, 8, 20), date(2025, 9, 15)))
    check(no_fy.state == APPLIES_UNDETERMINED,
          "without the financial year end the six-month limb is not decided")

    # s.137 — thirty DAYS, not a month.
    check(row("CA13-S137-AOC4", agm_dates=(date(2025, 9, 15),),
              aoc4_filed_on=date(2025, 10, 15)).state == APPLIES_SATISFIED,
          "filing on the thirtieth day is in time")
    check(row("CA13-S137-AOC4", agm_dates=(date(2025, 9, 15),),
              aoc4_filed_on=date(2025, 10, 16)).state == APPLIES_NOT_SATISFIED,
          "filing on the thirty-first day is late")
    due_only = row("CA13-S137-AOC4", agm_dates=(date(2025, 9, 15),))
    check(due_only.state == APPLIES_UNDETERMINED and "due by" in due_only.basis,
          "with no filing date the row states the deadline and waits")

    # s.92(4) — and the limb that matters: no AGM does not postpone the return.
    none_held = row("CA13-S92-RETURN", agm_dates=(),
                    financial_year_end=date(2025, 3, 31),
                    annual_return_filed_on=date(2026, 1, 10))
    check(none_held.state == APPLIES_NOT_SATISFIED,
          f"no AGM does not postpone the annual return ({none_held.state})")
    check("should have been held" in none_held.basis,
          f"...and the row says the clock ran from the date it was due")
    check("2025-09-30" in none_held.basis,
          "...computed from six months after the financial year end")

    silent = row("CA13-S92-RETURN", financial_year_end=date(2025, 3, 31))
    check(silent.state == APPLIES_UNDETERMINED,
          "saying nothing about AGMs is not the same as saying none was held")

    # ── s.149(1): three limbs, three different behaviours ───────────────────
    def size(cls: str, n: int, sr=None):
        prof = CompanyProfile(company_class=cls, director_count=n, **common)
        ev = Evidence(special_resolution_for_excess_directors=sr)
        return [r for r in build(prof, evidence=ev)
                if r.obligation_id == "CA13-S149-BOARD-SIZE"][0]

    check(size("public", 2).state == APPLIES_NOT_SATISFIED,
          "two directors fails the public-company minimum of three")
    check("minimum of 3" in size("public", 2).basis,
          "...and the basis names the minimum it fell short of")
    check("minimum of 2" in size("private", 2).basis
          and size("private", 2).state != APPLIES_NOT_SATISFIED,
          "two directors meets the private-company minimum")
    check(size("public", 2).state != size("private", 2).state,
          "the same board size passes or fails on company class")

    # The maximum is gated by a proviso, so it is NOT decided without it.
    over = size("public", 16)
    check(over.state == APPLIES_UNDETERMINED,
          f"sixteen directors is not decided without the proviso ({over.state})")
    check("special resolution" in over.basis,
          "...and the basis names the special resolution that would settle it")
    check("permitted by the special resolution" in size("public", 16, sr=True).basis,
          "a recorded special resolution permits the excess")
    check(size("public", 16, sr=False).state == APPLIES_NOT_SATISFIED,
          "no special resolution and sixteen directors is a failure")

    # The delegated limb must never be decided.
    reg149 = [o for o in REGISTER if o.obligation_id == "CA13-S149-BOARD-SIZE"][0]
    check("woman director" in reg149.note and "never decided" in reg149.note,
          "the woman-director prescription is surfaced, never decided")
    check("numbers limbs only" in size("private", 2).basis,
          "a pass says which limbs it covered")
    check("woman director" in size("private", 2).basis,
          "...and which limb it could not reach")

    # ── s.149(3): resident director, and the proviso that must not be ignored ─
    def res(**ev):
        return [r for r in build(CompanyProfile(company_class="private", **common),
                                 evidence=Evidence(**ev))
                if r.obligation_id == "CA13-S149-3-RESIDENT"][0]

    check(res(resident_director_days=182).state == APPLIES_SATISFIED,
          "exactly 182 days meets the minimum")
    check(res(resident_director_days=181).state == APPLIES_NOT_SATISFIED,
          "181 days is short by one")
    check("182-day minimum" in res(resident_director_days=90).basis,
          "a failure names the statutory minimum")

    # The proviso: a company incorporated this year is NOT judged on a flat 182.
    newco = res(resident_director_days=300, incorporated_this_financial_year=True)
    check(newco.state == APPLIES_UNDETERMINED,
          f"a company incorporated this year is not judged on the flat 182 "
          f"({newco.state})")
    check("proportionate" in newco.basis.lower(),
          "...and the row names the proviso rather than dropping it")
    check(res().state == APPLIES_UNDETERMINED,
          "no days supplied, no decision")

    # It applies to EVERY company, so it is not blocked by any threshold.
    r149 = [o for o in REGISTER if o.obligation_id == "CA13-S149-3-RESIDENT"][0]
    check(r149.applies_when is _every_company,
          "s.149(3) reaches every company, with no delegated threshold")

    # ── s.135(1) CSR: a disjunction, decided from Act-stated thresholds ──────
    def csr(**figs):
        prof = CompanyProfile(company_class="public", **dict(common, latest_financial_year="2025-26"), **figs)
        return [r for r in build(prof) if r.obligation_id == "CA13-S135-CSR"][0]

    # One threshold crossed: the screen is positive. UNDETERMINED, not SATISFIED,
    # because whether the committee was constituted is a separate limb.
    crossed = csr(net_profit=Figure(Money.crore(6), "2025-26"))
    check(crossed.state == APPLIES_UNDETERMINED,
          f"a net profit over Rs 5 crore meets the CSR financial test ({crossed.state})")
    check("net profit" in crossed.basis and "reaches" in crossed.basis,
          "...naming the threshold it crossed")

    # Every figure known and all below: it genuinely does not apply.
    below = csr(net_worth=Figure(Money.crore(10), "2025-26"),
                turnover=Figure(Money.crore(20), "2025-26"),
                net_profit=Figure(Money.crore(2), "2025-26"))
    check(below.state == DOES_NOT_APPLY,
          f"all three figures below all three thresholds does not apply ({below.state})")

    # THE DISJUNCTION: below on the known figure, but another unknown, cannot be
    # ruled out -- the opposite of how a conjunction treats an unknown.
    maybe = csr(net_profit=Figure(Money.crore(2), "2025-26"))
    check(maybe.state == CANNOT_DETERMINE,
          f"below on profit but net worth unknown cannot rule the duty out "
          f"({maybe.state})")
    check("could cross" in maybe.basis or "cannot be ruled out" in maybe.basis,
          "...and the basis explains why an unknown blocks a negative here")

    # The Act's thresholds, not a rule's, so this row is never blocked on S-002.
    r135 = [o for o in REGISTER if o.obligation_id == "CA13-S135-CSR"][0]
    check(r135.applies_when.__name__ == "_csr_applies",
          "s.135 decides applicability from thresholds stated in the Act")
    check(len(r135.limbs_not_decided) == 3
          and any("constituted" in x for x in r135.limbs_not_decided)
          and any("spend" in x for x in r135.limbs_not_decided),
          "the constitution, composition and spend limbs are surfaced, not decided")

    out = render(pub, build(pub))
    check("No row claims compliance" in out, "the render says what it does not claim")
    check("need attention" in out, "...and counts what a reviewer must read")

    # ── s.185/186/188 company-level rows ────────────────────────────────────
    from checker.entity_graph import EntityGraph, Entity, Kind, Relationship, Rel
    from checker.s185 import LoanFacts
    from checker.s188 import TxnFacts, TxnType
    from checker.s186 import InvestmentFacts
    from checker.company_profile import Money

    plain = CompanyProfile(company_class="private", **common)

    # Without transaction evidence: the three rows are UNDETERMINED and name what
    # to supply -- never silently "compliant".
    rows_noev = build(plain)
    for oid in ("CA13-S185-LOANS-DIRECTORS", "CA13-S186-LOAN-INVESTMENT", "CA13-S188-RPT"):
        r = [x for x in rows_noev if x.obligation_id == oid][0]
        check(r.state == APPLIES_UNDETERMINED,
              f"{oid} is UNDETERMINED without transactions ({r.state})")
        check(bool(r.missing_facts), f"...and {oid} names what to supply")
        check(r.state != APPLIES_SATISFIED, f"...and {oid} never reads compliant from silence")

    # s.180 / s.184: present in the register, and UNDETERMINED from silence.
    for oid in ("CA13-S180-BORROWING-LIMIT", "CA13-S184-DIRECTOR-INTEREST"):
        r = [x for x in rows_noev if x.obligation_id == oid][0]
        check(r.state == APPLIES_UNDETERMINED,
              f"{oid} is UNDETERMINED without transactions ({r.state})")
        check(bool(r.missing_facts), f"...and {oid} names what to supply")
        check(r.state != APPLIES_SATISFIED, f"...and {oid} never reads compliant from silence")

    # s.180: a borrowing past the aggregate is UNDETERMINED, never NOT_SATISFIED --
    # the excess is lawful with a special resolution, and we cannot see one.
    from checker.s180 import BorrowingFacts
    from checker.company_profile import Money as _M
    over = BorrowingFacts("CO", proposed_borrowing=_M(rupees=90_000_000),
                          existing_borrowings=_M(rupees=0),
                          paid_up_capital=_M(rupees=10_000_000),
                          free_reserves=_M(rupees=10_000_000),
                          securities_premium=_M(rupees=0),
                          temporary_bankers_loan=False)
    r180 = [x for x in build(plain, evidence=Evidence(borrowings_s180=(over,)))
            if x.obligation_id == "CA13-S180-BORROWING-LIMIT"][0]
    check(r180.state == APPLIES_UNDETERMINED,
          f"a borrowing over the s.180 limit is UNDETERMINED, not a defect ({r180.state})")
    check("special resolution" in r180.basis,
          "...and the basis names the special resolution that would authorise it")

    # s.180: told there are none -> the arithmetic limb passes, but the row still
    # does NOT read satisfied, because (a)/(b)/(d) are not modelled. "Everything we
    # can check passed" is not compliance with the whole of s.180.
    r180b = [x for x in build(plain, evidence=Evidence(borrowings_s180=()))
             if x.obligation_id == "CA13-S180-BORROWING-LIMIT"][0]
    check(r180b.state == APPLIES_UNDETERMINED,
          f"no borrowings (told) still is not s.180 compliance ({r180b.state})")
    check(any("s.180(1)(a)" in m for m in r180b.missing_facts),
          "...and the undecided limbs are named, not silently dropped")

    # s.184: an interested director is UNDETERMINED -- disclosure discharges it.
    g184 = (EntityGraph().with_entity(Entity("CO", Kind.COMPANY))
            .with_entity(Entity("D", Kind.INDIVIDUAL)).with_entity(Entity("X", Kind.COMPANY))
            .with_relationship(Relationship("D", Rel.DIRECTOR_OF, "CO"))
            .with_relationship(Relationship("D", Rel.DIRECTOR_OF, "X")))
    r184 = [x for x in build(plain, evidence=Evidence(
                entity_graph=g184, director_contracts_s184=(("D", "X"),)))
            if x.obligation_id == "CA13-S184-DIRECTOR-INTEREST"][0]
    check(r184.state == APPLIES_UNDETERMINED,
          f"an interested director contract is UNDETERMINED ({r184.state})")
    check("disclos" in r184.basis, "...and the basis points at the disclosure")

    # s.184: told there are no contracts -> still not satisfied, because whether
    # the annual MBP-1 disclosure was made (s.184(1)) is not something we hold.
    r184b = [x for x in build(plain, evidence=Evidence(
                 entity_graph=g184, director_contracts_s184=()))
             if x.obligation_id == "CA13-S184-DIRECTOR-INTEREST"][0]
    check(r184b.state == APPLIES_UNDETERMINED,
          f"no director contracts (told) still is not s.184 compliance ({r184b.state})")
    check(any("MBP-1" in m for m in r184b.missing_facts),
          "...and the unmet s.184(1) annual-disclosure limb is named")

    # A PROHIBITED loan to a director -> s.185 row is APPLIES_NOT_SATISFIED.
    g = (EntityGraph().with_entity(Entity("CO", Kind.COMPANY))
         .with_entity(Entity("D", Kind.INDIVIDUAL))
         .with_relationship(Relationship("D", Rel.DIRECTOR_OF, "CO")))
    ev185 = Evidence(entity_graph=g, loans_s185=(LoanFacts("CO", "D"),))
    r185 = [x for x in build(plain, evidence=ev185)
            if x.obligation_id == "CA13-S185-LOANS-DIRECTORS"][0]
    check(r185.state == APPLIES_NOT_SATISFIED,
          f"a loan to a director makes s.185 NOT_SATISFIED ({r185.state})")
    check("PROHIBITED" in r185.basis, "...and the basis names the prohibition")

    # An empty loan tuple ("we were told there are none") -> SATISFIED for s.185.
    ev_none = Evidence(entity_graph=g, loans_s185=())
    r185b = [x for x in build(plain, evidence=ev_none)
             if x.obligation_id == "CA13-S185-LOANS-DIRECTORS"][0]
    check(r185b.state == APPLIES_SATISFIED,
          f"no loans (told) makes s.185 SATISFIED ({r185b.state})")

    # A caught related-party transaction -> s.188 row is UNDETERMINED (needs approval).
    g2 = (EntityGraph().with_entity(Entity("CO", Kind.COMPANY))
          .with_entity(Entity("D", Kind.INDIVIDUAL)).with_entity(Entity("F", Kind.COMPANY))
          .with_relationship(Relationship("D", Rel.DIRECTOR_OF, "CO"))
          .with_relationship(Relationship("D", Rel.PARTNER_IN, "F")))
    ev188 = Evidence(entity_graph=g2, rpts_s188=(TxnFacts("CO", "F", TxnType.GOODS),))
    r188 = [x for x in build(plain, evidence=ev188)
            if x.obligation_id == "CA13-S188-RPT"][0]
    check(r188.state == APPLIES_UNDETERMINED,
          f"a caught RPT makes s.188 UNDETERMINED pending approval ({r188.state})")

    # An over-limit investment -> s.186 row is UNDETERMINED (needs special resolution).
    over = InvestmentFacts("CO", Money.crore(3), paid_up_capital=Money.crore(1),
                           free_reserves=Money.crore(1), securities_premium=Money(0),
                           existing_aggregate=Money.crore(1))
    ev186 = Evidence(investments_s186=(over,))
    r186 = [x for x in build(plain, evidence=ev186)
            if x.obligation_id == "CA13-S186-LOAN-INVESTMENT"][0]
    check(r186.state == APPLIES_UNDETERMINED,
          f"an over-limit investment makes s.186 UNDETERMINED pending SR ({r186.state})")

    # ── s.177 audit committee: Act trigger decided, class refuses ───────────
    listed_pub = CompanyProfile(company_class="public", is_listed=True, **common)
    r177 = [x for x in build(listed_pub) if x.obligation_id == "CA13-S177-AUDIT-CTTE"][0]
    check(r177.state in (APPLIES_UNDETERMINED, APPLIES_SATISFIED, APPLIES_NOT_SATISFIED),
          f"a listed public company IS caught by s.177 (Act trigger) ({r177.state})")
    priv177 = [x for x in build(CompanyProfile(company_class="private", **common))
               if x.obligation_id == "CA13-S177-AUDIT-CTTE"][0]
    check(priv177.state == CANNOT_DETERMINE and priv177.blocked_by == "S-177-RULES",
          f"a non-listed company refuses s.177 naming Rule 6 ({priv177.state}/{priv177.blocked_by})")

    # ── s.203 KMP: entirely prescribed, refuses naming its rule ─────────────
    r203 = [x for x in build(listed_pub) if x.obligation_id == "CA13-S203-KMP"][0]
    check(r203.state == CANNOT_DETERMINE and r203.blocked_by == "S-203-RULES",
          f"s.203 refuses (entirely prescribed) naming S-203-RULES ({r203.state}/{r203.blocked_by})")

    # ══ REVIEW FINDINGS ON PR #23 (A-012). Tests written before the fixes. ═══

    # ── 8. the running period must reach EVERY caller, not just one that knows
    #       to pass read_on. build() fills it from profile.as_of.
    _p8 = CompanyProfile(company_class="public",
                         **{**common, "as_of": date(2026, 8, 1),
                            "latest_financial_year": "2026-27"})
    _ev8 = Evidence(board_meetings=(date(2026, 3, 2),), calendar_year=2026)
    _rows8 = {r.obligation_id: r for r in build(_p8, evidence=_ev8)}
    _b8 = _rows8.get("CA13-S173-BOARD")
    check(_b8 is not None, f"the s.173 row exists ({sorted(_rows8)[:6]})")
    check(_b8.period == IN_PROGRESS,
          f"build() derives read_on from profile.as_of, so an unfinished calendar year is "
          f"IN_PROGRESS even though the caller never set read_on "
          f"(period={_b8.period!r}, state={_b8.state})")

    # ...and THROUGH matrix_view, which is the caller that never sets it.
    import checker.matrix_view as _mv
    _params = {"company_class": ["public"],
               "incorporation_date": ["2019-06-01"], "as_of": ["2026-08-01"],
               "latest_financial_year": ["2026-27"],
               "board_meetings": ["2026-03-02"], "calendar_year": ["2026"]}
    _prof = _mv.parse_profile(_params)
    _evm = _mv.parse_evidence(_params)
    _html = _mv._rows_html(_prof, _evm)
    check("IN PROGRESS" in _html,
          "matrix_view shows IN PROGRESS for a period that has not ended -- it never "
          "passes read_on, so before this it could not")

    # ── 9. s.149(3) reads its OWN financial year, not the profile's latest ──
    # Figures for FY 2025-26; residency days counted in FY 2026-27; read mid-2026-27.
    _p9 = CompanyProfile(company_class="private",
                         **{**common, "as_of": date(2026, 10, 1),
                            "latest_financial_year": "2025-26"})
    _ev9 = Evidence(resident_director_days=100, residency_financial_year="2026-27",
                    read_on=date(2026, 10, 1))
    _got9, _why9 = _decide_resident_director(_p9, _ev9)
    check(_got9 == IN_PROGRESS,
          f"s.149(3) takes the residency period from residency_financial_year (2026-27, "
          f"which closes 31-03-2027), not from the profile's latest_financial_year "
          f"(2025-26, already closed) -- so 100 days read on 01-10-2026 is IN_PROGRESS, "
          f"not a shortfall (got {_got9!r}: {_why9[:70]})")
    check("2026-27" in _why9,
          f"...and the reason names the year it actually used ({_why9[:60]!r})")
    _ev9b = Evidence(resident_director_days=100, read_on=date(2026, 10, 1))
    check(_decide_resident_director(CompanyProfile(company_class="private",
                                        **{**common,
                                           "latest_financial_year": "2026-27"}),
                         _ev9b)[0] == IN_PROGRESS,
          "...and with no residency year given it still falls back to the profile's")

    # ── 10a. IN_PROGRESS never hides a CERTAIN s.149(3) breach ──────────────
    # 10 days so far, 30 days left in the year: 40 < 182, so the shortfall is already
    # arithmetically certain and waiting for the year to close tells the reader nothing.
    _ev10 = Evidence(resident_director_days=10, residency_financial_year="2026-27",
                     read_on=date(2027, 3, 1))
    _got10, _why10 = _decide_resident_director(_p9, _ev10)
    check(_got10 is False,
          f"s.149(3): days + days_remaining < 182 is a breach ALREADY CERTAIN, reported "
          f"mid-year rather than hidden behind IN_PROGRESS (got {_got10!r})")
    check("cannot" in _why10.lower() or "certain" in _why10.lower()
          or "remain" in _why10.lower(),
          f"...and the reason says why it is already settled ({_why10[:80]!r})")
    _ev10b = Evidence(resident_director_days=170, residency_financial_year="2026-27",
                      read_on=date(2027, 3, 1))
    check(_decide_resident_director(_p9, _ev10b)[0] == IN_PROGRESS,
          "...while 170 days with 30 left CAN still reach 182, so that stays IN_PROGRESS")

    # ── 10b. IN_PROGRESS never hides a CERTAIN s.173 breach ────────────────
    # Two meetings already held, 161 days apart. s.173(1)'s 120-day ceiling is breached by
    # a gap that is COMPLETE; no later meeting can shorten it.
    _p10 = CompanyProfile(company_class="public",
                          **{**common, "as_of": date(2026, 8, 1)})
    _ev173 = Evidence(board_meetings=(date(2026, 1, 10), date(2026, 6, 20)),
                      calendar_year=2026, read_on=date(2026, 8, 1),
                      total_board_strength=3)
    _got173, _why173 = _decide_board(_p10, _ev173)
    check(_got173 is False,
          f"s.173: a COMPLETED gap over 120 days is reported mid-year -- no later meeting "
          f"can shorten a gap that has already elapsed (got {_got173!r}: {_why173[:60]})")
    check("120" in _why173 and "161" in _why173,
          f"...naming the ceiling and the gap ({_why173[:90]!r})")
    _ev173b = Evidence(board_meetings=(date(2026, 1, 10), date(2026, 4, 10)),
                       calendar_year=2026, read_on=date(2026, 8, 1),
                       total_board_strength=3)
    check(_decide_board(_p10, _ev173b)[0] == IN_PROGRESS,
          "...while gaps inside 120 days in an unfinished year stay IN_PROGRESS: the "
          "COUNT for the year is genuinely not decided yet")

    # ── expansion batch 2: s.164(2)(a), s.139, s.117, s.136, s.77, s.12 ──────

    # s.164(2)(a): director disqualification from non-filing
    def disq(**ev):
        return [r for r in build(CompanyProfile(**PUB), evidence=Evidence(**ev))
                if r.obligation_id == "CA13-S164-2A-DISQ"][0]

    three_gap = disq(annual_return_filed_fys=("2020-21", "2024-25"))
    check(three_gap.state == APPLIES_NOT_SATISFIED,
          f"three continuous FYs without filing triggers s.164(2)(a) ({three_gap.state})")
    check("disqualif" in three_gap.basis.lower(),
          "...and the basis names the disqualification consequence")

    no_gap = disq(annual_return_filed_fys=("2020-21", "2021-22", "2022-23",
                                            "2023-24", "2024-25"))
    check(no_gap.state == APPLIES_UNDETERMINED,
          f"all FYs filed is UNDETERMINED (financial statements limb undecided) "
          f"({no_gap.state})")

    disq_silent = disq()
    check(disq_silent.state == APPLIES_UNDETERMINED,
          f"no filing history supplied is UNDETERMINED ({disq_silent.state})")

    # s.139(6): first auditor within 30 days of incorporation (2019-06-01)
    def aud(**ev):
        p = CompanyProfile(company_class="private", **common)
        return [r for r in build(p, evidence=Evidence(**ev))
                if r.obligation_id == "CA13-S139-AUDITOR"][0]

    aud_ok = aud(first_auditor_appointed_on=date(2019, 6, 25))
    check(aud_ok.state == APPLIES_UNDETERMINED,
          f"first auditor on time is UNDETERMINED (AGM/rotation limbs) ({aud_ok.state})")
    aud_late = aud(first_auditor_appointed_on=date(2019, 8, 1))
    check(aud_late.state == APPLIES_NOT_SATISFIED,
          f"first auditor 61 days after incorporation fails ({aud_late.state})")
    check(aud().state == APPLIES_UNDETERMINED,
          "no auditor date supplied is UNDETERMINED")

    # s.117(1): special resolution filing
    def sres(**ev):
        return [r for r in build(CompanyProfile(**PUB), evidence=Evidence(**ev))
                if r.obligation_id == "CA13-S117-SPECIAL-RES"][0]

    filed_ok = sres(special_resolutions_s117=((date(2025, 6, 1), date(2025, 6, 20)),))
    check(filed_ok.state == APPLIES_SATISFIED,
          f"special resolution filed within 30 days passes ({filed_ok.state})")
    filed_late = sres(special_resolutions_s117=((date(2025, 6, 1), date(2025, 7, 15)),))
    check(filed_late.state == APPLIES_NOT_SATISFIED,
          f"special resolution filed after 30 days fails ({filed_late.state})")
    none_passed = sres(special_resolutions_s117=())
    check(none_passed.state == APPLIES_SATISFIED,
          f"no special resolutions passed (told) is compliant ({none_passed.state})")
    not_filed = sres(special_resolutions_s117=((date(2025, 6, 1), None),))
    check(not_filed.state == APPLIES_NOT_SATISFIED,
          f"special resolution passed but never filed is a defect ({not_filed.state})")

    # s.136(1): financials circulation (21-day rule before AGM)
    def circ(**ev):
        return [r for r in build(CompanyProfile(**PUB), evidence=Evidence(**ev))
                if r.obligation_id == "CA13-S136-CIRCULATE-FS"][0]

    check(circ(financials_sent_on=date(2025, 8, 20),
               agm_dates=(date(2025, 9, 15),)).state == APPLIES_SATISFIED,
          "financials sent 26 days before AGM passes the 21-day rule")
    check(circ(financials_sent_on=date(2025, 9, 1),
               agm_dates=(date(2025, 9, 15),)).state == APPLIES_NOT_SATISFIED,
          "financials sent 14 days before AGM fails")
    check(circ(financials_sent_on=date(2025, 8, 25),
               agm_dates=(date(2025, 9, 15),)).state == APPLIES_SATISFIED,
          "exactly 21 days is the minimum and passes")
    check(circ(financials_sent_on=date(2025, 8, 20)).state == APPLIES_UNDETERMINED,
          "no AGM date means circulation cannot be assessed")

    # s.77(1): charge registration (30-day rule)
    def chrg(**ev):
        return [r for r in build(CompanyProfile(**PUB), evidence=Evidence(**ev))
                if r.obligation_id == "CA13-S77-CHARGE-REG"][0]

    check(chrg(charges_s77=((date(2025, 3, 1), date(2025, 3, 25)),)).state
          == APPLIES_SATISFIED, "charge registered within 30 days passes")
    check(chrg(charges_s77=((date(2025, 3, 1), date(2025, 4, 15)),)).state
          == APPLIES_NOT_SATISFIED, "charge registered after 30 days fails")
    check(chrg(charges_s77=()).state == APPLIES_SATISFIED,
          "no charges created (told) is compliant")
    check(chrg(charges_s77=((date(2025, 3, 1), None),)).state
          == APPLIES_NOT_SATISFIED, "charge created but never registered is a defect")

    # s.12(3): registered office (30 days from incorporation 2019-06-01)
    def regoff(**ev):
        p = CompanyProfile(company_class="private", **common)
        return [r for r in build(p, evidence=Evidence(**ev))
                if r.obligation_id == "CA13-S12-REG-OFFICE"][0]

    check(regoff(registered_office_from=date(2019, 6, 15)).state == APPLIES_SATISFIED,
          "registered office within 30 days passes")
    check(regoff(registered_office_from=date(2019, 8, 1)).state == APPLIES_NOT_SATISFIED,
          "registered office 61 days after incorporation fails")
    check(regoff().state == APPLIES_UNDETERMINED,
          "no registered office date supplied is UNDETERMINED")

    # Expansion batch 2 invariants: all 6 present, all produce valid rows from bare
    new_ids = {"CA13-S164-2A-DISQ", "CA13-S139-AUDITOR", "CA13-S117-SPECIAL-RES",
               "CA13-S136-CIRCULATE-FS", "CA13-S77-CHARGE-REG", "CA13-S12-REG-OFFICE"}
    check(new_ids.issubset({o.obligation_id for o in REGISTER}),
          "all 6 expansion obligations are in the REGISTER")
    for oid in sorted(new_ids):
        r = [x for x in build(bare) if x.obligation_id == oid][0]
        check(r.state in ROW_STATES, f"{oid} produces a valid state from a bare profile")

    # ── A-014 second-check(b): a future financial year is refused ─────────
    future_fy = Evidence(financial_year_end=date(2027, 3, 31))
    try:
        build(CompanyProfile(**LIMITS_OK),
              evidence=replace(future_fy, read_on=date(2026, 10, 1)))
        check(False, "A-014(b): a future financial_year_end is refused")
    except ValueError as e:
        check("not closed" in str(e).lower() or "after the read date" in str(e).lower(),
              f"A-014(b): a future FY raises ValueError naming the problem ({e})")
    past_fy = Evidence(financial_year_end=date(2026, 3, 31), read_on=date(2026, 10, 1))
    try:
        build(CompanyProfile(**LIMITS_OK), evidence=past_fy)
        check(True, "A-014(b): a past FY is accepted")
    except ValueError:
        check(False, "A-014(b): a past FY should NOT raise")

    print(f"\n{ok}/{ok + fail} passed")
    if fail:
        raise SystemExit(1)


if __name__ == "__main__":
    _test()
