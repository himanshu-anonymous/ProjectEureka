"""Turns official-release counts into charts chosen from the shape of the data."""

import re
from collections import Counter
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from eureka.copilot.viewspec import (
    AnyComponentSpec, BarChartSpec, CalloutSpec, DataTableSpec, HeadingSpec, HeatmapSpec, KpiCardSpec, LineChartSpec,
    MapViewSpec, PieChartSpec, RecordListSpec, TextSpec, _build_categorical_chart,
)
from eureka.copilot.records import NAMES, NOT_FILED
from eureka.core.reference_data import DISTRICTS

MAX_SHARES = 5
MAX_BARS = 10
# Fewer headlines than this say little about a district's mood.
FEW_HEADLINES = 10
LISTED_ANSWER = 5

_LABELS = {
    "en": {
        "heading": "Official releases", "releases": "Releases", "district": "District", "period": "Period", "date": "Date",
        "title": "Title", "statewide": "Statewide", "area": "your area", "maharashtra": "Maharashtra", "other": "Other", "latest": "Latest releases",
        "map": "Releases by district", "top": "Districts with the most releases", "share": "Share of releases",
        "day": "Releases per day", "month": "Releases per month", "year": "Releases per year", "heat": "Releases by district and month",
        "none": "No official releases were found for {place}{topic}, {span}.",
        "unmatched": "No release mentions “{topic}”, so all are shown.",
        "not_filed": "The official portal files Mumbai news as statewide, not under a district.",
        "total": "{total} official releases for {place}{topic}, {span}.", "topic": " about “{topic}”",
        "statewide_note": "{n} are statewide and name no single district.", "lead": "Most: {names}.", "peak": "Busiest: {period} ({count}).",
        "unscored": "No performance score yet. Official releases are shown instead.",
        "mention": "{total} official releases name {place} in the title{topic}, {span}.",
        "news": "Collected news", "unverified": "Unverified", "sample": "Sample",
        "news_only": "No official release was found for {place}{topic}. These are collected headlines.",
        "tone_title": "Headlines by tone", "headlines": "Headlines", "tone_day": "Tone of headlines per day",
        "negative": "Negative", "neutral": "Neutral", "positive": "Positive",
        "tone": "{lead}: {n} of {total} news headlines for {place}{topic}, {span}. Negative {negative}, neutral {neutral}, positive {positive}.",
        "lead_negative": "Mostly negative", "lead_neutral": "Mostly neutral", "lead_positive": "Mostly positive", "lead_mixed": "Mixed",
        "few": "Too few headlines to judge the public mood: only {total} for {place}{topic}, {span}. Negative {negative}, neutral {neutral}, positive {positive}.",
        "tagged": "A program tagged the tone and can be wrong. {unverified} of these headlines are unverified.",
        "why_negative": "Negative headlines", "why_neutral": "Neutral headlines", "why_positive": "Positive headlines",
        "no_tone": "No news you can see shows the public mood for {place}{topic}, {span}.",
        "results": "What the records say", "only_samples": "Only sample events match. They are not real news.",
        "whole": "For all of {place}: {total} headlines, negative {negative}, neutral {neutral}, positive {positive}.",
        "no_town": "No headline names “{topic}”, so this is the mood for all of {place}.",
        "no_effect": "These records name the event. They do not measure its effect on Maharashtra.",
        "share": "{verified} of {headlines} collected headlines for {place} are verified ({percent}%), {span}.",
        "share_none": "No collected headlines were found for {place}, {span}.",
        "share_own": "{verified} verified headlines were found for {place}, {span}. Only state administrators can see how many are unverified.",
        "share_releases": "The official portal also published {releases} releases. These come from DGIPR and count as verified.",
        "kind": "Kind",
        "count": "Count",
        "verified": "Verified headlines",
        "releases_row": "Official releases",
        "rumours": "Rumour tickets",
        "open_none": "No open rumour tickets for {place}.",
        "open": "{total} open rumour tickets for {place}. {late} are past the 90-minute limit.",
        "most": "Most: {names}.",
        "all_sample": "These are sample tickets, not real reports.",
        "some_sample": "{n} of these are sample tickets, not real reports.",
        "by_district": "Open tickets by district",
        "by_urgency": "Open tickets by time left",
        "claim": "Claim",
        "left": "Time left",
        "state": "State",
        "ticket": "Ticket",
        "BREACHED": "Past limit",
        "AT_RISK": "Under 20 minutes",
        "WATCH": "Under 50 minutes",
        "ON_TRACK": "On time",
    },
    "mr": {
        "heading": "अधिकृत बातम्या", "releases": "बातम्या", "district": "जिल्हा", "period": "कालावधी", "date": "दिनांक",
        "title": "शीर्षक", "statewide": "राज्यस्तरीय", "area": "आपले कार्यक्षेत्र", "maharashtra": "महाराष्ट्र", "other": "इतर", "latest": "ताज्या अधिकृत बातम्या",
        "map": "जिल्हानिहाय बातम्या", "top": "सर्वाधिक बातम्या असलेले जिल्हे", "share": "बातम्यांचा वाटा",
        "day": "दररोजच्या बातम्या", "month": "दरमहा बातम्या", "year": "दरवर्षीच्या बातम्या", "heat": "जिल्हा आणि कालावधीनुसार बातम्या",
        "none": "{place}{topic}, {span}: अधिकृत बातम्या आढळल्या नाहीत.",
        "unmatched": "“{topic}” चा उल्लेख असलेली बातमी आढळली नाही, म्हणून सर्व बातम्या दाखवल्या आहेत.",
        "not_filed": "अधिकृत संकेतस्थळावर मुंबईच्या बातम्या जिल्ह्याऐवजी राज्यस्तरीय म्हणून नोंदवल्या जातात.",
        "total": "{place}{topic}, {span}: {total} अधिकृत बातम्या.", "topic": " – “{topic}”",
        "statewide_note": "त्यांपैकी {n} राज्यस्तरीय आहेत.", "lead": "सर्वाधिक: {names}.", "peak": "सर्वाधिक बातम्यांचा कालावधी: {period} ({count}).",
        "unscored": "गुणांकन अद्याप उपलब्ध नाही. त्याऐवजी अधिकृत बातम्या दाखवल्या आहेत.",
        "mention": "{place}{topic}, {span}: {total} अधिकृत बातम्यांच्या शीर्षकात उल्लेख.",
        "news": "संकलित बातम्या", "unverified": "अपडताळलेली", "sample": "नमुना",
        "news_only": "{place}{topic}: अधिकृत बातमी आढळली नाही. या संकलित बातम्या आहेत.",
        "tone_title": "बातम्यांचा सूर", "headlines": "बातम्या", "tone_day": "दररोजच्या बातम्यांचा सूर",
        "negative": "नकारात्मक", "neutral": "तटस्थ", "positive": "सकारात्मक",
        "tone": "{lead}: {place}{topic}, {span} मधील {total} पैकी {n} बातम्या. नकारात्मक {negative}, तटस्थ {neutral}, सकारात्मक {positive}.",
        "lead_negative": "बहुतांश नकारात्मक", "lead_neutral": "बहुतांश तटस्थ", "lead_positive": "बहुतांश सकारात्मक", "lead_mixed": "संमिश्र",
        "few": "जनभावना ठरवण्यासाठी बातम्या खूप कमी आहेत: {place}{topic}, {span} मध्ये फक्त {total}. नकारात्मक {negative}, तटस्थ {neutral}, सकारात्मक {positive}.",
        "tagged": "सूर संगणक प्रणालीने ठरवला आहे आणि तो चुकू शकतो. यांपैकी {unverified} बातम्या अपडताळलेल्या आहेत.",
        "why_negative": "नकारात्मक बातम्या", "why_neutral": "तटस्थ बातम्या", "why_positive": "सकारात्मक बातम्या",
        "no_tone": "{place}{topic}, {span}: जनभावना दर्शवणारी बातमी उपलब्ध नाही.",
        "results": "नोंदींनुसार माहिती", "only_samples": "फक्त नमुना घटना जुळतात. त्या खऱ्या बातम्या नाहीत.",
        "whole": "संपूर्ण {place} जिल्ह्यासाठी: {total} बातम्या, नकारात्मक {negative}, तटस्थ {neutral}, सकारात्मक {positive}.",
        "no_town": "“{topic}” चा उल्लेख असलेली बातमी आढळली नाही, म्हणून संपूर्ण {place} जिल्ह्याची जनभावना दाखवली आहे.",
        "no_effect": "या नोंदींमध्ये घटनेचा उल्लेख आहे. महाराष्ट्रावर झालेला परिणाम त्यांत मोजलेला नाही.",
        "share": "{place}, {span}: {headlines} पैकी {verified} संकलित बातम्या पडताळलेल्या आहेत ({percent}%).",
        "share_none": "{place}, {span}: संकलित बातम्या आढळल्या नाहीत.",
        "share_own": "{place}, {span}: {verified} पडताळलेल्या बातम्या आढळल्या. अपडताळलेल्या बातम्यांची संख्या फक्त राज्य प्रशासकांना दिसते.",
        "share_releases": "अधिकृत संकेतस्थळावर {releases} बातम्याही प्रसिद्ध झाल्या. त्या DGIPR च्या असल्याने पडताळलेल्या मानल्या जातात.",
        "kind": "प्रकार",
        "count": "संख्या",
        "verified": "पडताळलेल्या बातम्या",
        "releases_row": "अधिकृत बातम्या",
        "rumours": "अफवा तिकिटे",
        "open_none": "{place}: एकही अफवा तिकीट प्रलंबित नाही.",
        "open": "{place}: {total} अफवा तिकिटे प्रलंबित. त्यांपैकी {late} ची ९० मिनिटांची मुदत संपली आहे.",
        "most": "सर्वाधिक: {names}.",
        "all_sample": "ही नमुना तिकिटे आहेत, खऱ्या तक्रारी नाहीत.",
        "some_sample": "यांपैकी {n} नमुना तिकिटे आहेत, खऱ्या तक्रारी नाहीत.",
        "by_district": "जिल्हानिहाय प्रलंबित तिकिटे",
        "by_urgency": "उरलेल्या वेळेनुसार तिकिटे",
        "claim": "दावा",
        "left": "उरलेला वेळ",
        "state": "स्थिती",
        "ticket": "तिकीट",
        "BREACHED": "मुदत संपली",
        "AT_RISK": "२० मिनिटांपेक्षा कमी",
        "WATCH": "५० मिनिटांपेक्षा कमी",
        "ON_TRACK": "वेळेत",
    },
    "hi": {
        "heading": "आधिकारिक समाचार", "releases": "समाचार", "district": "ज़िला", "period": "अवधि", "date": "दिनांक",
        "title": "शीर्षक", "statewide": "राज्यस्तरीय", "area": "आपका कार्यक्षेत्र", "maharashtra": "महाराष्ट्र", "other": "अन्य", "latest": "ताज़ा आधिकारिक समाचार",
        "map": "ज़िलेवार समाचार", "top": "सबसे अधिक समाचार वाले ज़िले", "share": "समाचारों का हिस्सा",
        "day": "प्रतिदिन समाचार", "month": "प्रति माह समाचार", "year": "प्रति वर्ष समाचार", "heat": "ज़िले और अवधि के अनुसार समाचार",
        "none": "{place}{topic}, {span}: कोई आधिकारिक समाचार नहीं मिला।",
        "unmatched": "“{topic}” का उल्लेख करने वाला कोई समाचार नहीं मिला, इसलिए सभी समाचार दिखाए गए हैं।",
        "not_filed": "आधिकारिक पोर्टल पर मुंबई के समाचार ज़िले के बजाय राज्यस्तरीय श्रेणी में दर्ज होते हैं।",
        "total": "{place}{topic}, {span}: {total} आधिकारिक समाचार।", "topic": " – “{topic}”",
        "statewide_note": "इनमें से {n} राज्यस्तरीय हैं।", "lead": "सबसे अधिक: {names}।", "peak": "सबसे व्यस्त अवधि: {period} ({count})।",
        "unscored": "स्कोर अभी उपलब्ध नहीं है। इसके बजाय आधिकारिक समाचार दिखाए गए हैं।",
        "mention": "{place}{topic}, {span}: {total} आधिकारिक समाचारों के शीर्षक में उल्लेख।",
        "news": "एकत्रित समाचार", "unverified": "असत्यापित", "sample": "नमूना",
        "news_only": "{place}{topic}: कोई आधिकारिक समाचार नहीं मिला। ये एकत्रित समाचार हैं।",
        "tone_title": "समाचारों का रुख", "headlines": "समाचार", "tone_day": "प्रतिदिन समाचारों का रुख",
        "negative": "नकारात्मक", "neutral": "तटस्थ", "positive": "सकारात्मक",
        "tone": "{lead}: {place}{topic}, {span} के {total} में से {n} समाचार। नकारात्मक {negative}, तटस्थ {neutral}, सकारात्मक {positive}।",
        "lead_negative": "अधिकतर नकारात्मक", "lead_neutral": "अधिकतर तटस्थ", "lead_positive": "अधिकतर सकारात्मक", "lead_mixed": "मिला-जुला",
        "few": "जनभावना बताने के लिए समाचार बहुत कम हैं: {place}{topic}, {span} में केवल {total}। नकारात्मक {negative}, तटस्थ {neutral}, सकारात्मक {positive}।",
        "tagged": "रुख एक प्रोग्राम ने तय किया है और गलत हो सकता है। इनमें से {unverified} समाचार असत्यापित हैं।",
        "why_negative": "नकारात्मक समाचार", "why_neutral": "तटस्थ समाचार", "why_positive": "सकारात्मक समाचार",
        "no_tone": "{place}{topic}, {span}: जनभावना दिखाने वाला कोई समाचार उपलब्ध नहीं है।",
        "results": "रिकॉर्ड के अनुसार", "only_samples": "केवल नमूना घटनाएँ मिलीं। वे असली समाचार नहीं हैं।",
        "whole": "पूरे {place} जिले के लिए: {total} समाचार, नकारात्मक {negative}, तटस्थ {neutral}, सकारात्मक {positive}।",
        "no_town": "“{topic}” का उल्लेख करने वाला कोई समाचार नहीं मिला, इसलिए पूरे {place} ज़िले की जनभावना दिखाई गई है।",
        "no_effect": "इन रिकॉर्ड में घटना का उल्लेख है। महाराष्ट्र पर उसका असर इनमें मापा नहीं गया है।",
        "share": "{place}, {span}: {headlines} में से {verified} एकत्रित समाचार सत्यापित हैं ({percent}%)।",
        "share_none": "{place}, {span}: कोई एकत्रित समाचार नहीं मिला।",
        "share_own": "{place}, {span}: {verified} सत्यापित समाचार मिले। असत्यापित समाचारों की संख्या केवल राज्य प्रशासक देख सकते हैं।",
        "share_releases": "आधिकारिक पोर्टल पर {releases} समाचार भी प्रकाशित हुए। वे DGIPR के हैं, इसलिए सत्यापित माने जाते हैं।",
        "kind": "प्रकार",
        "count": "संख्या",
        "verified": "सत्यापित समाचार",
        "releases_row": "आधिकारिक समाचार",
        "rumours": "अफ़वाह टिकट",
        "open_none": "{place}: कोई अफ़वाह टिकट लंबित नहीं है।",
        "open": "{place}: {total} अफ़वाह टिकट लंबित। इनमें से {late} की 90 मिनट की समय-सीमा बीत चुकी है।",
        "most": "सबसे अधिक: {names}।",
        "all_sample": "ये नमूना टिकट हैं, असली शिकायतें नहीं।",
        "some_sample": "इनमें से {n} नमूना टिकट हैं, असली शिकायतें नहीं।",
        "by_district": "ज़िलेवार लंबित टिकट",
        "by_urgency": "बचे समय के अनुसार टिकट",
        "claim": "दावा",
        "left": "बचा समय",
        "state": "स्थिति",
        "ticket": "टिकट",
        "BREACHED": "समय-सीमा बीती",
        "AT_RISK": "20 मिनट से कम",
        "WATCH": "50 मिनट से कम",
        "ON_TRACK": "समय पर",
    },
}


