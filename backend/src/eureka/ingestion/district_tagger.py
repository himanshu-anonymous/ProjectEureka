"""Shared 36-district entity tagging helpers for multi-channel ingestion."""

from __future__ import annotations

import html
import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from eureka.copilot.entity_linking import link_entities
from eureka.core.exceptions import DataValidationError
from eureka.core.reference_data import DISTRICTS, DISTRICT_ALIASES, validate_district_code

_DISTRICT_CODE_RE = re.compile(r"\bMH[-_\s]?([0-3]?\d)\b", re.IGNORECASE)

# Devanagari inflectional suffixes attached directly to district/city/taluka stems in Marathi & Hindi.
_DEVANAGARI_INFLECTION_SUFFIX = (
    r"(?:ांमधील|ांमधून|ांमधला|ांमधली|ांसाठी|ांकडून|ांपासून|ांपर्यंत|ांवर|ांकडे|ांना|ांशी|ांनी|ांने|ांत|ांतील|"
    r"मध्ये|मधून|मधला|मधली|मधील|साठी|कडून|पासून|पर्यंत|सोबत|करिता|वासी|कर|तील|"
    r"च्या|चे|चा|ची|ला|ना|वर|वरून|कडे|ने|नी|शी|त|ी)?"
)

# Comprehensive multilingual (Marathi, Hindi, English) district, former-name, variant & taluka/city aliases.
# Every entry maps strictly to canonical MH-01..MH-36 from reference_data.DISTRICTS.
MULTILINGUAL_DISTRICT_CITY_ALIASES: Dict[str, Tuple[str, ...]] = {
    "MH-01": (
        "mumbai city", "mumbai", "bombay", "bombay city", "bmc", "crawford market", "shivaji park", "dharavi", "parel", "colaba", "byculla", "dadar",
        "worli", "nariman point", "mantralaya", "csmt", "churchgate", "matunga", "sion", "mahim",
        "मुंबई शहर", "मुंबई", "बंबई", "क्रॉफर्ड मार्केट", "शिवाजी पार्क", "धारावी", "परळ", "कुलाबा", "भायखळा", "दादर", "वरळी", "मंत्रालय", "चर्चगेट", "माटुंगा", "सायन",
    ),
    "MH-02": (
        "mumbai suburban", "andheri", "borivali", "kurla", "mulund", "ghatkopar", "chembur",
        "malad", "goregaon", "kandivali", "powai", "bandra", "santacruz", "vile parle", "bhandup", "dahisar", "deonar", "govandi", "mankhurd", "jogeshwari", "vikhroli",
        "मुंबई उपनगर", "अंधेरी", "बोरिवली", "कुर्ला", "मुलुंड", "घाटकोपर", "चेंबूर", "मालाड", "गोरेगाव",
        "कांदिवली", "पवई", "वांद्रे", "बांद्रा", "भांडुप", "दहिसर",
    ),
    "MH-03": (
        "palghar", "vasai", "virar", "vasai-virar", "dahanu", "boisar", "jawhar", "talasari",
        "wada", "vikramgad", "mokhada", "nalasopara",
        "पालघर", "पालघरात", "वसई", "विरार", "वसई-विरार", "डहाणू", "बोईसर", "जव्हार", "तलासरी",
        "विक्रमगड", "मोखाडा", "नालासोपारा",
    ),
    "MH-04": (
        "thane", "navi mumbai", "navimumbai", "kalyan", "dombivli", "kalyan-dombivli", "ulhasnagar", "bhiwandi",
        "mira-bhayandar", "mira bhayandar", "ambernath", "badlapur", "shahapur", "murbad", "vashi",
        "ठाणे", "ठाण्यात", "ठाण्यातील", "नवी मुंबई", "कल्याण-डोंबिवली", "कल्याण डोंबिवली", "कल्याण शहर",
        "कल्याण तालुका", "डोंबिवली", "उल्हासनगर", "भिवंडी", "मीरा-भाईंदर", "मीरा भाईंदर",
        "अंबरनाथ", "बदलापूर", "शहापूर", "मुरबाड", "वाशी",
    ),
    "MH-05": (
        "raigad", "alibag", "alibaug", "panvel", "kharghar", "pen", "roha", "mahad", "khopoli",
        "karjat", "uran", "murud", "shrivardhan", "mangaon", "tala", "poladpur", "khalapur",
        "रायगड", "रायगढ़", "अलिबाग", "पनवेल", "खारघर", "पेण", "रोहा", "महाड", "खोपोली",
        "कर्जत", "उरण", "मुरुड", "श्रीवर्धन", "माणगाव", "पोलादपूर", "खालापूर",
    ),
    "MH-06": (
        "ratnagiri", "chiplun", "dapoli", "guhagar", "rajapur", "sangameshwar", "lanja", "mandangad", "khed",
        "रत्नागिरी", "रत्नागिरीत", "चिपळूण", "दापोली", "गुहागर", "राजापूर", "संगमेश्वर", "लांजा", "मंडणगड",
    ),
    "MH-07": (
        "pune", "poona", "pimpri-chinchwad", "pimpri chinchwad", "pcmc", "baramati", "shirur",
        "junnar", "maval", "lonavala", "indapur", "daund", "bhor", "purandar", "rajgurunagar",
        "ambegaon", "mulshi", "velhe", "hinjewadi", "chakan",
        "पुणे", "पुण्यात", "पुण्यातील", "पुणेरी", "पुने", "पिंपरी-चिंचवड", "पिंपरी चिंचवड",
        "बारामती", "शिरूर", "जुन्नर", "मावळ", "लोणावळा", "इंदापूर", "दौंड", "भोर", "पुरंदर",
        "राजगुरुनगर", "आंबेगाव", "मुळशी", "वेल्हे", "हिंजवडी", "चाकण",
        "पिंपरी", "चिंचवड", "भोसरी", "आळंदी", "जेजुरी", "सासवड", "मंचर", "उरुळी", "uruli", "बाणेर", "बालेवाडी", "balewadi", "तळेगाव दाभाडे", "देहू",
        "alandi", "jejuri", "saswad", "manchar", "bhosari",
    ),
    "MH-08": (
        "satara", "karad", "wai", "phaltan", "mahabaleshwar", "panchgani", "koregaon", "patan",
        "khatav", "khandala", "jaoli", "vaduj",
        "सातारा", "सातार", "साताऱ्यात", "कराड", "वाई", "फलटण", "महाबळेश्वर", "पाचगणी", "पांचगणी",
        "कोरेगाव", "पाटण", "खटाव", "खंडाळा", "जावळी", "वडूज",
    ),
    "MH-09": (
        "solapur", "sholapur", "pandharpur", "barshi", "akkalkot", "sangola", "karmala", "madha",
        "malshiras", "mangalwedha", "mohol", "akluj",
        "सोलापूर", "सोलापुरात", "सोलापुर", "पंढरपूर", "बार्शी", "अक्कलकोट", "सांगोला", "करमाळा",
        "माढा", "माळशिरस", "मंगळवेढा", "मोहोळ", "अकलूज", "उजनी", "ujani",
    ),
    "MH-10": (
        "kolhapur", "ichalkaranji", "kagal", "gadhinglaj", "panhala", "shirol", "hatkanangale",
        "radhanagari", "ajara", "chandgad", "bhudargad", "shahuwadi", "jaysingpur",
        "कोल्हापूर", "कोल्हापुरात", "कोल्हापुर", "इचलकरंजी", "कागल", "गडहिंग्लज", "पन्हाळा",
        "शिरोळ", "हातकणंगले", "राधानगरी", "आजरा", "चंदगड", "भुदरगड", "शाहूवाडी", "जयसिंगपूर",
    ),
    "MH-11": (
        "sangli", "miraj", "islampur", "vita", "tasgaon", "jat", "palus", "shirala", "walwa",
        "kadegaon", "atpadi", "kavathe mahankal",
        "सांगली", "सांगलीत", "मिरज", "इस्लामपूर", "विटा", "तासगाव", "जत", "पलूस",
        "शिराळा", "वाळवा", "कडेगाव", "आटपाडी", "कवठे महांकाळ",
    ),
    "MH-12": (
        "sindhudurg", "kudal", "sawantwadi", "kankavli", "malvan", "vengurla", "devgad",
        "dodamarg", "vaibhavwadi", "oros",
        "सिंधुदुर्ग", "सिंद्धुदूर्ग", "सिंधुदुर्गात", "कुडाळ", "सावंतवाडी", "कणकवली", "मालवण",
        "वेंगुर्ला", "देवगड", "दोडामार्ग", "वैभववाडी", "ओरोस",
    ),
    "MH-13": (
        "latur", "udgir", "ausa", "nilanga", "ahmedpur", "chakur", "renapur", "deoni", "shirur anantpal", "jalkot",
        "लातूर", "लातूरात", "लातुर", "उदगीर", "औसा", "निलंगा", "अहमदपूर", "चाकूर", "रेणापूर", "देवणी", "जळकोट",
    ),
    "MH-14": (
        "dharashiv", "osmanabad", "tuljapur", "omerga", "umarga", "kalamb", "paranda", "bhoom", "lohara", "washi",
        "धाराशिव", "उस्मानाबाद", "तुळजापूर", "उमरगा", "कळंब", "परंडा", "भूम", "लोहारा", "वाशी",
    ),
    "MH-15": (
        "nanded", "kinwat", "degloor", "mukhed", "biloli", "hadgaon", "kandhar", "loha",
        "bhokar", "dharmabad", "mudkhed", "naigaon", "himayatnagar", "mahur",
        "नांदेड", "नांदेड़", "किनवट", "देगलूर", "मुखेड", "बिलोली", "हदगाव", "कंधार",
        "लोहा", "भोकर", "धर्माबाद", "मुदखेड", "नायगाव", "हिमायतनगर", "माहूर",
    ),
    "MH-16": (
        "hingoli", "basmath", "vasmat", "kalamnuri", "sengaon", "aundha nagnath",
        "हिंगोली", "हिंगोलीत", "वसमत", "बसमत", "कळमनुरी", "सेनगाव", "औंढा नागनाथ",
    ),
    "MH-17": (
        "chhatrapati sambhajinagar", "chhatrapati sambhaji nagar", "sambhajinagar", "aurangabad",
        "paithan", "vaijapur", "kannad", "sillod", "gangapur", "khuldabad", "phulambri", "soegaon", "waluj",
        "छत्रपती संभाजीनगर", "छत्रपति संभाजीनगर", "संभाजीनगर", "औरंगाबाद",
        "पैठण", "वैजापूर", "कन्नड", "सिल्लोड", "गंगापूर", "खुलताबाद", "फुलंब्री", "सोयगाव", "वाळूज",
    ),
    "MH-18": (
        "jalna", "ambad", "partur", "bhokardan", "ghansawangi", "jafrabad", "badnapur", "mantha",
        "जालना", "जालनामध्ये", "जालन्यात", "अंबड", "परतूर", "भोकरदन", "घनसावंगी", "जाफराबाद", "बदनापूर", "मंठा",
    ),
    "MH-19": (
        "parbhani", "jintur", "sailu", "selu", "gangakhed", "pathri", "purna", "manwath", "palam", "sonpeth",
        "परभणी", "परभणीत", "परभनी", "जिंतूर", "सेलू", "गंगाखेड", "पाथरी", "पूर्णा", "मानवत", "पालम", "सोनपेठ",
    ),
    "MH-20": (
        "beed", "bid", "parli", "parli vaijnath", "ambajogai", "georai", "majalgaon", "kaij",
        "ashti", "patoda", "dharur", "shirur kasar", "wadwani",
        "बीड", "बीड़", "परळी", "परळी वैजनाथ", "अंबाजोगाई", "गेवराई", "माजलगाव", "केज",
        "आष्टी", "पाटोदा", "धारूर", "वडवणी",
    ),
    "MH-21": (
        "nashik", "nasik", "malegaon", "igatpuri", "sinnar", "niphad", "yeola", "trimbakeshwar",
        "satana", "kalwan", "dindori", "manmad", "nandgaon", "chandwad", "baglan", "peth", "surgana", "deola",
        "नाशिक", "नासिक", "मालेगाव", "मालेगांव", "इगतपुरी", "सिन्नर", "निफाड", "येवला",
        "त्र्यंबकेश्वर", "सटाणा", "कळवण", "दिंडोरी", "मनमाड", "नांदगाव", "चांदवड", "बागलाण", "सुरगाणा", "देवळा",
        "ओझर", "पिंपळगाव बसवंत", "लासलगाव", "घोटी", "ozar", "lasalgaon", "pimpalgaon baswant",
    ),
    "MH-22": (
        "jalgaon", "bhusawal", "chalisgaon", "pachora", "amalner", "chopda", "jamner", "raver",
        "yawal", "erandol", "parola", "bodwad", "dharangaon", "bhadgaon", "muktainagar",
        "जळगाव", "जळगावात", "जळगांव", "जलगांव", "जलगाव",
        "भुसावळ", "चाळीसगाव", "पाचोरा", "अमळनेर", "चोपडा", "जामनेर", "रावेर",
        "यावल", "एरंडोल", "पारोळा", "बोदवड", "धरणगाव", "भडगाव", "मुक्ताईनगर",
    ),
    "MH-23": (
        "dhule", "dhulia", "shirpur", "sakri", "shindkheda", "dondaicha",
        "धुळे", "धुळ्यात", "धुले", "धुलिया", "शिरपूर", "साक्री", "शिंदखेडा", "दोंडाईचा", "पिंपळनेर", "दहिवेल", "सोनगीर",
    ),
    "MH-24": (
        "nandurbar", "shahada", "taloda", "akkalkuwa", "navapur", "dhadgaon", "akrani",
        "नंदुरबार", "नंदूरबार", "शहादा", "तळोदा", "अक्कलकुवा", "नवापूर", "धडगाव", "अक्राणी", "सारंगखेडा", "sarangkheda", "chetak festival",
    ),
    "MH-25": (
        "ahilyanagar", "ahmednagar", "ahmadnagar", "shirdi", "sangamner", "kopargaon", "shrirampur",
        "rahuri", "rahata", "shevgaon", "parner", "akole", "pathardi", "nevasa", "jamkhed", "shrigonda",
        "अहिल्यानगर", "आहिल्यानगर", "अहमदनगर", "शिर्डी", "संगमनेर", "कोपरगाव", "श्रीरामपूर",
        "राहुरी", "राहाता", "शेवगाव", "पारनेर", "अकोले", "पाथर्डी", "नेवासा", "जामखेड", "श्रीगोंदा", "कोपर्डी", "राळेगणसिद्धी", "शनिशिंगणापूर",
    ),
    "MH-26": (
        "amravati", "achalpur", "paratwada", "morshi", "warud", "daryapur", "anjangaon surji",
        "chandur railway", "chandur bazar", "chikhaldara", "melghat", "tiosa", "nandgaon khandeshwar", "bhatkuli", "dhamangaon",
        "अमरावती", "आमरावती", "अचलपूर", "परतवाडा", "मोर्शी", "वरुड", "दर्यापूर", "अंजनगाव सुर्जी",
        "चांदूर रेल्वे", "चांदूर बाजार", "चिखलदरा", "मेळघाट", "तिवसा", "भातकुली", "धामणगाव",
    ),
    "MH-27": (
        "buldhana", "buldana", "khamgaon", "shegaon", "malkapur", "chikhli", "mehkar", "lonar",
        "jalgaon jamod", "nandura", "motala", "sindkhed raja", "sangrampur", "deulgaon raja",
        "बुलढाणा", "बुलडाणा", "बुलदाना", "खामगाव", "शेगाव", "मलकापूर", "चिखली", "मेहकर",
        "लोणार", "जळगाव जामोद", "नांदुरा", "मोताळा", "सिंदखेड राजा", "संग्रामपूर", "देऊळगाव राजा",
    ),
    "MH-28": (
        "washim", "karanja", "risod", "mangrulpir", "manora", "malegaon washim",
        "वाशिम", "वाशीम", "कारंजा", "रिसोड", "मंगरूळपीर", "मानोरा",
    ),
    "MH-29": (
        "yavatmal", "yeotmal", "pusad", "wani", "digras", "umarkhed", "darwha", "pandharkawada",
        "arni", "ner", "ghatanji", "ralegaon", "kalamb yavatmal", "maregaon", "zari jamni", "babulgaon", "mahagaon",
        "यवतमाळ", "यवतमाल", "पुसद", "वणी", "दिग्रस", "उमरखेड", "दारव्हा", "पांढरकवडा",
        "आर्णी", "घाटंजी", "राळेगाव", "मारेगाव", "बाभूळगाव", "महागाव",
    ),
    "MH-30": (
        "akola", "akot", "balapur", "murtizapur", "patur", "telhara", "barshitakli",
        "अकोला", "आकोला", "अकोट", "बाळापूर", "मूर्तिजापूर", "पातूर", "तेल्हारा", "बार्शीटाकळी",
    ),
    "MH-31": (
        "nagpur", "kamptee", "hingna", "umred", "katol", "ramtek", "savner", "saoner",
        "narkhed", "kalmeshwar", "parseoni", "mauda", "kuhi", "bhiwapur",
        "नागपूर", "नागपुरात", "नागपुर", "कामठी", "हिंगणा", "उमरेड", "काटोल", "रामटेक",
        "सावनेर", "नरखेड", "कळमेश्वर", "पारशिवनी", "मौदा", "कुही", "भिवापूर",
    ),
    "MH-32": (
        "wardha", "hinganghat", "arvi", "pulgaon", "deoli", "seloo", "samudrapur", "karanja ghadge",
        "वर्धा", "वर्ध्यात", "हिंगणघाट", "आर्वी", "पुलगाव", "देवळी", "सेलू", "समुद्रपूर", "कारंजा घाडगे",
    ),
    "MH-33": (
        "bhandara", "tumsar", "sakoli", "pauni", "lakhani", "mohadi", "lakhandur",
        "भंडारा", "भंडाऱ्यात", "तुमसर", "साकोली", "पवनी", "लाखनी", "मोहाडी", "लाखांदूर",
    ),
    "MH-34": (
        "gondia", "gondiya", "tirora", "amgaon", "arjuni morgaon", "deori", "sadak arjuni", "salekasa", "goregaon gondia",
        "गोंदिया", "गोंदियात", "तिरोरा", "आमगाव", "अर्जुनी मोरगाव", "देवरी", "सडक अर्जुनी", "सालेकसा",
    ),
    "MH-35": (
        "gadchiroli", "aheri", "armori", "desaiganj", "wadsa", "chamorshi", "etapalli",
        "dhanora", "kurkheda", "sironcha", "bhamragad", "korchi", "mulchera",
        "गडचिरोली", "गडचिरोलीत", "अहेरी", "आरमोरी", "देसाईगंज", "वडसा", "चामोर्शी",
        "एटापल्ली", "धानोरा", "कुरखेडा", "सिरोंचा", "भामरागड", "कोरची", "मुलचेरा",
    ),
    "MH-36": (
        "chandrapur", "chanda", "ballarpur", "ballarshah", "warora", "bhadravati", "brahmapuri",
        "rajura", "chimur", "mul", "nagbhid", "gondpipri", "sindewahi", "sawali", "korpana", "jiwati", "pombhurna",
        "चंद्रपूर", "चंद्रपुरात", "चंद्रपुर", "बल्लारपूर", "बल्लारशाह", "वरोरा", "भद्रावती",
        "ब्रह्मपुरी", "राजुरा", "चिमूर", "नागभीड", "गोंडपिपरी", "सिंदेवाही", "सावली", "कोरपना",
    ),
}


