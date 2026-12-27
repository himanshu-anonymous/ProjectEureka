"""Read misspelt, Hinglish and Roman Marathi questions as the plain English the answer rules know.

Only words close to something Nirdeshak holds are changed. Numbers, dates, Devanagari and unknown words stay as typed.
The access and security checks still read the officer's own words as well.
"""

import logging
import re
from datetime import datetime, timezone
from functools import lru_cache
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Tuple

from eureka.copilot.records import OUTSIDE, TOWNS
from eureka.copilot.tools import ALIAS_TO_DISTRICT_CODE, extract_districts_from_query
from eureka.copilot.viewspec import HeadingSpec, TextSpec, ViewSpec
from eureka.core.reference_data import DISTRICTS

logger = logging.getLogger(__name__)

MAX_LENGTH = 400

# English words the answer rules look for. A misspelt word is moved to the nearest one.
_KNOWN = (
    "rumour rumours rumor rumors fake verified unverified percent percentage proportion share sentiment sentiments mood public "
    "opinion people news release releases press official announcement announcements announced event events headlines update updates "
    "district districts division ranking ranked leaderboard score scores index performance performing profile overview summary "
    "status breakdown trend forecast neighbour neighbours neighbor neighbors neighbouring neighboring border bordering borders adjacent "
    "highest lowest best worst bottom latest recent today yesterday month months "
    "protest protests accident accidents drought irrigation farmers farmer insurance electricity employment education health "
    "confirmed unconfirmed coverage misinformation angry unhappy ticket tickets verification scheme schemes grievance grievances complaint complaints weather temperature hotel hotels recipe cricket"
).split()

# Everyday words that sit one letter from a known word or a place name.
_ORDINARY = frozenset(
    "about above after again against almost along already also always among another answer around asked away back because become been "
    "before begin behind being below better between beyond both bring built call came cause chance change check children city clean "
    "clear close come common could count country cover current daily date days deal death details differ difference does doing done down "
    "during each early earlier east easy enough even evening ever every exact face fact fall falling family feed feel feels feeling fell "
    "file final find first five follow food force form four free from full gave general give given goes going good government great "
    "group grow growing half hand happen happened happening happy hard have head hear heard help here high higher home hope hour hours "
    "house human important improve improved improving indeed inside into issue issues just keep kind know known land large last late "
    "later latter lead learn least leave left less level life like line list little live local long look lose lost lower made main "
    "make many mark market matter media meet meeting member mention might mind minister minute missing money moon more morning most "
    "move much must name near need needs never next night none north nothing notice number office officer often once only open order "
    "other others over part party past pending period person phone place plan plane please point police poor position post power present "
    "previous price print problem program project provide question quick quickly rain rate rather reach read ready real really reason "
    "reasons region related report reports rest result results right rise rising road roads rule rural safe same save school second "
    "section seed seem seen send sense service seven several shape shop short should show side since single site situation small some "
    "someone something soon south space spread staff stage stand start state statement states station stay step still stop stories story "
    "street strong such support sure system table take talk tell than thank that their them then there these they thing things think "
    "this those though thought three through time times title together told tomorrow tone took total touch toward town train true trust "
    "truth turn under understand union unit until upon urban urgent used user using value various version very view village visit "
    "vote wait walk want wards warm watch water ways wear week weeks well went were west what whatever when where whether which while "
    "white whole whose will with within without woman women word work working works world worse would write wrong year years your"
    .split()
) | frozenset("false viral vital rival bead been bean beat beef beer punt puns tune june rune dune goon gone wash wars hang sting string satire later sakal pawar".split())

