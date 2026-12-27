"""Counts and lists DGIPR's official releases by district, date and topic.

Only events imported from the official portal are read, so sample and unapproved events never appear.
"""

import logging
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import literal_column, or_, select

from eureka.copilot.hybrid_retriever import (
    _STOP_WORDS, _prefix_query, extract_query_keywords, extract_referenced_districts, fold, resolve_allowed_districts,
)
from eureka.copilot.tools import COPILOT_TOOLS_MAP, CopilotPrincipal, extract_districts_from_query
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DISTRICTS
from eureka.models.enums import CanonicalEventStatus, UserRole, VerificationStatus
from eureka.models.orm import MAHASAMVAD_BINDING, CanonicalEvent, EventSourceLink, NormalizedRecord, RawEvent

logger = logging.getLogger("eureka.copilot.records")

IST = ZoneInfo("Asia/Kolkata")
NAMES = {code: (name_en, name_mr) for code, _division, name_en, name_mr, _former in DISTRICTS}
DEFAULT_DAYS = 365
MAX_DAILY_DAYS = 45
MAX_MONTHLY_DAYS = 3 * 366
LISTED = 10
# The portal has no category for these, so their news is filed as statewide.
NOT_FILED = {"MH-01", "MH-02"}

_RECORD_WORDS = re.compile(
    r"\b(?:news|(?:press )?releases?|announcements?|announced|events?|happen(?:ed|ing|s)?|headlines?|updates?)\b"
    r"|बातम\S*|घडामोडी\S*|घडले|प्रसिद्धी|घोषणा\S*|समाचार\S*|खबर\S*|ख़बर\S*|घटना\S*"
)
_SCORE_WORDS = re.compile(
    r"\b(?:scores?|scorecard|rank(?:ing|ed)?|index|performance|sentiment|slas?|pillars?|leaderboard|tickets?|profile|dossier)\b"
    r"|निर्देशांक|क्रमवारी|कामगिरी|भावना|गुणांक|स्कोर|प्रदर्शन|रँकिंग"
)
_BY_DISTRICT = re.compile(
    r"\b(?:(?:per|by|each|every|across|all|which|what|top|most) (?:\d+ )?(?:the )?districts?|district ?wise|map)\b"
    r"|जिल्हानिहाय|जिल्ह्यानुसार|प्रत्येक जिल्ह|सर्व जिल्ह|कोणत्या जिल्ह|नकाशा|जिलेवार|हर जिले|किस जिले|सभी जिल|नक्शा"
)
_HEATMAP = re.compile(r"\bheat ?map\b|हीटमॅप|हीटमैप")
_OVER_TIME = re.compile(r"\b(?:trend|over time|per month|by month|monthly|daily|per day|timeline)\b|कल|महिन्यानुसार|दरमहा|रुझान|मासिक")
_COUNTS = re.compile(r"\b(?:how many|number of|counts?|total)\b|किती|संख्या|एकूण|कितने|कितनी|कुल")
_ALL_TIME = re.compile(r"\b(?:all time|ever|since the beginning|so far)\b|आतापर्यंत|अब तक")
_LAST = re.compile(
    r"\b(?:last|past|previous)\s+(?P<n>\d{1,3})?\s*(?P<unit>day|week|month|year)s?\b"
    r"|(?:गेल्या|मागील|मागच्या|पिछले)\s+(?P<n2>\d{1,3})?\s*(?P<unit2>दिवस|दिन|आठवड|हफ्त|महिन|महीन|वर्ष|साल)[\u0900-\u097F]*"
)
_UNIT_DAYS = {
    "day": 1, "week": 7, "month": 30, "year": 365,
    "दिवस": 1, "दिन": 1, "आठवड": 7, "हफ्त": 7, "महिन": 30, "महीन": 30, "वर्ष": 365, "साल": 365,
}
_MONTHS = {
    name: number
    for number, names in enumerate((
        "january जानेवारी जनवरी", "february फेब्रुवारी फरवरी", "march मार्च", "april एप्रिल अप्रैल", "may मे मई",
        "june जून", "july जुलै जुलाई", "august ऑगस्ट अगस्त", "september सप्टेंबर सितंबर", "october ऑक्टोबर अक्टूबर",
        "november नोव्हेंबर नवंबर", "december डिसेंबर दिसंबर",
    ), start=1)
    for name in names.split()
}
_WORD = r"(?<![\w\u0900-\u097F])(?:{})(?![\w\u0900-\u097F])"
_MONTH_NAME = _WORD.format("|".join(_MONTHS))
_MONTH_YEAR = re.compile(rf"(?P<month>{_MONTH_NAME})\s*,?\s*(?P<year>20[12]\d)")
_YEAR = re.compile(r"(?<!\d)(20[12]\d)(?!\d)")
# Words that ask for a list, a count or a chart, and so are not the topic.
_NOT_A_TOPIC = re.compile(_WORD.format(
    r"official|government|govt|state|statewide|maharashtra|district|districts|division|latest|recent|new|today|yesterday|this|"
    r"last|past|previous|days?|weeks?|months?|years?|monthly|daily|time|since|number|count|counts|total|many|much|per|"
    r"by|each|every|all|across|most|top|which|what|where|when|how|chart|graph|plot|map|heat|heatmap|table|list|bar|pie|line|donut|"
    r"trend|timeline|over|show|give|tell|about|regarding|related|records?|data|issued|published|dgipr|mahasamvad|did|has|have|"
    r"had|was|were|been|there|any|and|with|from|between|please|me|best|worst|better|good|bad|highest|lowest|least|fewest|compare|"
    r"comparison|versus|vs|as|of|now|right now|at the moment|percent|percentage|verified|unverified|affect|affects|affected|affecting|"
    r"impact|impacts|impacted|effect|effects|परिणाम\S*|प्रभाव\S*|असर|टक्के|प्रतिशत|hot|breaking|trending|current|currently|happening|major|important|big|reasons?|causes?|why|its|it|are|is|"
    r"analy[sz]\w*|analytics|factors?|based|basis|reports?|reporting|detail(?:s|ed)?|overall|explain\w*|explanation|summar\w+|insights?|"
    r"overview|influenc\w+|driv(?:es|ing|ers?)|behind|according|using|complete|full|quick|brief|विश्लेषण\S*|घटक\S*|अहवाल\S*|सविस्तर|सारांश|तपशील\S*|रिपोर्ट|विस्तार|विस्तृत|"
    r"mumbai|suburban|मुंबई\S*|उपनगर\S*|सध्या\S*|वर्तमान|मौजूदा|प्रमुख|ठळक|महत्त्वाच\S*|ब्रेकिंग|कारण\S*|वजह|क्यों|"
    r"सर्वोत्तम|सर्वाधिक|सर्वात|तुलना|चांगल\S*|सबसे|अच्छा|अच्छी|ज्यादा|अधिक|"
    r"जिल्ह\S*|जिल\S*|महाराष्ट्र\S*|राज्य\S*|शासकीय|सरकारी|अधिकृत|ताज्या|ताजी|ताज़ा|नवीन|नवीनतम|किती|कितने|कितनी|संख्या|एकूण|कुल|"
    r"दाखवा|दिखाओ|दिखाएं|दाखव|सांगा|बताओ|बताएं|काय|क्या|कोणत्या|किस|आज|काल|गेल्या|मागील|मागच्या|पिछले|दिवस\S*|दिन\S*|"
    r"महिन\S*|महीन\S*|आठवड\S*|हफ्त\S*|वर्ष\S*|साल|नकाशा|नक्शा|हीटमॅप|हीटमैप|चार्ट|तक्ता|यादी|आलेख|मधील|मध्ये|बद्दल|विषयी|संबंधित|के|की|का|में|से|"
    r"आणि|और|व|प्रत्येक|सर्व|सभी|हर|कल|रुझान|आतापर्यंत|मासिक|आहेत|आहे|है|हैं"
), re.IGNORECASE)