def _is_devanagari(term: str) -> bool:
    return any("\u0900" <= ch <= "\u097F" for ch in term)


# Endings that follow a changed stem: नाशकात, पुण्याच्या, लातुरातील.
_OBLIQUE_SUFFIX = r"(?:ात|ातील|ातून|ातला|ातली|ाचा|ाची|ाचे|ाच्या|ाला|ाने|ासाठी|ाकडे|ाहून|ामध्ये|ामधील|ावर|ावरून|ाजवळ)"


def _oblique_stems(term: str) -> List[str]:
    """Stems a Marathi place name takes before an ending. Names of three letters or fewer are too close to other words."""
    if len(term) < 4 or " " in term or "-" in term or term == "अकोले":  # अकोल्यात means Akola
        return []
    if term == "नाशिक":
        return ["नाशक"]
    if term.endswith("रा"):
        return [term[:-2] + "ऱ्य", term[:-2] + "र्य"]
    if term.endswith(("ा", "े")):
        return [term[:-1] + "्य"]
    if term.endswith("ूर"):
        return [term[:-2] + "ुर", term]
    if "\u0915" <= term[-1] <= "\u0939" or term[-1] == "़":
        return [term]
    return []


def _compile_alias_patterns() -> List[Tuple[str, str, re.Pattern[str], int]]:
    """Compile boundary-safe patterns sorted longest-first so specific compound names win."""
    term_map: Dict[str, str] = {}

    for code, _div, name_en, name_mr, former in DISTRICTS:
        for raw in (name_en, name_mr, former):
            if raw and raw.strip():
                term_map.setdefault(raw.strip().lower(), code)

    for alias_text, code, _lang, _kind in DISTRICT_ALIASES:
        cleaned = alias_text.strip().lower()
        if cleaned:
            term_map.setdefault(cleaned, code)

    for code, aliases in MULTILINGUAL_DISTRICT_CITY_ALIASES.items():
        for alias in aliases:
            cleaned = alias.strip().lower()
            if cleaned:
                term_map.setdefault(cleaned, code)

    compiled: List[Tuple[str, str, re.Pattern[str], int]] = []
    # Longest aliases first so e.g. 'जळगाव जामोद' (MH-27) wins over 'जळगाव' (MH-22),
    # and 'नवी मुंबई' (MH-04) wins over 'मुंबई' (MH-01).
    for term, code in sorted(term_map.items(), key=lambda kv: (-len(kv[0]), kv[1], kv[0])):
        escaped = re.escape(term)
        if _is_devanagari(term):
            # Strict left Devanagari/word boundary; right allows only Marathi/Hindi case suffixes
            # when term is at least 3 chars, or strict word boundary for very short terms.
            right_boundary = (
                f"{_DEVANAGARI_INFLECTION_SUFFIX}(?![\\w\\u0900-\\u097F])"
                if len(term) >= 3
                else r"(?![\w\u0900-\u097F])"
            )
            stems = "|".join(re.escape(stem) for stem in _oblique_stems(term))
            changed = rf"|(?:{stems}){_OBLIQUE_SUFFIX}(?![\w\u0900-\u097F])" if stems else ""
            pattern = re.compile(rf"(?<![\w\u0900-\u097F])(?:{escaped}{right_boundary}{changed})")
        else:
            # Strict ASCII word boundaries (with optional possessive/plural "'s")
            pattern = re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?:'s)?(?![A-Za-z0-9_])", re.IGNORECASE)
        compiled.append((term, code, pattern, len(term)))
    return compiled