def _labels(language: str) -> Dict[str, str]:
    return _LABELS.get(language, _LABELS["en"])


def _name(entry: Dict[str, Any], language: str) -> str:
    return entry["name_en"] if language not in ("mr", "hi") else entry["name_mr"]


def _day(value: str) -> str:
    return date.fromisoformat(value).strftime("%d-%m-%Y")


def _district_names(codes: Sequence[str], language: str) -> str:
    return ", ".join(NAMES[code][1 if language in ("mr", "hi") else 0] for code in codes)


def records_place(data: Dict[str, Any], language: str = "en") -> str:
    if data.get("mentions"):
        return _district_names(data["mentions"], language)
    names = {entry["district_code"]: _name(entry, language) for entry in data["by_district"]}
    if not data["district_codes"]:
        if len(names) == 1:
            return next(iter(names.values()))
        return _labels(language)["maharashtra" if len(names) == len(DISTRICTS) else "area"]
    return ", ".join(names[code] for code in data["district_codes"])


def records_summary(data: Dict[str, Any], language: str = "en", list_only: bool = False) -> str:
    """The main finding in one or two sentences, using only counted figures."""
    labels = _labels(language)
    values = {
        "place": records_place(data, language), "total": data["total"],
        "topic": labels["topic"].format(topic=data["topic"]) if data["topic"] else "",
        "span": f"{_day(data['start'])} – {_day(data['end'])}",
    }
    if data.get("mentions"):
        return labels["mention"].format(**values)
    if not data["total"] and data.get("news"):
        return labels["news_only"].format(**values)
    if not data["total"]:
        filed = not NOT_FILED.intersection(data["district_codes"])
        return labels["none"].format(**values) + ("" if filed else f" {labels['not_filed']}")
    parts = [labels["total"].format(**values)]
    leaders = [entry for entry in data["by_district"] if entry["count"]][:3]
    if len(data["by_district"]) > 1 and leaders:
        parts.append(labels["lead"].format(names=", ".join(f"{_name(entry, language)} ({entry['count']})" for entry in leaders)))
    if data["statewide"]:
        parts.append(labels["statewide_note"].format(n=data["statewide"]))
    if data["group"] == "time" and len(data["by_period"]) > 1 and not list_only:
        parts.append(labels["peak"].format(**max(data["by_period"], key=lambda point: point["count"])))
    return " ".join(parts)


