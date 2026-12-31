"""Read and recheck selected provisions from the held Companies Act."""
import re

from checker import section_index
from checker.structural_chunk import chunk_section
from gateway.verbs.answers import _reread, _section_text
from gateway.verbs.core import _refuse


def statute_passages(paths):
    """Only explicit paths in the held Companies Act. No inference of applicability."""
    if not isinstance(paths, list) or len(paths) > 5:
        return _refuse("BAD_REQUEST", "Select up to five Companies Act provisions.")
    citations = []
    for path in paths:
        match = isinstance(path, str) and re.fullmatch(
            r"([1-9][0-9]{0,2}[A-Za-z]{0,3})(?:\([A-Za-z0-9]{1,4}\)){0,4}", path)
        if not match:
            return _refuse("BAD_REQUEST", "Use a Companies Act path such as 135(1).")
        number = match[1].upper()
        rec = section_index.section_by_number(number)
        if not rec or not rec.get("sha256"):
            return _refuse("UNVERIFIED_SOURCE", "The selected provision is unavailable.")
        text = _section_text(rec, None)
        if "(" in path:
            pieces = chunk_section(number, text)
            exact = [part for part in pieces if part.path.casefold() == path.casefold()]
            if len(exact) != 1:
                return _refuse("UNVERIFIED_SOURCE", "Check the subsection or clause number.")
            quote = text[exact[0].start:exact[0].end].strip()
        else:
            quote = text[:900].strip()
        citation = {"id": f"L{len(citations)+1}", "instrument": "Companies Act 2013",
                    "provision": f"s.{number}", "path": path, "quote": quote,
                    "source": f"corpus/companies_act/{rec['section_id']}.json",
                    "sha256": rec["sha256"], "fetched_at": rec.get("fetched_at"),
                    "note": "Excerpt from the held copy. Review the full section, exceptions and amendments."}
        if not _reread(citation)[0]:
            return _refuse("UNVERIFIED_SOURCE", "The quotation could not be reproduced.")
        if "company hall be" in quote:
            citation["warning"] = "Possible transcription error in the source. Check the published instrument before relying on this passage."
        citations.append(citation)
    return {"law_sources": citations}