# The releases are in Marathi, so common topics asked in English or Hindi are looked up in Marathi too.
_IN_MARATHI = {
    word: marathi
    for words, marathi in {
        "farmer farmers किसान किसानों": "शेतकरी", "agriculture farming": "कृषी", "crop crops फसल": "पीक", "water पानी": "पाणी",
        "irrigation": "सिंचन", "drought": "दुष्काळ", "rain rainfall बारिश": "पाऊस", "flood floods": "पूरग्रस्त",
        "health स्वास्थ्य": "आरोग्य", "hospital hospitals अस्पताल": "रुग्णालय", "vaccination": "लसीकरण",
        "education शिक्षा": "शिक्षण", "school schools स्कूल": "शाळा", "student students छात्र": "विद्यार्थी",
        "women महिलाओं": "महिला", "youth": "युवा", "tribal": "आदिवासी", "employment jobs job नौकरी": "रोजगार",
        "industry industries": "उद्योग", "investment निवेश": "गुंतवणूक", "road roads सड़क": "रस्ते", "electricity बिजली": "वीज",
        "housing": "घरकुल", "tourism": "पर्यटन", "election elections चुनाव": "निवडणूक", "police पुलिस": "पोलीस",
        "budget": "अर्थसंकल्प", "sports sport खेल": "क्रीडा", "kumbh kumbhmela कुंभ": "कुंभमेळा",
        "protest protests agitation agitations": "आंदोलन", "accident accidents दुर्घटना": "अपघात",
    }.items()
    for word in words.split()
}
# Towns officers ask about by their English name, while most headlines are in Marathi.
TOWNS = {
    "kalyan": "कल्याण", "dombivli": "डोंबिवली", "ulhasnagar": "उल्हासनगर", "bhiwandi": "भिवंडी", "ambernath": "अंबरनाथ",
    "badlapur": "बदलापूर", "shahapur": "शहापूर", "murbad": "मुरबाड", "vasai": "वसई", "virar": "विरार", "dahanu": "डहाणू",
    "boisar": "बोईसर", "panvel": "पनवेल", "alibag": "अलिबाग", "karjat": "कर्जत", "khopoli": "खोपोली", "mahad": "महाड",
    "chiplun": "चिपळूण", "pimpri": "पिंपरी", "chinchwad": "चिंचवड", "baramati": "बारामती", "shirur": "शिरूर", "indapur": "इंदापूर",
    "lonavala": "लोणावळा", "karad": "कराड", "phaltan": "फलटण", "mahabaleshwar": "महाबळेश्वर", "pandharpur": "पंढरपूर",
    "barshi": "बार्शी", "akkalkot": "अक्कलकोट", "sangola": "सांगोला", "ichalkaranji": "इचलकरंजी", "miraj": "मिरज",
    "paithan": "पैठण", "sillod": "सिल्लोड", "malegaon": "मालेगाव", "igatpuri": "इगतपुरी", "sinnar": "सिन्नर", "niphad": "निफाड",
    "yeola": "येवला", "manmad": "मनमाड", "lasalgaon": "लासलगाव",
}
# Places outside the state. A record answers a question about one only when it names it.
OUTSIDE = {
    "delhi": "दिल्ली", "gujarat": "गुजरात", "karnataka": "कर्नाटक", "telangana": "तेलंगणा", "goa": "गोवा", "bihar": "बिहार",
    "punjab": "पंजाब", "kerala": "केरळ", "rajasthan": "राजस्थान", "haryana": "हरियाणा", "bengaluru": "बेंगळुरू",
    "hyderabad": "हैदराबाद", "manipur": "मणिपूर", "kashmir": "काश्मीर", "bangladesh": "बांगलादेश", "pakistan": "पाकिस्तान",
}
_IN_MARATHI |= TOWNS | OUTSIDE


class RecordsOverviewArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(default="", description="Topic words to find in the releases")
    district_codes: List[str] = Field(default_factory=list, max_length=36, description="Districts to include, e.g. MH-07")
    start: Optional[date] = Field(default=None, description="First day, Indian time")
    end: Optional[date] = Field(default=None, description="Last day, Indian time")
    group: Literal["time", "district", "heatmap"] = Field(default="time", description="What the chart compares")
    view: str = Field(default="auto", description="Chart the officer asked for")


def asks_for_records(query: str) -> bool:
    lowered = query.lower()
    return bool(_RECORD_WORDS.search(lowered)) and not _SCORE_WORDS.search(lowered)


def _today() -> date:
    return datetime.now(IST).date()


def parse_period(query: str) -> Tuple[Optional[date], Optional[date]]:
    """The dates a question names, or (None, None). Digits must already be ASCII."""
    lowered, today = query.lower(), _today()
    if match := _MONTH_YEAR.search(lowered):
        year, month = int(match["year"]), _MONTHS[match["month"]]
        after = date(year + month // 12, month % 12 + 1, 1)
        return date(year, month, 1), after - timedelta(days=1)
    if match := _LAST.search(lowered):
        days = int(match["n"] or match["n2"] or 1) * _UNIT_DAYS[match["unit"] or match["unit2"]]
        return today - timedelta(days=days - 1), today
    if re.search(r"\btoday\b|(?<!\S)आज(?!\S)", lowered):
        return today, today
    if re.search(r"\bthis month\b|या महिन्यात|इस महीने", lowered):
        return today.replace(day=1), today
    if re.search(r"\bthis year\b|या वर्षी|इस साल", lowered):
        return today.replace(month=1, day=1), today
    if years := [int(year) for year in _YEAR.findall(lowered)]:
        last = today if re.search(r"\bsince\b|पासून", lowered) else date(max(years), 12, 31)
        return date(min(years), 1, 1), last
    return None, None


def _names_district(term: str) -> bool:
    """True for a district's name in any case form, e.g. पुण्यातील. A town in it, such as Baramati, stays a topic."""
    from eureka.copilot.policy_guardrail import _extract_district_mentions

    return bool(extract_referenced_districts(term)) or any(
        part.startswith(term[:3]) for code in _extract_district_mentions(term) for name in NAMES[code] for part in fold(name).lower().split()
    )


def topic_terms(query: str) -> List[str]:
    """The words of a question that name its subject."""
    text = query
    for pattern in (_RECORD_WORDS, _MONTH_YEAR, _LAST, _YEAR, _NOT_A_TOPIC):
        text = pattern.sub(" ", text if pattern is _NOT_A_TOPIC else text.lower())
    if not re.search(r"[\w\u0900-\u097F]{2}", text):
        return []
    # The keyword helper returns filler words when a text has nothing else.
    terms = [fold(word) for word in extract_query_keywords(text) if word not in _STOP_WORDS]
    return list(dict.fromkeys(term for term in terms if len(term) > 1 and not _names_district(term)))[:6]


def known_topics(terms: Sequence[str]) -> List[str]:
    """Only the words that are common subjects. A freely worded question also holds verbs and feelings."""
    subjects = {word_root(word) for pair in _IN_MARATHI.items() for word in pair}
    return [term for term in terms if word_root(term) in subjects]


def names_outside_place(terms: Sequence[str]) -> bool:
    return any(term in OUTSIDE or word_root(term) in map(word_root, OUTSIDE.values()) for term in terms)


def _mentions(text: str, term: str) -> bool:
    return any(word_root(fold(word)).lower() in text for word in (term, _IN_MARATHI.get(term.lower(), term)))


def keep_on_subject(result: Dict[str, Any], query: str) -> Dict[str, Any]:
    """Drop search hits that miss the event or the outside place a question names, e.g. a protest in Delhi."""
    terms = known_topics(topic_terms(query))
    if not names_outside_place(terms) or not result.get("hits"):
        return result
    groups = [[term for term in terms if names_outside_place([term]) is outside] for outside in (True, False)]
    hits = []
    for hit in result["hits"]:
        text = fold(f"{hit.get('title') or ''} {hit.get('text') or hit.get('snippet') or ''}").lower()
        if all(any(_mentions(text, term) for term in group) for group in groups if group):
            hits.append(hit)
    return {**result, "hits": hits, "snippets": hits, "total_results": len(hits), "off_subject": " ".join(terms) if not hits else ""}


def word_root(term: str) -> str:
    """A topic word without its Marathi or Hindi case ending, e.g. पाणीपुरवठ for पाणीपुरवठ्याच्या.

    Search ranks by a four-letter stem, which is too loose for counting: it takes मुख्य for मुख्यमंत्री.
    """
    if not re.fullmatch(r"[\u0900-\u097F]+", term):
        return term
    root = re.sub(r"(?<=[\u0902\u093E-\u094C])(?:मधील|मध्ये|तील|साठी|च्या|चे|ची|चा|ला|ना|नी|ने|वर|त)$", "", term)
    root = re.sub(r"[\u0902\u093E-\u094D]+$", "", re.sub(r"\u094Dय[\u0902\u093E-\u094C]*$", "", root))
    return root if len(root) >= 3 else term


def args_for_question(query: str, principal: CopilotPrincipal, free_wording: bool = False) -> RecordsOverviewArgs:
    from eureka.copilot.intent_router import detect_chart_view, normalize_numerals

    query = normalize_numerals(query)
    lowered = query.lower()
    districts = extract_districts_from_query(query, principal)
    start, end = parse_period(query)
    if start is None and _ALL_TIME.search(lowered):
        start, end = date(2010, 1, 1), _today()
    if _HEATMAP.search(lowered):
        group = "heatmap"
    elif len(districts) != 1 and (_BY_DISTRICT.search(lowered) or not _OVER_TIME.search(lowered)):
        group = "district"
    else:
        group = "time"
    terms = topic_terms(query)
    return RecordsOverviewArgs(
        query=" ".join(known_topics(terms) if free_wording else terms), district_codes=districts, start=start, end=end, group=group,
        view=detect_chart_view(query),
    )


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), IST).astimezone(timezone.utc)