_ALIAS_PATTERNS: List[Tuple[str, str, re.Pattern[str], int]] = _compile_alias_patterns()


def _spans_overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def extract_district_codes_from_text(
    text: str,
    *,
    fallback_code: Optional[str] = None,
) -> List[str]:
    """Extract canonical MH-01..MH-36 district codes from multilingual text.

    Uses boundary-safe Marathi, Hindi, and English district/city/taluka alias
    matching alongside explicit MH-XX mentions, preventing false substring
    collisions across unrelated words or overlapping multi-word place names.
    """
    codes: List[str] = []
    seen = set()

    if text:
        norm_text = text.lower()
        candidates: List[Tuple[float, int, int, str]] = []
        matched_spans: List[Tuple[int, int]] = []

        for match in _DISTRICT_CODE_RE.finditer(text):
            try:
                canonical = validate_district_code(f"MH-{int(match.group(1)):02d}")
            except DataValidationError:
                continue
            candidates.append((1.2, match.start(), -len(match.group(0)), canonical))

        # Boundary-safe multilingual district/city/taluka matching (longest alias first).
        for term, code, pattern, term_len in _ALIAS_PATTERNS:
            for match in pattern.finditer(norm_text):
                start, end = match.span()
                if any(_spans_overlap(start, end, prev_s, prev_e) for prev_s, prev_e in matched_spans):
                    continue
                matched_spans.append((start, end))
                exact_token = match.group(0) == term
                score = 1.05 if exact_token else 0.98
                candidates.append((score, start, -term_len, code))

        # Include exact entity-linker district matches only when not already covered by a longer span.
        for linked in link_entities(text, fuzzy=False):
            if linked.category != "district" or linked.match_type != "exact":
                continue
            try:
                canonical = validate_district_code(linked.canonical_id)
            except DataValidationError:
                continue
            pos = norm_text.find(linked.matched_term.strip().lower())
            if pos >= 0:
                end = pos + len(linked.matched_term.strip())
                if any(_spans_overlap(pos, end, prev_s, prev_e) for prev_s, prev_e in matched_spans):
                    continue
            candidates.append(
                (linked.score, pos if pos >= 0 else len(norm_text), -len(linked.matched_term), canonical)
            )

        # Rank higher confidence first, then earliest occurrence in headline/text.
        candidates.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
        for _, _, _, canonical in candidates:
            if canonical not in seen:
                seen.add(canonical)
                codes.append(canonical)

    if not codes and fallback_code:
        try:
            canonical = validate_district_code(fallback_code)
            codes.append(canonical)
        except DataValidationError:
            pass

    return codes


