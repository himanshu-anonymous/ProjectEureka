"""Answers about published grievance counts and official hoarding lists."""

import re
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

from eureka.copilot.hybrid_retriever import fold, resolve_allowed_districts
from eureka.copilot.records import NAMES, topic_terms
from eureka.copilot.tools import COPILOT_TOOLS_MAP, CopilotPrincipal, extract_districts_from_query
from eureka.copilot.viewspec import AnyComponentSpec, BarChartSpec, CalloutSpec, DataTableSpec, RecordListSpec, TextSpec
from eureka.models.enums import UserRole
from eureka.public_records import read_dataset

CHARTED = 10
LISTED = 15

_GRIEVANCES = re.compile(r"\b(?:grievances?|complaints?)\b|तक्रार\S*|शिकायत\S*")
_HOARDINGS = re.compile(r"\b(?:hoardings?|billboards?)\b|होर्डिंग\S*|होर्डींग\S*|जाहिरात फलक\S*")
# Counts by scheme, score or rebuttal, and comparisons over time, come from other tools.
_OTHER_SUBJECT = re.compile(
    r"\b(?:schemes?|yojana|matrix|scores?|index|sentiment|mood|rebuttals?|slas?|rumou?rs?|insurance|trend|forecast|news|profile|log|register|file)\b"
    r"|योजन\S*|विमा|बीमा|निर्देशांक|स्कोर|भावना|अफवा|अफ़वाह|बातम\S*|खंडन|मॅट्रिक्स|मैट्रिक्स"
)
_COUNT_WORDS = re.compile(
    r"\b(?:citizens?|public|people'?s?|portal|aaple|aple|sarkar|pending|resolved|unresolved|solved|open|closed|disposed|received|status|summary|"
    r"collectors?|collectorates?|zilla|parishad|zp|police|sp|offices?|departments?|department-?wise|wise|registered|filed|mira|bhayandar|"
    r"bhayander|mbmc|municipal|corporation|city|sites?|locations?|places?|size|sizes|put|up|located|installed|still|now|also|have|in|of|on|for|the|a|an|to|at)\b"
    r"|प्रलंबित|निकाली|लंबित|नागरिक\S*|पोर्टल\S*|विभाग\S*|कार्यालय\S*|पोलीस|पुलिस|जिल्हाधिकारी|परिषद\S*|मिरा|मीरा|भाईंदर\S*|भायंदर\S*|महानगरपालिक\S*|"
    r"ठिकाण\S*|आकार\S*|कुठे|कहाँ|कहां|लगे|लावले\S*|स्थिती|स्थिति|माहिती|जानकारी|नोंद\S*|प्राप्त|झाल्या|झालेल्या|हुई|हुए|द्या|दें|दो"
)
_DEPARTMENTS = re.compile(r"\bdepartments?\b|विभाग")