def _local_day(moment: datetime) -> date:
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(IST).date()


def _periods(start: date, end: date) -> Tuple[str, List[str]]:
    """The time step that suits a date range, and every step in it, so quiet periods show as zero."""
    days = (end - start).days + 1
    if days <= MAX_DAILY_DAYS:
        return "day", [(start + timedelta(days=offset)).isoformat() for offset in range(days)]
    if days <= MAX_MONTHLY_DAYS:
        first, last = start.year * 12 + start.month - 1, end.year * 12 + end.month - 1
        return "month", [f"{month // 12}-{month % 12 + 1:02d}" for month in range(first, last + 1)]
    return "year", [str(year) for year in range(start.year, end.year + 1)]


def tool_records_overview(principal: CopilotPrincipal, args: RecordsOverviewArgs, in_title: str = "") -> Dict[str, Any]:
    """Count official releases by district and date, and list the newest. `in_title` keeps releases whose title has that word."""
    as_of = datetime.now(timezone.utc).isoformat()
    requested = list(dict.fromkeys(code.upper() for code in args.district_codes))
    allowed, denied = resolve_allowed_districts(principal)
    for code in requested:
        denied = denied or resolve_allowed_districts(principal, district_code=code)[1]
    if denied:
        return {"error": "PERMISSION_DENIED", "message": denied, "as_of": as_of, "source_status": "live"}

    codes = requested or allowed
    conditions = [
        CanonicalEvent.status == CanonicalEventStatus.APPROVED.value,
        CanonicalEvent.verification_status == VerificationStatus.VERIFIED.value,
        select(EventSourceLink.id).where(
            EventSourceLink.canonical_event_id == CanonicalEvent.id, EventSourceLink.bound_by == MAHASAMVAD_BINDING,
        ).exists(),
    ]
    if codes is not None:
        conditions.append(CanonicalEvent.district_code.in_(codes))
    if in_title:
        conditions.append(CanonicalEvent.title.contains(in_title, autoescape=True))
    topics = [
        [word_root(word) for word in {fold(term), fold(_IN_MARATHI.get(term.lower(), term))}] for term in args.query.split()
    ]
    try:
        with sync_db_context() as session:
            if session.get_bind().dialect.name == "postgresql":
                search = literal_column("canonical_events.search_tsv")
                conditions += [or_(*(search.op("@@")(_prefix_query(word)) for word in words)) for words in topics]
            else:
                conditions += [
                    or_(*(
                        column.icontains(word, autoescape=True)
                        for word in words for column in (CanonicalEvent.title, CanonicalEvent.summary)
                    ))
                    for words in topics
                ]
            start, end = args.start, args.end or _today()
            rows = _read(session, conditions, start or end - timedelta(days=DEFAULT_DAYS - 1), end)
            if start is None and not rows:
                rows = _read(session, conditions, date(2010, 1, 1), end)
                start = min((day for _id, _code, day in rows), default=None)
            listed = _newest(session, [row[0] for row in rows[:LISTED]])
            loaded = bool(rows) or _any_release(session)
    except Exception as exc:
        logger.warning("Official releases could not be read: %s", type(exc).__name__)
        return {
            "error": "DATA_UNAVAILABLE", "message": "Official releases are currently unavailable.",
            "as_of": as_of, "source_status": "unavailable",
        }

    start = start or end - timedelta(days=DEFAULT_DAYS - 1)
    if rows:
        start = max(start, rows[-1][2].replace(day=1)) if (end - start).days > MAX_MONTHLY_DAYS else start
    step, periods = _periods(start, end)
    size = {"day": 10, "month": 7, "year": 4}[step]
    by_district = Counter(code for _id, code, _day in rows if code)
    cells = Counter((code, day.isoformat()[:size]) for _id, code, day in rows)
    by_period = Counter(day.isoformat()[:size] for _id, _code, day in rows)
    shown = codes if codes is not None else list(NAMES)
    ranked = sorted(shown, key=lambda code: (-by_district[code], code))
    return {
        "data": {
            "district_codes": requested, "topic": args.query, "start": start.isoformat(), "end": end.isoformat(),
            "step": step, "group": args.group, "total": len(rows), "loaded": loaded, "statewide": sum(1 for row in rows if not row[1]),
            "by_district": [
                {"district_code": code, "name_en": NAMES[code][0], "name_mr": NAMES[code][1], "count": by_district[code]}
                for code in ranked
            ],
            "by_period": [{"period": period, "count": by_period[period]} for period in periods],
            "cells": [[cells[(code, period)] for period in periods] for code in ranked],
            "hits": listed,
        },
        "view": args.view, "as_of": as_of, "source_status": "live",
    }


