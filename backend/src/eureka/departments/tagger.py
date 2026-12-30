"""Decides which departments and schemes a story is about, from its words alone. No match means unknown."""

import html
import re
import unicodedata
from collections import Counter
from typing import Dict, Iterable, List, NamedTuple, Tuple

from eureka.departments import terms
from eureka.departments.schemes import SCHEMES
from eureka.ingestion.district_tagger import extract_district_codes_from_text

TAGGER_VERSION = "2"
SUMMARY_LENGTH = 600
# One passing word in the text is not enough, two different ones about the same department are.
SUMMARY_TERMS = 2

Tag = Tuple[str, str, str]

_WORD = r"\w\u0900-\u0963\u0966-\u097F"
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_MARKUP = re.compile(r"<[^>]+>")


class _Hit(NamedTuple):
    start: int
    end: int
    department: str
    scheme: str
    text: str


def _pattern(entries: Iterable[str]) -> "re.Pattern[str]":
    parts = []
    for term in entries:
        ending = "" if _DEVANAGARI.search(term) else rf"(?:['’]?s)?(?![{_WORD}])"
        if term.endswith("*"):
            term, ending = term[:-1], rf"[{_WORD}]*"
        elif _DEVANAGARI.search(term):
            term = term.replace("$", rf"(?![{_WORD}])")
        parts.append(_fold(term).replace(" ?", r"[\s\-–]*").replace(" ", r"[\s\-–]+") + ending)
    # Longer terms first, so that "forest department" is found before "forest"
    return re.compile(rf"(?<![{_WORD}])(?:{'|'.join(sorted(parts, key=len, reverse=True))})", re.IGNORECASE)


def _fold(text: str) -> str:
    """One spelling for letters that can be typed in several ways."""
    text = unicodedata.normalize("NFC", text.replace("\u200c", "").replace("\u200d", ""))
    return text.replace("\u0931\u094d", "\u0930\u094d").replace("’", "'").replace("‘", "'")


def _table(groups: Dict[str, List[str]]) -> List[Tuple[str, str, "re.Pattern[str]"]]:
    return [(code, "", _pattern(entries)) for code, entries in groups.items() if entries]


_SCHEMES = [(department, code, _pattern(entries)) for code, department, _en, _mr, entries in SCHEMES]
_FIRM, _YIELDING, _WEAK, _LAST = (_table(group) for group in (terms.FIRM, terms.YIELDING, terms.WEAK, terms.LAST))
_WATER, _CITY, _NOTHING, _ELECTION, _SHOWBUSINESS, _REAL_CRIME, _CENTRAL, _OUTSIDE, _INSIDE = (
    _pattern(group) for group in (
        terms.WATER, terms.CITY, terms.NOTHING, terms.ELECTION, terms.SHOWBUSINESS, terms.REAL_CRIME, terms.CENTRAL, terms.OUTSIDE, terms.INSIDE,
    )
)
_GOVERNMENT, _CASE, _CENTRAL_AGENCY, _STATE_POLICE, _OWN_EVENT, _PRIVATE_DISPUTE = (
    _pattern(group) for group in (
        terms.GOVERNMENT, terms.CASE, terms.CENTRAL_AGENCY, terms.STATE_POLICE, terms.OWN_EVENT, terms.PRIVATE_DISPUTE,
    )
)
_CASUALTIES, _SEIZURE = _table({"DEPT-HOME": terms.CASUALTIES}), _pattern(terms.SEIZURE)
_CIVIC = _pattern(terms.LAST["DEPT-UD"] + terms.YIELDING["DEPT-UD"])


def _find(table: List[Tuple[str, str, "re.Pattern[str]"]], text: str) -> List[_Hit]:
    return [_Hit(m.start(), m.end(), code, scheme, m.group()) for code, scheme, pattern in table for m in pattern.finditer(text)]


def _outside_the_state(text: str) -> bool:
    return bool(_OUTSIDE.search(text)) and not _INSIDE.search(text) and not extract_district_codes_from_text(text)


def _entertainment(text: str) -> bool:
    return bool(_SHOWBUSINESS.search(text)) and not _REAL_CRIME.search(text)


def _not_the_states_business(text: str) -> bool:
    return bool(
        _CENTRAL.search(text) or _outside_the_state(text) or _PRIVATE_DISPUTE.search(text)
        or (_CENTRAL_AGENCY.search(text) and not _STATE_POLICE.search(text))
    )