def records_components(result: Dict[str, Any], language: str = "en") -> List[AnyComponentSpec]:
    data, view, labels = result["data"], result.get("view") or "auto", _labels(language)
    summary = records_summary(data, language, bool(result.get("list_only")))
    news = [news_list(labels["news"], data["news"], language)] if data.get("news") else []
    if result.get("asked_effect"):
        summary = f"{summary} {labels['no_effect']}"
    if not data["total"]:
        return [CalloutSpec(type="info" if news else "warning", message=summary), *news]

    places = [
        {"district_code": entry["district_code"], "name": _name(entry, language), "value": entry["count"]}
        for entry in data["by_district"]
    ]
    found = [place for place in places if place["value"]]
    place_table = DataTableSpec(
        columns=[labels["district"], labels["releases"]],
        rows=[{labels["district"]: place["name"], labels["releases"]: place["value"]} for place in places],
        caption=labels["map"],
    )
    period_table = DataTableSpec(
        columns=[labels["period"], labels["releases"]],
        rows=[{labels["period"]: point["period"], labels["releases"]: point["count"]} for point in data["by_period"]],
        caption=labels[data["step"]],
    )
    ranking = BarChartSpec(
        title=labels["top"], x_key="district", y_key=labels["releases"],
        data=[{"district": place["name"], labels["releases"]: place["value"]} for place in found[:MAX_BARS]],
        text_summary=summary, table_alternative=place_table,
    )
    timeline = LineChartSpec(
        title=labels[data["step"]], x_key="period", y_key=labels["releases"],
        data=[{"period": point["period"], labels["releases"]: point["count"]} for point in data["by_period"]],
        text_summary=summary, table_alternative=period_table,
    )

    charts: List[AnyComponentSpec] = []
    compared = 1 < len(places) <= MAX_SHARES
    if result.get("list_only"):
        charts = []
    elif view == "table":
        charts = [place_table if data["group"] == "district" else period_table]
    elif data["group"] == "heatmap" and found:
        rows = [(place["name"], cells) for place, cells in zip(places, data["cells"]) if any(cells)]
        periods = [point["period"] for point in data["by_period"]]
        charts = [HeatmapSpec(
            title=labels["heat"], columns=periods, rows=[name for name, _cells in rows], values=[cells for _name, cells in rows],
            text_summary=summary,
            table_alternative=DataTableSpec(
                columns=[labels["district"], *periods],
                rows=[{labels["district"]: name, **dict(zip(periods, cells))} for name, cells in rows], caption=labels["heat"],
            ),
        )]
    elif view in ("pie", "donut") and len(found) > 1:
        shares = [(place["name"], place["value"]) for place in found]
        if len(shares) > MAX_SHARES:
            shares = shares[:MAX_SHARES - 1] + [(labels["other"], sum(value for _name, value in shares[MAX_SHARES - 1:]))]
        charts = [PieChartSpec(
            title=labels["share"], variant=view, categories=[name for name, _ in shares], values=[value for _, value in shares],
            data=[{"name": name, "value": value} for name, value in shares], text_summary=summary, table_alternative=place_table,
        )]
    elif data["group"] == "district" and compared:
        charts = [ranking]
        if len(data["by_period"]) > 2:
            names = [place["name"] for place in places]
            charts.append(LineChartSpec(
                title=labels[data["step"]], x_key="period", y_key=names[0], series_keys=names,
                data=[
                    {"period": point["period"], **{name: cells[column] for name, cells in zip(names, data["cells"])}}
                    for column, point in enumerate(data["by_period"])
                ],
                text_summary=summary, table_alternative=period_table,
            ))
    elif data["group"] == "district" and found:
        charts = [ranking] if view == "bar" else [
            MapViewSpec(
                title=labels["map"], value_label=labels["releases"], data=places, text_summary=summary, table_alternative=place_table,
            ),
            ranking,
        ]
    elif len(data["by_period"]) > 2:
        charts = [timeline]
    else:
        charts = [KpiCardSpec(title=labels["releases"], value=data["total"], caption=records_place(data, language))]

    names = {place["district_code"]: place["name"] for place in places}
    listed = RecordListSpec(
        title=labels["latest"],
        items=[
            {
                "title": hit["title"], "date": _day(hit["date"]), "url": hit["source_url"],
                "place": names.get(hit["district_code"]) or labels["statewide"],
            }
            for hit in data["hits"][:LISTED_ANSWER if news else None]
        ],
    )
    return [CalloutSpec(type="info", message=summary), *charts, *([listed] if listed.items else []), *news]