def _any_release(session: Any) -> bool:
    return session.scalar(select(EventSourceLink.id).where(EventSourceLink.bound_by == MAHASAMVAD_BINDING).limit(1)) is not None


def releases_loaded() -> bool:
    try:
        with sync_db_context() as session:
            return _any_release(session)
    except Exception as exc:
        logger.warning("Official releases could not be read: %s", type(exc).__name__)
        return False


def _read(session: Any, conditions: Sequence[Any], start: date, end: date) -> List[Tuple[Any, Optional[str], date]]:
    found = session.execute(
        select(CanonicalEvent.id, CanonicalEvent.district_code, CanonicalEvent.first_detected_at)
        .where(
            *conditions,
            CanonicalEvent.first_detected_at >= _midnight(start),
            CanonicalEvent.first_detected_at < _midnight(end + timedelta(days=1)),
        )
        .order_by(CanonicalEvent.first_detected_at.desc(), CanonicalEvent.id)
    )
    return [(event_id, code, _local_day(moment)) for event_id, code, moment in found]


def _newest(session: Any, ids: Sequence[Any]) -> List[Dict[str, Any]]:
    if not ids:
        return []
    rows = session.execute(
        select(CanonicalEvent, RawEvent.raw_metadata)
        .join(EventSourceLink, EventSourceLink.canonical_event_id == CanonicalEvent.id)
        .join(NormalizedRecord, NormalizedRecord.id == EventSourceLink.normalized_record_id)
        .join(RawEvent, RawEvent.id == NormalizedRecord.raw_event_id)
        .where(CanonicalEvent.id.in_(ids), EventSourceLink.bound_by == MAHASAMVAD_BINDING)
        .order_by(CanonicalEvent.first_detected_at.desc(), CanonicalEvent.id)
    )
    return [
        {
            "source_type": "canonical_events", "source_id": str(event.id), "title": event.title,
            "date": _local_day(event.first_detected_at).isoformat(), "district_code": event.district_code,
            "source_url": (metadata or {}).get("url"),
        }
        for event, metadata in rows
    ]


