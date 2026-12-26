"""Turns official-release counts into charts chosen from the shape of the data."""

import re
from datetime import date
from typing import Any, Dict, List, Sequence

from eureka.copilot.viewspec import (
    AnyComponentSpec, BarChartSpec, CalloutSpec, DataTableSpec, HeadingSpec, HeatmapSpec, KpiCardSpec, LineChartSpec,
    MapViewSpec, PieChartSpec, RecordListSpec, TextSpec,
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