def news_list(title: str, items: Sequence[Dict[str, Any]], language: str = "en") -> RecordListSpec:
    """Collected headlines, each marked when nobody has verified it or when it is only a sample."""
    labels = _labels(language)
    return RecordListSpec(title=title, items=[
        {
            "title": item["title"], "date": _day(item["date"]), "url": item.get("source_url"),
            "place": " · ".join(filter(None, (
                _district_names([item["district_code"]], language) if item.get("district_code") in NAMES else labels["statewide"],
                item.get("outlet"),
            ))),
            "note": labels["sample"] if item.get("sample") else None if item.get("verified", True) else labels["unverified"],
        }
        for item in items
    ])


def tone_components(result: Dict[str, Any], language: str = "en") -> List[AnyComponentSpec]:
    """The mood in one line, a chart when there is enough to draw, then the headlines behind it."""
    data, labels = result["data"], _labels(language)
    values = {
        "place": _district_names(data["district_codes"], language) or labels["area" if data["area"] else "maharashtra"],
        "topic": labels["topic"].format(topic=data["topic"]) if data["topic"] else "",
        "span": f"{_day(data['start'])} – {_day(data['end'])}", "total": data["total"], **data["counts"],
    }
    if not data["total"]:
        releases = result.get("records")
        return [CalloutSpec(type="warning", message=labels["no_tone"].format(**values)), *(records_components(releases, language) if releases else [])]

    ranked = sorted(data["counts"], key=data["counts"].get, reverse=True)
    mixed = data["counts"][ranked[0]] * 2 <= data["total"]
    summary = labels["tone"].format(lead=labels["lead_mixed" if mixed else f"lead_{ranked[0]}"], n=data["counts"][ranked[0]], **values)
    if data["total"] < FEW_HEADLINES:
        summary = labels["few"].format(**values)
        if whole := data.get("whole"):
            summary = f"{summary} {labels['whole'].format(place=values['place'], total=whole['total'], **whole['counts'])}"
    if data.get("unmatched"):
        summary = f"{labels['no_town'].format(topic=data['unmatched'].title(), place=values['place'])} {summary}"
    rows = [{"tone": labels[tone], labels["headlines"]: data["counts"][tone]} for tone in ("negative", "neutral", "positive")]
    table = DataTableSpec(columns=["tone", labels["headlines"]], rows=rows, caption=labels["tone_title"])
    charts: List[AnyComponentSpec] = []
    view = result.get("view")
    if view == "table":
        charts = [table]
    elif view == "line" and len(data["by_day"]) > 1:
        tones = [labels[tone] for tone in ("negative", "neutral", "positive")]
        daily = [{"day": point["day"], **{labels[tone]: point[tone] for tone in ("negative", "neutral", "positive")}} for point in data["by_day"]]
        charts = [LineChartSpec(
            title=labels["tone_day"], x_key="day", y_key=tones[0], series_keys=tones, data=daily, text_summary=summary,
            table_alternative=DataTableSpec(columns=["day", *tones], rows=daily, caption=labels["tone_day"]),
        )]
    elif data["total"] >= FEW_HEADLINES and view in ("pie", "donut"):
        charts = [PieChartSpec(
            title=labels["tone_title"], variant=view, categories=[row["tone"] for row in rows], values=[row[labels["headlines"]] for row in rows],
            data=[{"name": row["tone"], "value": row[labels["headlines"]]} for row in rows], text_summary=summary, table_alternative=table,
        )]
    elif data["total"] >= FEW_HEADLINES:
        charts = [BarChartSpec(
            title=labels["tone_title"], x_key="tone", y_key=labels["headlines"], data=rows, text_summary=summary, table_alternative=table,
        )]
    lists = [
        news_list(labels[f"why_{tone}"], items, language)
        for tone in ranked if tone != "neutral" or ranked[0] == "neutral"
        if (items := [hit for hit in data["hits"] if hit["tone"] == tone])
    ]
    return [CalloutSpec(type="info", message=summary), *charts, *lists, TextSpec(content=labels["tagged"].format(unverified=data["unverified"]))]