def resolve_primary_district_code(
    text: str,
    *,
    explicit_code: Optional[str] = None,
    fallback_code: Optional[str] = None,
) -> Optional[str]:
    """Return the validated explicit district code or the first matched district."""
    if explicit_code:
        return validate_district_code(explicit_code)
    matched = extract_district_codes_from_text(text, fallback_code=fallback_code)
    return matched[0] if matched else None


# Words and names that are also places: English words, the accused Walmik Karad, and मंत्रालय (any ministry).
_WORDS_NOT_PLACES = re.compile(
    r"\b(?:arni|bid|jat|loha|ner|palam|pen|peth|tala|vita|wada|wai|wani|washi)\b"
    r"|\bwal\w+ karad\b|वाल्मी?ि?क(?:\s+अण्णा)?\s+कराड\S*|(?<!\S)मंत्रालय\S*"
    # The Kannada language, a Nashik crossroads and the state's High Court.
    r"|कन्नड(?=मध्ये|मधून|\s+भाष)|मुंबई\s+नाका|mumbai naka|(?:mumbai|bombay) high court|मुंबई\s+(?:उच्च\s+न्यायालय|हायकोर्ट)\S*"
    # "marathi news jalgaon" in an address is the edition that published the story.
    r"|\bmarathi news [a-z]+",
    re.IGNORECASE,
)
_MARKUP = re.compile(r"<[^>]*>")
_DATELINE = re.compile(r"^\W*([^:\n]{2,30}?)\s*:")
_LEAD_LENGTH = 250


