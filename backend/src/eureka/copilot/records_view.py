"""Turns official-release counts into charts chosen from the shape of the data."""

from datetime import date
from typing import Any, Dict, List

from eureka.copilot.viewspec import (
    AnyComponentSpec, BarChartSpec, CalloutSpec, DataTableSpec, HeadingSpec, HeatmapSpec, KpiCardSpec, LineChartSpec,
    MapViewSpec, PieChartSpec, RecordListSpec,
)
from eureka.core.reference_data import DISTRICTS

MAX_SHARES = 5
MAX_BARS = 10
# The portal has no category for these, so their news is filed as statewide.
NOT_FILED = {"MH-01", "MH-02"}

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
        "unscored": "No performance score yet, because no media records exist. Official releases are shown instead.",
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
        "unscored": "माध्यम नोंदी नसल्यामुळे गुणांकन उपलब्ध नाही. त्याऐवजी अधिकृत बातम्या दाखवल्या आहेत.",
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
        "unscored": "मीडिया रिकॉर्ड न होने के कारण स्कोर उपलब्ध नहीं है। इसके बजाय आधिकारिक समाचार दिखाए गए हैं।",
    },
}


def _labels(language: str) -> Dict[str, str]:
    return _LABELS.get(language, _LABELS["en"])


def _name(entry: Dict[str, Any], language: str) -> str:
    return entry["name_en"] if language not in ("mr", "hi") else entry["name_mr"]


def _day(value: str) -> str:
    return date.fromisoformat(value).strftime("%d-%m-%Y")


def records_place(data: Dict[str, Any], language: str = "en") -> str:
    names = {entry["district_code"]: _name(entry, language) for entry in data["by_district"]}
    if not data["district_codes"]:
        if len(names) == 1:
            return next(iter(names.values()))
        return _labels(language)["maharashtra" if len(names) == len(DISTRICTS) else "area"]
    return ", ".join(names[code] for code in data["district_codes"])


def records_summary(data: Dict[str, Any], language: str = "en") -> str:
    """The main finding in one or two sentences, using only counted figures."""
    labels = _labels(language)
    values = {
        "place": records_place(data, language), "total": data["total"],
        "topic": labels["topic"].format(topic=data["topic"]) if data["topic"] else "",
        "span": f"{_day(data['start'])} – {_day(data['end'])}",
    }
    if not data["total"]:
        filed = not NOT_FILED.intersection(data["district_codes"])
        return labels["none"].format(**values) + ("" if filed else f" {labels['not_filed']}")
    parts = [labels["total"].format(**values)]
    leaders = [entry for entry in data["by_district"] if entry["count"]][:3]
    if len(data["by_district"]) > 1 and leaders:
        parts.append(labels["lead"].format(names=", ".join(f"{_name(entry, language)} ({entry['count']})" for entry in leaders)))
    if data["statewide"]:
        parts.append(labels["statewide_note"].format(n=data["statewide"]))
    if data["group"] == "time" and len(data["by_period"]) > 1:
        parts.append(labels["peak"].format(**max(data["by_period"], key=lambda point: point["count"])))
    return " ".join(parts)


def records_components(result: Dict[str, Any], language: str = "en") -> List[AnyComponentSpec]:
    data, view, labels = result["data"], result.get("view") or "auto", _labels(language)
    summary = records_summary(data, language)
    if not data["total"]:
        return [CalloutSpec(type="warning", message=summary)]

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
    if view == "table":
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
            for hit in data["hits"]
        ],
    )
    return [CalloutSpec(type="info", message=summary), *charts, *([listed] if listed.items else [])]


def records_heading(data: Dict[str, Any], language: str = "en") -> HeadingSpec:
    return HeadingSpec(level=2, text=f"{_labels(language)['heading']}: {records_place(data, language)}")


def unscored_components(records: Dict[str, Any], language: str = "en") -> List[AnyComponentSpec]:
    """One line saying what is missing, then the releases."""
    labels, unmatched = _labels(language), records["data"].get("unmatched")
    notes = [labels["unscored"]] if records.get("asked_score", True) else []
    if unmatched:
        notes.append(labels["unmatched"].format(topic=unmatched))
    return [*(CalloutSpec(type="warning", message=note) for note in notes), *records_components(records, language)]