# Roman Hindi and Marathi words, by meaning. Spellings vary, so they are compared by sound (see _sound).
_MEANINGS: Dict[str, str] = {
    "rumours": "afvanchi afvancha afwah afwa afva afvah afwahe afwaye afwaein afvaein afwahein afwaon afwahon afavah",
    "fake": "jhuthi jhuti jhooti jhutha jhuthe khoti khotya khote khota farzi nakli banavat",
    "news": "khabar khabre khabar khabrein khabren khabaron khabaren batmi batmya batmyan batmyancha batmyanpaiki batmyampaiki khabron samachar samachaar vrutta bataami",
    "official": "adhikrut adhikrit shaskiya shasakiya sarkari",
    "press releases": "prasiddhipatrak prasiddhipatrake vidnyapti vigyapti",
    "announcements": "ghoshna ghoshana ghoshnaye ghoshnaen",
    "events": "karyakram karyakrm karykram ghatna ghatana ghadamodi ghadamodya",
    "happened": "ghadla ghadle ghadlay ghadlela",
    "verified": "pushti khatri verify verifyed varify varified satyapit padtalleli padtallelya padtalalelya padtalani padtal tapasleli tapaslelya pramanit",
    "how many": "kitne kitni kitna kitney kiti kitee kitike",
    "proportion": "praman pramaan",
    "share": "hissa hissaa vata",
    "percent": "takke takkey takka pratishat pratishath pratishatt pratisht takkevari",
    "mood": "mahaul mahol bhavna bhavana janbhavna janbhavana jan-bhavna janmat manobhav bhawna mudd",
    "opinion": "soch sochte sochti vichar rai raay matam",
    "angry mood": "naraj naraaz naraz narazgi naraji gussa gusse santapt ragavle raag",
    "happy mood": "khush khushi khus samadhani anandi santusht nakhush",
    "district": "jila jile jilla jille zila zile zilla jilha jilhe jilhyat jilhyacha jilhyachi jilhyache jilhyachya jilhyamadhe jilhyala jilhyatil jilhyatla jilon zilon jilhyancha jilhyat",
    "highest": "sabseupar unch",
    "most": "sarvadhik sarvat sabse jast jaast jyada zyada jyda zyda adhik jastit",
    "best": "accha achha acha achhi acchi ache acche changla changle changli changala uttam sarvottam behtar behtarin",
    "worst": "kharab vaait bekar bekaar",
    "bottom": "piche peeche pichhe pichhda picchda mage maage magasalela",
    "top": "aage aghadi aghadivar avval",
    "ranking": "kramvari kramwari kram rankingmadhe",
    "status": "haal halat haalat halaat sthiti sthithi paristhiti paristithi stithi isthiti",
    "information": "mahiti maahiti jankari jaankari janakari",
    "performance": "kamgiri kaamgiri pradarshan",
    "score": "gunank nirdeshank gun",
    "neighbouring": "pados padosi padosee bajuwale bajuvale bajuche bajucha padoshi shejari shejaril shejarche shejarchya shejarcha shejarchi lagun lagoon sate aaspaas aspaas aaspas ajubajuche ajubajula ajubaju",
    "border": "sima seema simela seemela simevar simawarti seemavarti hadd",
    "rising trend": "badh badha badhi badhta badhte badhti vadhat vadhla vadhle vadhli vadhtoy vadhte vadhtay vadhto vadhla vadhatoy sudhar sudhara sudharna sudharat sudhartoy sudhrat sudharla sudharto sudharte sudharla sudhra",
    "falling trend": "ghat ghata ghati ghatta ghatat ghatla ghatli ghatle ghatlay ghasarla ghasrat ghasartoy gir gira giri girta girti girraha girla utarla utarat ghasarat",
    "which": "kaunsa kaunse kaunsi konsa konse konsi konta konte konti kontya kontyaa kis kisme kismein kaun kon konache",
    "what": "kya kyaa kay kaay kai",
    "why": "kyu kyun kyon kyo ka-bar",
    "where": "kaha kahan kahaan kuthe kuthla kuthlya",
    "how is": "kaisa kaisi kaise kasa kashi kase",
    "today": "aaj aajchi aajchya aajche aajcha aajki",
    "now": "abhi aata sadhya sadhyachi sadhyacha filhal",
    "week": "hafte hafta haftey athavda athavdyat aathavda aathavdyat athvada athavadyat aathvadyat saptah",
    "month": "mahina mahine maheene mahinyat mahinyatil mahinyachya",
    "days": "dinon divas divsat divsaat divasat divsanchya",
    "last": "pichle pichhle pichle pichla magil maagil gelya gelya gelyaa",
    "latest": "taza taaza taja taji tazi tajya navin naveen nayi",
    "people": "log logon logo lok lokanchi lokancha lokanche lokanchya lokanna lokana lokaancha janta janata jantechi jantecha jantechya janteche nagrik nagarik",
    "water": "pani paani panyacha panyachi panyachya",
    "roads": "raste rasta rastyancha rastyanchi sadak sadke sadken",
    "farmers": "kisan kisaan kisano kisanon shetkari shetkaryancha shetkaryanchi shetkaryanchya shetkaryan",
    "electricity": "bijli bijlee vij veej",
    "protest": "andolan aandolan morcha",
    "accident": "apghat apghaat durghatna",
    "drought": "dushkal dushkaal sukha sookha",
    "schools": "shala shaala shalet",
    "insurance": "vima bima beema",
    "crop": "pik peek fasal",
    "weather": "mausam mosam havaman hawaman",
    "rain": "barish baarish paus paaus",
}
# Grammar with nothing to look up. Dropped only once the question is seen to be Roman Hindi or Marathi.
_GRAMMAR = frozenset(
    "hai hain he h ho hota hoti hote hoga hogi honge rahega rahegi ka ki ke ko kaa kii la na ne se par pe pr aur ani aani va bhi pan tar toh to jo wo woh ye yeh "
    "ahe aahe ahet aahet aahes ahey ahait ahat ti te cha chi che chya chyaa tya tyacha raha rahi rahe rha rhi rhe gaya gayi gaye gela geli gele "
    "zala zali zale zalay jhala jhali jhale jhalay hua hui hue batao bataiye batav bata btao sanga saang sang dikhao dikhaiye dikha dakhva "
    "dakhava dakhav do dya de dena karo kara kar karun mala mujhe muje mere hame aamhala apla aaplya apne apna sab sagla saglya sarva "
    "chal chalu suru vishayi baddal bare bara baare kahi kuch kuchh koni koi sathi saathi tak paryant aslele asleli asa ashi vat vatat vatte "
    "sangal chaallay chalay challay chalali tari nahi nahin".split()
)
# Chat shorthand, too short to correct by spelling.
_SHORT = {
    "hw": "how", "wat": "what", "wht": "what", "wich": "which", "whch": "which", "wats": "what is", "mod": "mood", "fak": "fake", "fke": "fake", "whr": "where", "nd": "and", "wid": "with", "upp": "up", "mny": "many", "nws": "news", "abt": "about",
    "pls": "please", "plz": "please", "ppl": "people", "dist": "district", "govt": "government", "pct": "percent", "tdy": "today", "yday": "yesterday",
}
_JOINED = re.compile(r"\b(aas|aju|aaju)[ -]+(paas|baju|baaju)\b", re.IGNORECASE)
_INSIDE = frozenset("me mein mai main madhe madhye madhey madhil madhli madhla madhle madhlya andar maadhe mdhe til atil".split())
_ENDING = re.compile(r"^(.{4,}?)(madh?ye|madhe|karanch[aeiy]a?|karanna|kar|madhil|madhla|madhlya|madhli|chya|cha|chi|che|la|til|at)$")
_CASE_ENDING = re.compile(r"(?:a?n)?(?:ch(?:a|i|e|ya)|na|ni|la)$")
_LATIN_WORD = re.compile(r"[A-Za-z]+(?:'[a-z]+)?")
_SENTENCE_WORDS = frozenset("in is are the of for on at and a an my any all per by how who whom has had was did it its do me to".split())