def _places(text: str) -> List[str]:
    return extract_district_codes_from_text(_WORDS_NOT_PLACES.sub(" ", text))


def locate_story(title: str, summary: str = "", url: str = "") -> List[str]:
    """Districts a news story is about, from the clearest sign that names one.

    The headline comes first, then the web address, the place line and the opening lines. A place that
    is only mentioned later in the article does not count. Several districts mean a statewide story.
    """
    lead = " ".join(_MARKUP.sub(" ", html.unescape(html.unescape(summary or ""))).split())
    headline = " ".join((title or "").split())
    if lead.startswith(headline):
        lead = lead[len(headline):].strip()
    # Only the article's own name: a site's "nashik" section also carries Dhule and Jalgaon stories.
    address = re.sub(r"[_-]+", " ", urlsplit(url or "").path.rstrip("/").rpartition("/")[2])
    dateline = _DATELINE.match(lead)
    for text in (headline, address, dateline.group(1) if dateline else "", lead[:_LEAD_LENGTH]):
        codes = _places(text)
        # State news is filed from the capital, so a Mumbai place line alone does not make it a Mumbai story.
        if codes and not (codes == ["MH-01"] and text not in (headline, address) and "mumbai" not in (url or "").rpartition("/")[0]):
            return codes
    return []