def _supported(hit: _Hit, text: str) -> bool:
    """Whether a general word has a second signal elsewhere in the headline."""
    crime = hit.department == "DEPT-HOME"
    # A city that seizes goods is doing its own work
    if crime and _SEIZURE.match(hit.text) and _CIVIC.search(text) and not _STATE_POLICE.search(text):
        return False
    return any(m.end() <= hit.start or m.start() >= hit.end for m in (_CASE if crime else _GOVERNMENT).finditer(text))


def _read(text: str) -> Tuple[List[_Hit], List[_Hit], List[_Hit]]:
    """Hits that decide, hits that yield to crime, and last-resort hits, without words inside a longer phrase about something else."""
    if _entertainment(text):
        return [], [], []
    schemes = _find(_SCHEMES, text)
    if _not_the_states_business(text):
        return schemes, [], []
    firm, yielding, weak, last = (_find(table, text) for table in (_FIRM, _YIELDING, _WEAK, _LAST))
    if _CITY.search(text):
        yielding += [_Hit(m.start(), m.end(), "DEPT-UD", "", m.group()) for m in _WATER.finditer(text)]
    last += [hit for hit in _find(_CASUALTIES, text) if _supported(hit, text)]
    phrases = [(m.start(), m.end()) for m in _NOTHING.finditer(text)]
    phrases += [(hit.start, hit.end) for hit in schemes + firm + yielding + weak + last]

    def stands_alone(hit: _Hit) -> bool:
        return not any(
            start <= hit.start and hit.end <= end and end - start > hit.end - hit.start for start, end in phrases
        )

    if _OWN_EVENT.search(text):
        weak = [hit for hit in weak if hit.department == "DEPT-HOME"]
        last = [hit for hit in last if hit.department != "DEPT-AGRI"]
    # Two general words about the same department support each other, except about crime
    words = Counter(department for department, _word in {(hit.department, hit.text.lower()[:3]) for hit in weak})
    weak = [hit for hit in weak if _supported(hit, text) or (hit.department != "DEPT-HOME" and words[hit.department] > 1)]
    firm += [hit for hit in weak if hit.department == "DEPT-HOME"]
    yielding += [hit for hit in weak if hit.department != "DEPT-HOME"]
    ignored = ("DEPT-UD", "DEPT-RDPR") if _ELECTION.search(text) else ()
    return tuple(  # type: ignore[return-value]
        [hit for hit in hits if stands_alone(hit) and (hit.scheme or hit.department not in ignored)]
        for hits in (schemes + firm, yielding, last)
    )


def _tags(hits: Iterable[_Hit]) -> List[Tag]:
    """One tag for each department, or one for each scheme when a scheme is named."""
    ordered = sorted(hits, key=lambda hit: hit.start)
    named = {hit.department for hit in ordered if hit.scheme}
    found: Dict[Tuple[str, str], str] = {}
    for hit in ordered:
        if hit.scheme or hit.department not in named:
            found.setdefault((hit.department, hit.scheme), hit.text[:200])
    return [(department, scheme, text) for (department, scheme), text in found.items()]


def _headline_tags(title: str) -> List[Tag]:
    firm, yielding, last = _read(title)
    if not any(hit.department == "DEPT-HOME" for hit in firm):
        firm = firm + yielding
    departments = {hit.department for hit in firm}
    # Work on a road inside a city is the city's work
    if "DEPT-PWD" in departments and any(hit.department == "DEPT-UD" for hit in firm + last):
        firm = [hit for hit in firm if hit.department != "DEPT-PWD"] or last
    return _tags(firm or last)


def _summary_tags(summary: str) -> List[Tag]:
    firm = _read(summary)[0]
    # Two spellings of one word begin alike
    words: Dict[str, set] = {}
    for hit in firm:
        words.setdefault(hit.department, set()).add(hit.text.lower()[:3])
    most = max((len(found) for found in words.values()), default=0)
    return _tags(
        hit for hit in firm if hit.scheme or (len(words[hit.department]) == most and most >= SUMMARY_TERMS)
    )


def tag_story(title: str, summary: str = "") -> List[Tag]:
    """(department_code, scheme_code or "", matched words) for a story, the first mentioned first. Empty when unknown."""
    title = _fold(" ".join((title or "").split()))
    tags = _headline_tags(title)
    if tags:
        return tags
    if _not_the_states_business(title) or any(p.search(title) for p in (_SHOWBUSINESS, _ELECTION, _OWN_EVENT)):
        return []
    text = _fold(" ".join(_MARKUP.sub(" ", html.unescape(summary or "")).split())).replace(title, " ")
    return _summary_tags(text[:SUMMARY_LENGTH])


def department_codes(tags: Iterable[Tag]) -> List[str]:
    return list(dict.fromkeys(department for department, _scheme, _text in tags))