def wants_chart(query: str, args: RecordsOverviewArgs) -> bool:
    """Counts, comparisons and trends need a chart. A plain request for news is answered with the news."""
    lowered = query.lower()
    return args.view != "auto" or len(args.district_codes) > 1 or any(
        pattern.search(lowered) for pattern in (_BY_DISTRICT, _HEATMAP, _OVER_TIME, _COUNTS)
    )


def records_for_question(
    query: str, principal: CopilotPrincipal, free_wording: bool = False,
) -> Optional[Tuple[RecordsOverviewArgs, Dict[str, Any]]]:
    """The releases that answer a question, or None when none do and another tool should try."""
    from eureka.copilot.news import latest_news
    from eureka.copilot.policy_guardrail import drop_out_of_scope_excerpts

    args = args_for_question(query, principal, free_wording)
    result: Dict[str, Any] = {}
    if principal.role == UserRole.DG_STATE_ADMIN and args.district_codes and NOT_FILED.issuperset(args.district_codes):
        # Mumbai releases are filed as statewide. Their text always names Mumbai as the place of issue, so only titles count.
        result = tool_records_overview(principal, args.model_copy(update={"district_codes": []}), in_title="मुंबई")
        if (result.get("data") or {}).get("total"):
            result["data"]["mentions"] = args.district_codes
        else:
            result = {}
    result = result or tool_records_overview(principal, args)
    if result.get("error") == "DATA_UNAVAILABLE":
        return None
    if "error" in result:
        return args, result
    result["list_only"] = not wants_chart(query, args)
    news = latest_news(principal, args.district_codes, args.query, args.start, args.end) if result["list_only"] else []
    if not news and not result["data"]["total"] and (args.query or not result["data"]["loaded"]):
        return None
    result["data"]["news"] = news
    return args, drop_out_of_scope_excerpts(result, principal)