class Reading(NamedTuple):
    text: str
    changed: bool
    # Place names the officer may have meant, when one spelling fits several.
    choices: Tuple[str, ...] = ()
    choice_codes: Tuple[Optional[str], ...] = ()


def _sound(word: str) -> str:
    """One spelling for the many ways the same Hindi or Marathi word is typed."""
    word = word.lower().replace("ee", "i").replace("oo", "u").replace("w", "v").replace("ph", "f").replace("z", "j").replace("ck", "k")
    word = re.sub(r"(.)\1+", r"\1", word)
    word = re.sub(r"(?<=[bcdgjkpst])h", "", word)
    return re.sub(r"(?<=.{3})h$", "", word)


def _distance(a: str, b: str, limit: int) -> int:
    """Edits between two words, counting swapped neighbours as one. Returns limit + 1 when further apart."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    older: List[int] = []
    previous = list(range(len(b) + 1))
    for i, left in enumerate(a, 1):
        row = [i]
        for j, right in enumerate(b, 1):
            cost = min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (left != right))
            if i > 1 and j > 1 and left == b[j - 2] and a[i - 2] == right:
                cost = min(cost, older[j - 2] + 1)
            row.append(cost)
        if min(row) > limit:
            return limit + 1
        older, previous = previous, row
    return previous[-1]


@lru_cache(maxsize=1)
def _words_by_sound() -> Dict[str, str]:
    return {_sound(word): meaning for meaning, words in _MEANINGS.items() for word in words.split()}


@lru_cache(maxsize=1)
def _places() -> Dict[str, Tuple[str, Optional[str]]]:
    """Lower-case spelling -> (name to use, district code). Towns and places outside the state have no code."""
    found: Dict[str, Tuple[str, Optional[str]]] = {name: (name.title(), None) for name in (*TOWNS, *OUTSIDE) if len(name) >= 4}
    english = {row[0]: row[2] for row in DISTRICTS}
    for alias, code in ALIAS_TO_DISTRICT_CODE.items():
        alias = alias.lower()
        if alias.isascii() and alias.isalpha() and len(alias) >= 4 and alias != "nagar":
            keep_alias = alias == "mumbai" or alias not in english[code].lower()
            found[alias] = (alias.title() if keep_alias else english[code], code)
            if alias.endswith("gaon"):
                found[f"{alias[:-2]}v"] = found[alias]
    found["sambhajinagar"] = (english["MH-17"], "MH-17")
    return found


@lru_cache(maxsize=1)
def _known_words() -> FrozenSet[str]:
    return frozenset(_KNOWN) | _ORDINARY | _SENTENCE_WORDS


def _bones(word: str) -> str:
    return re.sub(r"[aeiouy]", "", word)


def _nearest_places(word: str) -> List[Tuple[str, Optional[str]]]:
    """The place a misspelt word names, or several when it fits more than one district."""
    limit = 1 if len(word) <= 5 else 2
    best: Dict[Tuple[str, Optional[str]], Tuple[int, bool]] = {}
    for spelling, place in _places().items():
        if spelling[0] != word[0] and len(spelling) < 6:
            continue
        same_bones = _bones(spelling) == _bones(word)
        gap = _distance(word, spelling, 3 if same_bones else 2)
        if gap <= (3 if same_bones else 2):
            candidate = (min(gap, 2), not same_bones)
            best[place] = min(best.get(place, candidate), candidate)
    if not best:
        return []
    ranked = sorted(best.items(), key=lambda item: item[1])
    (first, (gap, other_bones)), rest = ranked[0], ranked[1:]
    # Two edits are trusted only when the consonants agree, or paneer would become Panvel.
    if gap > limit or (gap == 2 and other_bones and len(word) < 8):
        return []
    rivals = [place for place, (other_gap, _) in rest if other_gap <= gap + 1 and place[1] and place[1] != first[1]]
    only_doubled = re.sub(r"(.)\1+", r"\1", word) == re.sub(r"(.)\1+", r"\1", first[0].lower())
    return [first] if only_doubled else [first, *rivals[:2]]


def _nearest(word: str, targets: Tuple[str, ...], limit: int = 2) -> Optional[str]:
    if len(word) < 4:
        return None
    limit = 1 if len(word) <= 6 else limit
    near = [(gap, target) for target in targets if target[0] == word[0] and (gap := _distance(word, target, limit)) <= limit]
    return min(near, key=lambda item: item[0])[1] if near else None


def _ordinary_slip(word: str) -> Optional[str]:
    """An everyday word with swapped letters or a wrongly doubled one. Looser matches could change a person's name."""
    single = re.sub(r"(.)\1+", r"\1", word)
    for target in sorted(_ORDINARY):
        if re.sub(r"(.)\1+", r"\1", target) == single or (sorted(target) == sorted(word) and _distance(word, target, 1) == 1):
            return target
    return None