LABELS = {
    "en": {
        "state": "Across Maharashtra, the Aaple Sarkar portal shows {total} complaints: {resolved} resolved and {pending} still pending. {period}.",
        "department": "{name}: {total} complaints, {resolved} resolved and {pending} still pending. {period}.",
        "district": "{name}: {pending} of {total} complaints were pending in {period}.",
        "districts": "{pending} of {total} complaints were pending in {period}, across {n} districts. {top} had the most pending.",
        "no_district": "No published grievance figures are held for this area.",
        "by_department": "Pending complaints by department", "by_office": "Complaints by office", "by_district": "Pending complaints by district",
        "Department": "Department", "District": "District", "Office": "Office", "Total": "Total", "Resolved": "Resolved", "Pending": "Pending",
        "collector": "Collector", "zilla_parishad": "Zilla Parishad", "police": "Police",
        "hoardings": "The official list has {n} hoarding entries, all in Mira Bhayandar, Thane, for {period}. No official list is held for other cities.",
        "hoardings_match": "{n} entries on the Mira Bhayandar list match your question, for {period}.",
        "no_hoardings": "No official hoarding list is held for this area.",
        "hoarding_list": "Hoardings on the official list", "first": "Showing the first {n}.", "size": "{size} ft",
        "municipal": "Municipal land", "private": "Private land", "source": "Source: {source}, collected {collected}. {note}",
        "note": "These counts do not change the district scores.",
    },
    "mr": {
        "state": "आपले सरकार पोर्टलवर राज्यात एकूण {total} तक्रारी आहेत: {resolved} निकाली व {pending} प्रलंबित. {period}.",
        "department": "{name}: एकूण {total} तक्रारी, {resolved} निकाली व {pending} प्रलंबित. {period}.",
        "district": "{name}: {period} मध्ये {total} पैकी {pending} तक्रारी प्रलंबित होत्या.",
        "districts": "{period} मध्ये {n} जिल्ह्यांत {total} पैकी {pending} तक्रारी प्रलंबित होत्या. सर्वाधिक प्रलंबित: {top}.",
        "no_district": "या क्षेत्रासाठी तक्रारींची प्रकाशित आकडेवारी उपलब्ध नाही.",
        "by_department": "विभागनिहाय प्रलंबित तक्रारी", "by_office": "कार्यालयनिहाय तक्रारी", "by_district": "जिल्हानिहाय प्रलंबित तक्रारी",
        "Department": "विभाग", "District": "जिल्हा", "Office": "कार्यालय", "Total": "एकूण", "Resolved": "निकाली", "Pending": "प्रलंबित",
        "collector": "जिल्हाधिकारी", "zilla_parishad": "जिल्हा परिषद", "police": "पोलीस",
        "hoardings": "अधिकृत यादीत {n} होर्डिंग नोंदी आहेत. त्या सर्व मिरा भाईंदर, ठाणे येथील असून {period} च्या आहेत. इतर शहरांची अधिकृत यादी उपलब्ध नाही.",
        "hoardings_match": "मिरा भाईंदरच्या {period} च्या यादीत तुमच्या प्रश्नाशी जुळणाऱ्या {n} नोंदी आहेत.",
        "no_hoardings": "या क्षेत्रासाठी अधिकृत होर्डिंग यादी उपलब्ध नाही.",
        "hoarding_list": "अधिकृत यादीतील होर्डिंग", "first": "पहिल्या {n} नोंदी दाखवल्या आहेत.", "size": "{size} फूट",
        "municipal": "महापालिकेची जागा", "private": "खाजगी जागा", "source": "स्रोत: {source}, संकलन {collected}. {note}",
        "note": "ही आकडेवारी जिल्ह्यांच्या गुणांवर परिणाम करत नाही.",
    },
    "hi": {
        "state": "आपले सरकार पोर्टल पर पूरे राज्य में {total} शिकायतें हैं: {resolved} का समाधान हुआ और {pending} लंबित हैं। {period}.",
        "department": "{name}: कुल {total} शिकायतें, {resolved} का समाधान हुआ और {pending} लंबित हैं। {period}.",
        "district": "{name}: {period} में {total} में से {pending} शिकायतें लंबित थीं।",
        "districts": "{period} में {n} जिलों की {total} में से {pending} शिकायतें लंबित थीं। सबसे अधिक लंबित: {top}।",
        "no_district": "इस क्षेत्र के लिए शिकायतों के प्रकाशित आंकड़े उपलब्ध नहीं हैं।",
        "by_department": "विभागवार लंबित शिकायतें", "by_office": "कार्यालयवार शिकायतें", "by_district": "जिलेवार लंबित शिकायतें",
        "Department": "विभाग", "District": "जिला", "Office": "कार्यालय", "Total": "कुल", "Resolved": "समाधान", "Pending": "लंबित",
        "collector": "जिलाधिकारी", "zilla_parishad": "जिला परिषद", "police": "पुलिस",
        "hoardings": "आधिकारिक सूची में {n} होर्डिंग प्रविष्टियां हैं। सभी मीरा भाईंदर, ठाणे की और {period} की हैं। अन्य शहरों की आधिकारिक सूची उपलब्ध नहीं है।",
        "hoardings_match": "मीरा भाईंदर की {period} की सूची में आपके प्रश्न से मेल खाती {n} प्रविष्टियां हैं।",
        "no_hoardings": "इस क्षेत्र के लिए आधिकारिक होर्डिंग सूची उपलब्ध नहीं है।",
        "hoarding_list": "आधिकारिक सूची के होर्डिंग", "first": "पहली {n} प्रविष्टियां दिखाई गई हैं।", "size": "{size} फुट",
        "municipal": "नगरपालिका की जमीन", "private": "निजी जमीन", "source": "स्रोत: {source}, संकलन {collected}। {note}",
        "note": "ये आंकड़े जिलों के अंकों को प्रभावित नहीं करते।",
    },
}


class PublicRecordsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(pattern="^(grievances|hoardings)$", description="grievances or hoardings")
    district_codes: List[str] = Field(default_factory=list, max_length=36, description="Districts to include, e.g. MH-04")
    by_district: bool = Field(default=False, description="Compare districts instead of departments")
    department: str = Field(default="", max_length=100, description="One department, as the portal names it")
    place: str = Field(default="", max_length=100, description="Words of the place to find among the hoardings")


def _english_words(text: str) -> set:
    return {word for word in re.findall(r"[a-z]{4,}", text.lower())} - {"department", "development"}


def find_department(terms: List[str]) -> str:
    """The one department whose name holds every one of these words, or an empty string."""
    names = [row["department"] for row in read_dataset("grievances_by_department")["rows"]]
    found = [name for name in names if terms and set(terms) <= _english_words(name)]
    return found[0] if len(found) == 1 else ""


def tool_public_records(principal: CopilotPrincipal, args: PublicRecordsArgs) -> Dict[str, Any]:
    allowed, denied = resolve_allowed_districts(principal)
    for code in args.district_codes:
        denied = denied or resolve_allowed_districts(principal, district_code=code)[1]
    scope = args.district_codes or allowed
    if args.subject == "hoardings":
        data = read_dataset("hoardings", scope)
        words = [fold(word) for word in args.place.split()]
        data["rows"] = [row for row in data["rows"] if all(word in fold(row["place"]) for word in words)]
        data["source_url"] = data["source_urls"][0]
    elif args.district_codes or args.by_district:
        data = read_dataset("grievances_by_district", scope)
    else:
        data = read_dataset("grievances_by_department")
        if args.department:
            data["rows"] = [row for row in data["rows"] if row["department"] == args.department]
            data["total"] = data["rows"][0] if data["rows"] else data["total"]
    if denied:
        return {"error": "PERMISSION_DENIED", "message": denied, "as_of": data["collected"], "source_status": "live"}
    return {
        "data": {**data, "subject": args.subject, "district_codes": args.district_codes, "department": args.department, "place": args.place},
        "as_of": data["collected"], "source_status": "live",
    }


def public_records_for_question(query: str, principal: CopilotPrincipal) -> Optional[Tuple[PublicRecordsArgs, Dict[str, Any]]]:
    """The published figures that answer a question, or None when it asks for something they do not hold."""
    from eureka.copilot.records import _BY_DISTRICT

    lowered = query.lower()
    hoardings = bool(_HOARDINGS.search(lowered))
    if not (hoardings or _GRIEVANCES.search(lowered)) or _OTHER_SUBJECT.search(lowered):
        return None
    codes = extract_districts_from_query(query, principal)
    topic = topic_terms(_COUNT_WORDS.sub(" ", _HOARDINGS.sub(" ", _GRIEVANCES.sub(" ", lowered))))
    args = PublicRecordsArgs(subject="hoardings" if hoardings else "grievances", district_codes=codes)
    if hoardings:
        args.place = " ".join(topic)
    else:
        args.department = find_department(topic)
        if topic and (codes or not args.department):
            return None
        args.by_district = not args.department and (
            bool(_BY_DISTRICT.search(lowered)) or (principal.role != UserRole.DG_STATE_ADMIN and not _DEPARTMENTS.search(lowered))
        )
    result = tool_public_records(principal, args)
    if topic and hoardings and not (result.get("data") or {}).get("rows"):
        return None
    return args, result


def _number(value: int) -> str:
    """Indian digit grouping, e.g. 8,42,769."""
    text = str(value)
    head, tail = text[:-3], text[-3:]
    return f"{re.sub(r'(?<=[0-9])(?=(?:[0-9]{2})+$)', ',', head)},{tail}" if head else tail


def _place(code: str, language: str) -> str:
    return NAMES[code][1 if language == "mr" else 0] if code in NAMES else code


def _department_components(data: Dict[str, Any], labels: Dict[str, str], language: str) -> List[AnyComponentSpec]:
    numbers = {key: _number(data["total"][key]) for key in ("total", "resolved", "pending")}
    summary = labels["department" if data["department"] else "state"].format(name=data["department"], period=data["period"], **numbers)
    if data["department"]:
        return [CalloutSpec(type="info", message=summary)]
    ranked = sorted(data["rows"], key=lambda row: row["pending"], reverse=True)
    rows = [
        {labels["Department"]: row["department"], labels["Pending"]: row["pending"], labels["Resolved"]: row["resolved"], labels["Total"]: row["total"]}
        for row in ranked
    ]
    return [CalloutSpec(type="info", message=summary), BarChartSpec(
        title=labels["by_department"], x_key=labels["Department"], y_key=labels["Pending"], data=rows[:CHARTED], text_summary=summary,
        table_alternative=DataTableSpec(columns=list(rows[0]), rows=rows, caption=labels["by_department"]),
    )]