def share_components(data: Dict[str, Any], language: str = "en") -> List[AnyComponentSpec]:
    """How much of the collected news is verified, with the official releases counted apart."""
    labels = _labels(language)
    values = {
        "place": _district_names(data["district_codes"], language) or labels["area" if data["area"] else "maharashtra"],
        "span": f"{_day(data['start'])} – {_day(data['end'])}", **{key: data[key] for key in ("releases", "headlines", "verified", "percent")},
    }
    message = labels["share_own" if not data["sees_all"] else "share" if data["headlines"] else "share_none"].format(**values)
    message += " " + (labels["not_filed"] if data["not_filed"] else labels["share_releases"].format(**values))
    rows = [(labels["verified"], data["verified"])]
    if data["sees_all"]:
        rows.append((labels["unverified"], data["headlines"] - data["verified"]))
    if not data["not_filed"]:
        rows.append((labels["releases_row"], data["releases"]))
    return [
        CalloutSpec(type="info", message=message),
        DataTableSpec(columns=[labels["kind"], labels["count"]], rows=[{labels["kind"]: kind, labels["count"]: count} for kind, count in rows]),
    ]


def rumour_components(
    tickets: Sequence[Dict[str, Any]], district_code: Optional[str], scope: Optional[str], view: str = "auto", language: str = "en",
) -> List[AnyComponentSpec]:
    """Open rumour tickets: how many, how late, and which districts have the most."""
    labels = _labels(language)
    if district_code in NAMES:
        place = _district_names([district_code], language)
    else:
        place = labels["maharashtra"] if scope == "Authorized Scope" else labels["area"]
    heading = HeadingSpec(level=2, text=f"{labels['rumours']}: {place}" + (f" ({district_code})" if district_code else ""))
    if not tickets:
        return [heading, CalloutSpec(type="info", message=labels["open_none"].format(place=place))]

    late = sum(ticket.get("urgency_level") == "BREACHED" for ticket in tickets)
    counts = Counter(ticket.get("district_code") for ticket in tickets if ticket.get("district_code") in NAMES)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    parts = [labels["open"].format(total=len(tickets), late=late, place=place)]
    if len(ranked) > 1:
        # Districts level with the third are named too, so a tie is not hidden.
        leaders = [item for item in ranked if item[1] >= ranked[min(2, len(ranked) - 1)][1]][:5]
        parts.append(labels["most"].format(names=", ".join(f"{_district_names([code], language)} ({count})" for code, count in leaders)))
    comps: List[AnyComponentSpec] = [heading, CalloutSpec(type="critical" if late else "info", message=" ".join(parts))]
    if samples := sum(bool(ticket.get("sample")) for ticket in tickets):
        comps.append(CalloutSpec(type="warning", message=labels["all_sample" if samples == len(tickets) else "some_sample"].format(n=samples)))

    table = DataTableSpec(
        columns=[labels[key] for key in ("claim", "district", "left", "state", "ticket")],
        rows=[
            {
                labels["claim"]: str(ticket.get("claim_text") or "")[:160],
                labels["district"]: _district_names([ticket["district_code"]], language) if ticket.get("district_code") in NAMES else "",
                labels["left"]: ticket.get("sla_remaining_formatted", ""),
                labels["state"]: labels.get(str(ticket.get("urgency_level")), ticket.get("urgency_level")),
                labels["ticket"]: ticket.get("ticket_id"),
            }
            for ticket in tickets
        ],
        caption=labels["rumours"],
    )
    if len(ranked) > 1:
        title, bars = labels["by_district"], [(_district_names([code], language), count) for code, count in ranked]
    else:
        title = labels["by_urgency"]
        bars = [(labels.get(str(level), str(level)), count) for level, count in Counter(ticket.get("urgency_level") for ticket in tickets).items()]
    if len(bars) > 1:
        limit = MAX_SHARES if view in ("pie", "donut") else MAX_BARS
        if len(bars) > limit:
            bars = bars[:limit - 1] + [(labels["other"], sum(count for _name, count in bars[limit - 1:]))]
        comps.append(_build_categorical_chart(
            view if view in ("pie", "donut") else "bar", title, "name", labels["count"],
            [{"name": name, labels["count"]: count} for name, count in bars], parts[0], table,
        ))
    return [*comps, table]