def _names_a_district(word: str) -> bool:
    return bool(extract_districts_from_query(word))


def _read_word(word: str, romanised: bool) -> Tuple[Optional[str], List[Tuple[str, Optional[str]]]]:
    """Return (replacement, possible places). None keeps the word as typed."""
    lowered = word.lower()
    if lowered in _SHORT:
        return _SHORT[lowered], []
    if romanised and lowered in _INSIDE:
        return "in", []
    if romanised and lowered in _GRAMMAR:
        return "", []
    if lowered in _known_words():
        return None, []
    if place := _places().get(lowered):
        return (place[0] if place[1] and not _names_a_district(lowered) else None), []
    sounds = _words_by_sound()
    if len(lowered) >= 3 and (meaning := sounds.get(_sound(lowered))) and (romanised or len(lowered) >= 4):
        return meaning, []
    if (bare := _CASE_ENDING.sub("", lowered)) != lowered and len(bare) >= 4 and (meaning := sounds.get(_sound(bare))):
        return meaning, []
    if len(lowered) < 4 or _names_a_district(lowered):
        return None, []
    places = _nearest_places(lowered)
    known = _nearest(lowered, tuple(_KNOWN))
    if places and not (known and _distance(lowered, known, 2) < _distance(lowered, places[0][0].lower(), 2)):
        return (places[0][0] if len(places) == 1 else None), places
    if known:
        return known, []
    if (ending := _ENDING.match(lowered)) and len(ending[1]) >= 6 and (stem := _nearest_places(ending[1])):
        return (f"{stem[0][0]} in" if len(stem) == 1 else None), stem
    if len(lowered) >= 5 and (heard := _nearest(_sound(lowered), tuple(sounds), limit=1)):
        if len(heard) >= 7 or _bones(heard) == _bones(_sound(lowered)):
            return sounds[heard], []
    if not romanised and (plain := _ordinary_slip(lowered)):
        return plain, []
    return None, []