def add_records_when_unscored(
    result: Dict[str, Any], query: str, principal: CopilotPrincipal, district_codes: Sequence[str] = (),
) -> None:
    """Give a score answer the matching releases when none of its districts has a score."""
    data = result.get("data")
    if "error" in result or not isinstance(data, dict):
        return
    entries = data.get("districts") or data.get("comparison") or [data]
    if any(entry.get("composite_index") is not None for entry in entries if isinstance(entry, dict)):
        return
    args = args_for_question(query, principal)
    args.district_codes = list(district_codes) or args.district_codes
    # Only the words left over once score words are gone are a topic.
    args.query = " ".join(topic_terms(_SCORE_WORDS.sub(" ", query.lower())))
    args.group = "time" if len(args.district_codes) == 1 else "district"
    args.view = "auto"
    found = tool_records_overview(principal, args)
    unmatched = ""
    if args.query and not (found.get("data") or {}).get("total"):
        unmatched, args.query = args.query, ""
        found = tool_records_overview(principal, args)
    if (found.get("data") or {}).get("total"):
        from eureka.copilot.policy_guardrail import drop_out_of_scope_excerpts

        found["list_only"] = not wants_chart(query, args) and args.group == "time"
        found["asked_score"] = bool(_SCORE_WORDS.search(query.lower()))
        found["data"]["unmatched"] = unmatched
        result["records"] = drop_out_of_scope_excerpts(found, principal)


# Registered here because the retriever, which this module needs, itself imports the tool map.
COPILOT_TOOLS_MAP["records_overview"] = (RecordsOverviewArgs, tool_records_overview)