def search_components(hits: Sequence[Dict[str, Any]], language: str = "en") -> List[AnyComponentSpec]:
    """Matching records as a readable list, with a plain warning when every match is a sample."""
    labels = _labels(language)
    items = [
        {
            "title": hit.get("title") or hit.get("snippet") or "", "detail": hit.get("snippet") if hit.get("title") else None,
            "date": _day(str(hit["date"])[:10]) if re.match(r"\d{4}-\d{2}-\d{2}", str(hit.get("date") or "")) else "",
            "place": _district_names([hit["district_code"]], language) if hit.get("district_code") in NAMES else labels["statewide"],
            "url": hit.get("url") or hit.get("source_url"), "note": labels["sample"] if hit.get("sample") else None,
        }
        for hit in hits
    ]
    warning = [CalloutSpec(type="warning", message=labels["only_samples"])] if hits and all(hit.get("sample") for hit in hits) else []
    return [*warning, RecordListSpec(title=labels["results"], items=items)]


def records_heading(data: Dict[str, Any], language: str = "en") -> HeadingSpec:
    return HeadingSpec(level=2, text=f"{_labels(language)['heading']}: {records_place(data, language)}")


def unscored_components(records: Dict[str, Any], language: str = "en") -> List[AnyComponentSpec]:
    """One line saying what is missing, then the releases."""
    labels, unmatched = _labels(language), records["data"].get("unmatched")
    notes = [labels["unscored"]] if records.get("asked_score", True) else []
    if unmatched:
        notes.append(labels["unmatched"].format(topic=unmatched))
    return [*(CalloutSpec(type="warning", message=note) for note in notes), *records_components(records, language)]