def _is_romanised(words: List[str]) -> bool:
    """Whether the question is typed in Roman Hindi or Marathi, judged on words English does not use."""
    sounds, english = _words_by_sound(), _known_words()
    english_too = {"to", "do", "he", "h", "me", "main", "par", "sang", "bare", "bara", "pan", "tar", "the", "jo", "sab", "de", "la", "na", "se", "kar"}
    return any(
        word in (_GRAMMAR | _INSIDE) - english_too or (len(word) >= 3 and word not in english and word not in _places() and _sound(word) in sounds)
        for word in words
    )


@lru_cache(maxsize=1024)
def normalize_question(query: str) -> Reading:
    """The question in words the answer rules know. Any failure leaves it exactly as typed."""
    try:
        return _normalize(query)
    except Exception:
        logger.exception("The question could not be normalized, so it is used as typed")
        return Reading(query, False)


def _normalize(query: str) -> Reading:
    if len(query) > MAX_LENGTH:
        return Reading(query, False)
    query = _JOINED.sub("aaspaas", query)
    romanised = _is_romanised([match.group().lower() for match in _LATIN_WORD.finditer(query)])
    choices: List[Tuple[str, Optional[str]]] = []
    pieces: List[str] = []
    end, changed = 0, False
    for match in _LATIN_WORD.finditer(query):
        joined = (match.start() and query[match.start() - 1] in "-_/.@0123456789") or query[match.end():match.end() + 1] in tuple("-_/@0123456789")
        replacement, places = (None, []) if joined else _read_word(match.group(), romanised)
        if len(places) > 1 and not choices:
            choices = places
        pieces.append(query[end:match.start()])
        pieces.append(match.group() if replacement is None else replacement)
        changed |= replacement is not None
        end = match.end()
    if not changed and not choices:
        return Reading(query, False)
    text = re.sub(r"\s+([?.!,])", r"\1", " ".join("".join([*pieces, query[end:]]).split()))
    text = re.sub(r"\b(\w+)(?: \1\b)+", r"\1", text)
    text = re.sub(r"\b(?:most )(best|worst|top|bottom)\b", r"\1", text)
    if not text or not set(extract_districts_from_query(query)) <= set(extract_districts_from_query(text)):
        return Reading(query, False)
    return Reading(text, text != query, tuple(name for name, _ in choices), tuple(code for _, code in choices))


def with_choice(query: str, name: str) -> str:
    """The question again with its unclear place name replaced by one the officer can pick."""
    for match in _LATIN_WORD.finditer(query):
        if len(_read_word(match.group(), _is_romanised(query.lower().split()))[1]) > 1:
            return normalize_question(query[:match.start()] + name + query[match.end():]).text
    return f"{query} {name}"


def ask_which_place(names: List[str], language: str) -> Tuple[str, ViewSpec]:
    """Ask the officer which place was meant, with no data in the reply."""
    joiner, message = {
        "mr": (" किंवा ", "ठिकाणाचे नाव स्पष्ट झाले नाही. तुम्हाला {} म्हणायचे आहे का? कृपया खाली निवडा."),
        "hi": (" या ", "जगह का नाम स्पष्ट नहीं हुआ। क्या आपका मतलब {} है? कृपया नीचे चुनें।"),
    }.get(language, (" or ", "I could not tell which place you meant. Did you mean {}? Please pick one below."))
    text = message.format(joiner.join(names))
    title = {"mr": "कोणते ठिकाण?", "hi": "कौन सी जगह?"}.get(language, "Which place?")
    view = ViewSpec(
        title=title, as_of=datetime.now(timezone.utc).isoformat(), source_status="live", fallback=False,
        components=[HeadingSpec(level=2, text=title), TextSpec(content=text)],
    )
    return text, view