def _district_components(data: Dict[str, Any], labels: Dict[str, str], language: str) -> List[AnyComponentSpec]:
    if not data["rows"]:
        return [CalloutSpec(type="warning", message=labels["no_district"])]
    sums: Dict[str, List[int]] = {}
    for row in data["rows"]:
        entry = sums.setdefault(row["district_code"], [0, 0])
        entry[0] += row["pending"]
        entry[1] += row["total"]
    ranked = sorted(sums, key=lambda code: sums[code][0], reverse=True)
    numbers = {"pending": _number(sum(entry[0] for entry in sums.values())), "total": _number(sum(entry[1] for entry in sums.values()))}
    if len(ranked) == 1:
        summary = labels["district"].format(name=_place(ranked[0], language), period=data["period"], **numbers)
        rows = [{labels["Office"]: labels[row["office"]], labels["Pending"]: row["pending"], labels["Total"]: row["total"]} for row in data["rows"]]
        return [CalloutSpec(type="info", message=summary), DataTableSpec(columns=list(rows[0]), rows=rows, caption=labels["by_office"])]
    summary = labels["districts"].format(n=len(ranked), top=_place(ranked[0], language), period=data["period"], **numbers)
    rows = [{labels["District"]: _place(code, language), labels["Pending"]: sums[code][0], labels["Total"]: sums[code][1]} for code in ranked]
    return [CalloutSpec(type="info", message=summary), BarChartSpec(
        title=labels["by_district"], x_key=labels["District"], y_key=labels["Pending"], data=rows[:CHARTED], text_summary=summary,
        table_alternative=DataTableSpec(columns=list(rows[0]), rows=rows, caption=labels["by_district"]),
    )]


def _hoarding_components(data: Dict[str, Any], labels: Dict[str, str]) -> List[AnyComponentSpec]:
    if not data["rows"]:
        return [CalloutSpec(type="warning", message=labels["no_hoardings"])]
    key = "hoardings_match" if data["place"] else "hoardings"
    items = [
        {"title": row["place"], "detail": labels["size"].format(size=row["size_ft"]), "date": data["period"], "place": row["city"],
         "url": data["source_urls"][row["land"] == "private"], "note": labels[row["land"]]}
        for row in data["rows"][:LISTED]
    ]
    more = [TextSpec(content=labels["first"].format(n=LISTED))] if len(data["rows"]) > LISTED else []
    return [
        CalloutSpec(type="info", message=labels[key].format(n=len(data["rows"]), period=data["period"])),
        RecordListSpec(title=labels["hoarding_list"], items=items), *more,
    ]


def public_records_components(result: Dict[str, Any], language: str = "en") -> List[AnyComponentSpec]:
    data, labels = result["data"], LABELS.get(language, LABELS["en"])
    data = {**data, "period": data.get(f"period_{language}", data["period"])}
    if data["subject"] == "hoardings":
        parts = _hoarding_components(data, labels)
    elif "total" in data:
        parts = _department_components(data, labels, language)
    else:
        parts = _district_components(data, labels, language)
    source = labels["source"].format(source=data["source"], collected=data["collected"], note=labels["note"]).strip()
    return [*parts, TextSpec(content=source)] if data["rows"] else parts


def public_records_evidence(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """What the answer rests on, as evidence items."""
    common = {"source_table": "public_records", "source_url": data["source_url"]}
    if data["subject"] == "hoardings":
        return [{**common, "entity": f"{data['source']}, {data['period']}", "metric": "hoarding_entries", "value": len(data["rows"]), "source_id": "hoardings"}]
    if "total" in data:
        name = data["department"] or "Maharashtra"
        return [
            {**common, "entity": f"{name}, {data['period']}", "metric": f"{key}_grievances", "value": data["total"][key], "source_id": f"grievances:{key}"}
            for key in ("total", "resolved", "pending")
        ]
    return [
        {**common, "entity": f"{NAMES[row['district_code']][0]} {row['office']}, {data['period']}", "metric": "pending_grievances", "value": row["pending"],
         "source_id": f"grievances:{row['district_code']}:{row['office']}"}
        for row in data["rows"][:CHARTED]
    ]


COPILOT_TOOLS_MAP["public_records"] = (PublicRecordsArgs, tool_public_records)
