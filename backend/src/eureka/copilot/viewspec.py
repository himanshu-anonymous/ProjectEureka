"""Deterministic ViewSpec Schema & Canonical Builder.

Serves as:
1. Ground truth representation of governed tool data.
2. Guaranteed fallback when generative OpenUI output fails validation or repair.
3. Fully compliant with GIGW 3.0 & UX4G accessibility (every chart/graph includes text summary and table alternative).
"""

from typing import Any, Dict, List, Literal, Optional, Union
from pydantic import BaseModel, Field, ConfigDict


class BaseComponentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    component: str


class TextSpec(BaseComponentSpec):
    component: Literal["Text"] = "Text"
    content: str


class HeadingSpec(BaseComponentSpec):
    component: Literal["Heading"] = "Heading"
    level: int = Field(default=2, ge=1, le=4)
    text: str


class CalloutSpec(BaseComponentSpec):
    component: Literal["Callout"] = "Callout"
    type: Literal["info", "warning", "success", "critical"] = "info"
    message: str


def _or_no_data(value: Any) -> Any:
    return "No data" if value is None else value


def _points(value: Any, maximum: int) -> Optional[str]:
    return None if value is None else f"/{maximum}"


def _scored_note(scored: int, total: int) -> str:
    return f"Based on {scored} of {total} districts. The others have no records." if scored < total else f"Based on all {total} districts."


class KpiCardSpec(BaseComponentSpec):
    component: Literal["KpiCard"] = "KpiCard"
    title: str
    value: Union[str, float, int]
    unit: Optional[str] = None
    delta: Optional[float] = None
    status: Literal["positive", "negative", "neutral", "critical"] = "neutral"
    caption: Optional[str] = None


class DataTableSpec(BaseComponentSpec):
    component: Literal["DataTable"] = "DataTable"
    columns: List[str]
    rows: List[Dict[str, Any]]
    caption: Optional[str] = None


class BarChartSpec(BaseComponentSpec):
    component: Literal["BarChart"] = "BarChart"
    title: str
    x_key: str
    y_key: str
    data: List[Dict[str, Any]]
    text_summary: str = Field(description="Accessible summary for screen readers & GIGW 3.0")
    table_alternative: DataTableSpec


class LineChartSpec(BaseComponentSpec):
    component: Literal["LineChart"] = "LineChart"
    title: str
    x_key: str
    y_key: str
    series_keys: Optional[List[str]] = Field(default=None, description="Columns to draw when there is more than one line")
    data: List[Dict[str, Any]]
    text_summary: str = Field(description="Accessible summary for screen readers & GIGW 3.0")
    table_alternative: DataTableSpec


class MapViewSpec(BaseComponentSpec):
    """Maharashtra map shaded by one count per district."""

    component: Literal["MapView"] = "MapView"
    title: str
    value_label: str
    data: List[Dict[str, Any]]
    text_summary: str
    table_alternative: DataTableSpec


class HeatmapSpec(BaseComponentSpec):
    component: Literal["Heatmap"] = "Heatmap"
    title: str
    columns: List[str]
    rows: List[str]
    values: List[List[int]]
    text_summary: str
    table_alternative: DataTableSpec


class RecordListSpec(BaseComponentSpec):
    """Dated records with a link to each source."""

    component: Literal["RecordList"] = "RecordList"
    title: str
    items: List[Dict[str, Any]]


class PieChartSpec(BaseComponentSpec):
    component: Literal["PieChart"] = "PieChart"
    title: str
    categories: Optional[List[str]] = None
    values: Optional[List[Union[int, float]]] = None
    variant: Literal["pie", "donut"] = "donut"
    data: Optional[List[Dict[str, Any]]] = None
    text_summary: str = Field(description="Accessible summary for screen readers & GIGW 3.0")
    table_alternative: DataTableSpec


class GraphViewSpec(BaseComponentSpec):
    component: Literal["GraphView"] = "GraphView"
    title: str
    nodes: List[Dict[str, Any]] = Field(max_length=200, description="Capped at 200 nodes for performance")
    edges: List[Dict[str, Any]]
    text_summary: str
    table_alternative: DataTableSpec


class StackSpec(BaseComponentSpec):
    component: Literal["Stack"] = "Stack"
    direction: Literal["vertical", "horizontal"] = "vertical"
    children: List[Union[
        "CardSpec",
        KpiCardSpec,
        DataTableSpec,
        BarChartSpec,
        LineChartSpec,
        PieChartSpec,
        GraphViewSpec,
        CalloutSpec,
        HeadingSpec,
        TextSpec,
    ]]


class CardSpec(BaseComponentSpec):
    component: Literal["Card"] = "Card"
    title: str
    children: List[Union[
        KpiCardSpec,
        DataTableSpec,
        BarChartSpec,
        LineChartSpec,
        PieChartSpec,
        GraphViewSpec,
        CalloutSpec,
        HeadingSpec,
        TextSpec,
        StackSpec,
    ]] = Field(default_factory=list)


AnyComponentSpec = Union[
    StackSpec,
    CardSpec,
    KpiCardSpec,
    DataTableSpec,
    BarChartSpec,
    LineChartSpec,
    PieChartSpec,
    GraphViewSpec,
    MapViewSpec,
    HeatmapSpec,
    RecordListSpec,
    CalloutSpec,
    HeadingSpec,
    TextSpec,
]


class ViewSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    as_of: str
    source_status: Literal["live", "demo", "unavailable"] = "live"
    district_code: Optional[str] = None
    fallback: bool = False
    components: List[AnyComponentSpec]

    def to_openui_lang(self) -> str:
        """Render the ViewSpec into valid OpenUI Lang syntax for streaming/rendering."""
        lines = []
        for comp in self.components:
            lines.append(render_component_to_openui(comp))
        return "\n\n".join(lines)


StackSpec.model_rebuild()
CardSpec.model_rebuild()
ViewSpec.model_rebuild()


def render_component_to_openui(comp: AnyComponentSpec) -> str:
    """Recursively convert a typed component specification into OpenUI Lang markup."""
    c_type = comp.component

    if c_type == "Heading":
        h = comp  # type: HeadingSpec
        prefix = "#" * h.level
        return f"{prefix} {h.text}"

    if c_type == "Text":
        t = comp  # type: TextSpec
        return t.content

    if c_type == "Callout":
        c = comp  # type: CalloutSpec
        return f'<Callout type="{c.type}" message="{c.message}" />'

    if c_type == "KpiCard":
        k = comp  # type: KpiCardSpec
        props = [f'title="{k.title}"', f'value="{k.value}"']
        if k.unit:
            props.append(f'unit="{k.unit}"')
        if k.delta is not None:
            props.append(f'delta={k.delta}')
        props.append(f'status="{k.status}"')
        if k.caption:
            props.append(f'caption="{k.caption}"')
        return f"<KpiCard {' '.join(props)} />"

    if c_type == "DataTable":
        dt = comp  # type: DataTableSpec
        cols_str = ",".join(dt.columns)
        # Format rows simply
        rows_data = []
        for r in dt.rows[:50]:  # Cap rows for prompt brevity
            rows_data.append(r)
        import json
        rows_json = json.dumps(rows_data).replace('"', '&quot;')
        return f'<DataTable columns="{cols_str}" rows="{rows_json}" />'

    if c_type in ("BarChart", "LineChart"):
        chart = comp
        import json
        data_json = json.dumps(chart.data).replace('"', '&quot;')
        tbl_comp = render_component_to_openui(chart.table_alternative)
        return (
            f'<{c_type} title="{chart.title}" xKey="{chart.x_key}" yKey="{chart.y_key}" data="{data_json}">\n'
            f'  <Text content="{chart.text_summary}" />\n'
            f'  {tbl_comp}\n'
            f'</{c_type}>'
        )

    if c_type == "PieChart":
        pie = comp  # type: PieChartSpec
        import json
        data_json = json.dumps(pie.data or []).replace('"', '&quot;')
        cats_json = json.dumps(pie.categories or []).replace('"', '&quot;')
        vals_json = json.dumps(pie.values or []).replace('"', '&quot;')
        tbl_comp = render_component_to_openui(pie.table_alternative)
        return (
            f'<PieChart title="{pie.title}" variant="{pie.variant}" categories="{cats_json}" values="{vals_json}" data="{data_json}">\n'
            f'  <Text content="{pie.text_summary}" />\n'
            f'  {tbl_comp}\n'
            f'</PieChart>'
        )

    if c_type == "GraphView":
        gv = comp  # type: GraphViewSpec
        import json
        nodes_json = json.dumps(gv.nodes[:200]).replace('"', '&quot;')
        edges_json = json.dumps(gv.edges[:300]).replace('"', '&quot;')
        tbl_comp = render_component_to_openui(gv.table_alternative)
        return (
            f'<GraphView title="{gv.title}" nodes="{nodes_json}" edges="{edges_json}">\n'
            f'  <Text content="{gv.text_summary}" />\n'
            f'  {tbl_comp}\n'
            f'</GraphView>'
        )

    if c_type in ("MapView", "Heatmap"):
        # Clients without the full view get the same figures as a table.
        return f"{comp.text_summary}\n\n{render_component_to_openui(comp.table_alternative)}"

    if c_type == "RecordList":
        return "\n".join([f"### {comp.title}", *(f"- {item['date']} · {item['title']}" for item in comp.items)])

    if c_type == "Stack":
        st = comp  # type: StackSpec
        children_rendered = "\n  ".join(render_component_to_openui(child) for child in st.children)
        return f'<Stack direction="{st.direction}">\n  {children_rendered}\n</Stack>'

    if c_type == "Card":
        card = comp  # type: CardSpec
        children_rendered = "\n  ".join(render_component_to_openui(child) for child in card.children)
        return f'<Card title="{card.title}">\n  {children_rendered}\n</Card>'

    return ""


_DIV_CODE_TO_NAME: Dict[str, str] = {
    "DIV-MUM": "Mumbai",
    "DIV-KON": "Konkan",
    "DIV-PUN": "Pune",
    "DIV-KOL": "Kolhapur",
    "DIV-LAT": "Latur",
    "DIV-CSN": "Chhatrapati Sambhajinagar",
    "DIV-NSK": "Nashik",
    "DIV-AMT": "Amravati",
    "DIV-NGP": "Nagpur",
}


def _build_categorical_chart(
    view_mode: str,
    title: str,
    x_key: str,
    y_key: str,
    items: List[Dict[str, Any]],
    summary: str,
    table_spec: DataTableSpec,
) -> Union[BarChartSpec, LineChartSpec, PieChartSpec]:
    """Select BarChart, LineChart, or PieChart/Donut uniformly based on view_mode."""
    if view_mode in ("pie", "donut"):
        cats = [str(it.get(x_key, "")) for it in items]
        vals = [float(it.get(y_key, 0) or 0) for it in items]
        return PieChartSpec(
            title=title,
            categories=cats,
            values=vals,
            variant="donut" if view_mode == "donut" else "pie",
            data=[{"name": c, "value": v} for c, v in zip(cats, vals)],
            text_summary=summary,
            table_alternative=table_spec,
        )
    if view_mode == "line":
        return LineChartSpec(
            title=title,
            x_key=x_key,
            y_key=y_key,
            data=items,
            text_summary=summary,
            table_alternative=table_spec,
        )
    return BarChartSpec(
        title=title,
        x_key=x_key,
        y_key=y_key,
        data=items,
        text_summary=summary,
        table_alternative=table_spec,
    )


_FORECAST_LABELS = {
    "en": {
        "title": "Diffusion Forecast", "heading": "Spatio-Temporal Diffusion Forecast",
        "diffusion_risk_index": "Diffusion Risk Index", "spread_velocity": "Spread Velocity",
        "horizon": "6-Hour Predictive Horizon", "projection": "6-Hour Contagion Diffusion Projection",
        "source": "Source", "relation": "Relation", "target": "Target District",
        "spread": "RISK_SPREAD", "graph": "Predicted Contagion Graph",
        "summary": "Projected contagion paths from {source} to {targets}.",
        "unavailable": "Forecast Unavailable",
        "outage": "The six-hour forecast is unavailable. No current forecast could be verified.",
        "data_unavailable": "Data Unavailable", "error": "The requested data is unavailable.",
    },
    "hi": {
        "title": "प्रसार पूर्वानुमान", "heading": "स्थान और समय के अनुसार प्रसार पूर्वानुमान",
        "diffusion_risk_index": "प्रसार जोखिम सूचकांक", "spread_velocity": "प्रसार की गति",
        "HIGH": "तेज़", "MODERATE": "मध्यम", "LOW": "धीमी",
        "horizon": "अगले 6 घंटे", "projection": "अगले 6 घंटों में संभावित प्रसार",
        "source": "स्रोत", "relation": "संबंध", "target": "लक्षित जिला",
        "spread": "प्रसार का जोखिम", "graph": "संभावित प्रसार का आरेख",
        "summary": "{source} से {targets} तक प्रसार के संभावित मार्ग।",
        "unavailable": "पूर्वानुमान उपलब्ध नहीं है",
        "outage": "अगले 6 घंटों का पूर्वानुमान उपलब्ध नहीं है। ताज़ा पूर्वानुमान की पुष्टि नहीं हो सकी।",
        "data_unavailable": "डेटा उपलब्ध नहीं है", "error": "मांगा गया डेटा उपलब्ध नहीं है।",
    },
    "mr": {
        "title": "प्रसार अंदाज", "heading": "स्थळ आणि वेळेनुसार प्रसार अंदाज",
        "diffusion_risk_index": "प्रसार जोखीम निर्देशांक", "spread_velocity": "प्रसाराचा वेग",
        "HIGH": "जास्त", "MODERATE": "मध्यम", "LOW": "कमी",
        "horizon": "पुढील 6 तास", "projection": "पुढील 6 तासांतील संभाव्य प्रसार",
        "source": "स्रोत", "relation": "संबंध", "target": "लक्ष्य जिल्हा",
        "spread": "प्रसाराची जोखीम", "graph": "संभाव्य प्रसाराचा आलेख",
        "summary": "{source} येथून {targets} पर्यंत प्रसाराचे संभाव्य मार्ग.",
        "unavailable": "अंदाज उपलब्ध नाही",
        "outage": "पुढील 6 तासांचा अंदाज उपलब्ध नाही. ताज्या अंदाजाची पडताळणी करता आली नाही.",
        "data_unavailable": "माहिती उपलब्ध नाही", "error": "मागितलेली माहिती उपलब्ध नाही.",
    },
}


def forecast_labels(language: str) -> Dict[str, str]:
    return _FORECAST_LABELS.get(language, _FORECAST_LABELS["en"])


class ViewSpecBuilder:
    """Builds authoritative, evidence-grounded ViewSpecs directly from governed tool data."""

    @staticmethod
    def build_from_tool_result(
        tool_name: str, tool_result: Dict[str, Any], fallback: bool = False, *, language: str = "en"
    ) -> ViewSpec:
        as_of = tool_result.get("as_of", "2026-10-19T00:00:00Z")
        status = tool_result.get("source_status", "live")
        data = tool_result.get("data", {})
        view_mode = tool_result.get("view") or (data.get("view") if isinstance(data, dict) else None) or "auto"
        group_by = tool_result.get("group_by") or (data.get("group_by") if isinstance(data, dict) else None)

        nested = data if isinstance(data, dict) else {}
        error = tool_result.get("error") or nested.get("error")
        if error == "PERMISSION_DENIED":
            err_msg = tool_result.get("message") or nested.get("message") or "Access refused."
            return ViewSpec(
                title="Access Restricted",
                as_of=as_of,
                source_status=status,
                fallback=fallback,
                components=[
                    CalloutSpec(type="critical", message=str(err_msg)),
                    TextSpec(content="You do not have administrative authorization to inspect this district or jurisdiction."),
                ],
            )

        if error:
            labels = forecast_labels(language)
            is_forecast = error == "FORECAST_UNAVAILABLE"
            title = labels["unavailable" if is_forecast else "data_unavailable"]
            message = labels["outage" if is_forecast else "error"]
            district = (tool_result.get("district_code") or nested.get("district_code")) if is_forecast else None
            return ViewSpec(
                title=title,
                as_of=as_of,
                source_status="unavailable",
                district_code=district,
                fallback=True,
                components=[
                    HeadingSpec(level=2, text=f"{title} — {district}" if district else title),
                    CalloutSpec(type="warning", message=message),
                ],
            )

        from eureka.copilot.records_view import records_components, records_heading, unscored_components

        if tool_name == "records_overview":
            codes = data["district_codes"]
            heading = records_heading(data, language)
            return ViewSpec(
                title=heading.text, as_of=as_of, source_status=status, fallback=fallback,
                district_code=codes[0] if len(codes) == 1 else None,
                components=[heading, *records_components(tool_result, language)],
            )

        records = tool_result.get("records")
        if records and tool_name in ("league_table", "district_profile", "pillar_breakdown"):
            heading = records_heading(records["data"], language)
            return ViewSpec(
                title=heading.text, as_of=as_of, source_status=status, fallback=fallback,
                district_code=nested.get("district_code"),
                components=[heading, *unscored_components(records, language)],
            )

        if tool_name == "league_table":
            districts = data.get("districts", []) if isinstance(data, dict) else data
            if group_by == "division" and districts:
                div_buckets: Dict[str, List[float]] = {}
                for d in districts:
                    div_code = d.get("division_code", "UNKNOWN")
                    div_name = _DIV_CODE_TO_NAME.get(div_code, div_code)
                    div_buckets.setdefault(div_name, []).append(d.get("composite_index"))
                chart_items = []
                for div_name, members in div_buckets.items():
                    scores = [score for score in members if score is not None]
                    avg_sc = round(sum(scores) / len(scores), 2) if scores else None
                    chart_items.append({"division": div_name, "districts": len(members), "avg_score": avg_sc})
                chart_items.sort(key=lambda r: (r["avg_score"] is not None, r["avg_score"] or 0), reverse=True)
                div_rows = [
                    {"Division": r["division"], "Districts": r["districts"], "Avg Score": _or_no_data(r["avg_score"])}
                    for r in chart_items
                ]
                table_spec = DataTableSpec(
                    columns=["Division", "Districts", "Avg Score"],
                    rows=div_rows,
                    caption="Administrative Division Summary",
                )
                eff_view = view_mode if view_mode != "auto" else "pie"
                metric_key = "districts" if eff_view in ("pie", "donut") else "avg_score"
                chart_spec = _build_categorical_chart(
                    eff_view,
                    "Division Share (District Count)" if metric_key == "districts" else "Division Average Composite Score",
                    "division",
                    metric_key,
                    chart_items,
                    f"Breakdown across {len(chart_items)} DGIPR administrative divisions totaling {len(districts)} districts.",
                    table_spec,
                )
                return ViewSpec(
                    title="Administrative Division Breakdown",
                    as_of=as_of,
                    source_status=status,
                    fallback=fallback,
                    components=[
                        HeadingSpec(level=2, text="Maharashtra Administrative Divisions Overview"),
                        chart_spec,
                        table_spec,
                    ],
                )

            top_kpis = []
            scored = [d for d in districts if d.get("composite_index") is not None]
            if scored:
                top_1 = scored[0]
                top_kpis.append(
                    KpiCardSpec(
                        title=f"Top Ranked: {top_1.get('name_en')}" if len(districts) > 1 else str(top_1.get("name_en")),
                        value=top_1["composite_index"],
                        unit="/100",
                        status="positive",
                        caption=f"Rank #{top_1.get('rank', '-')}",
                    )
                )

            table_rows = []
            chart_data = []
            for d in districts:
                table_rows.append({
                    "Rank": d.get("rank") or "-",
                    "District": f"{d.get('name_en')} ({d.get('name_mr')})",
                    "Score": _or_no_data(d.get("composite_index")),
                    "Response SLA": _or_no_data(d.get("pillars", {}).get("response_velocity_sla")),
                    "Evidence": _or_no_data(d.get("pillars", {}).get("evidence_grounding_provenance")),
                    "Sentiment": _or_no_data(d.get("pillars", {}).get("public_sentiment_risk")),
                })
                if d.get("composite_index") is not None:
                    chart_data.append({"district": d.get("name_en"), "score": d["composite_index"]})

            table_spec = DataTableSpec(
                columns=["Rank", "District", "Score", "Response SLA", "Evidence", "Sentiment"],
                rows=table_rows,
                caption="100-Point Composite Governance Index Leaderboard",
            )

            eff_view = view_mode if view_mode != "auto" else "bar"
            slice_limit = 6 if eff_view in ("pie", "donut") else 15
            chart_spec = _build_categorical_chart(
                eff_view,
                "Leading Districts Share of Score" if eff_view in ("pie", "donut") else "District Performance Comparison",
                "district",
                "score",
                chart_data[:slice_limit],
                f"{_scored_note(len(scored), len(districts))} Top rank is {scored[0].get('name_en') if scored else 'N/A'}.",
                table_spec,
            )

            components: List[AnyComponentSpec] = [
                HeadingSpec(level=2, text="Maharashtra District Governance Leaderboard"),
            ]
            if top_kpis:
                components.append(top_kpis[0])
            if len(scored) < len(districts):
                components.append(CalloutSpec(type="info", message=_scored_note(len(scored), len(districts))))
            if eff_view != "table" and scored:
                components.append(chart_spec)
            components.append(table_spec)

            return ViewSpec(
                title="District Governance Leaderboard",
                as_of=as_of,
                source_status=status,
                fallback=fallback,
                components=components,
            )

        if tool_name in ("district_profile", "pillar_breakdown"):
            d_name = data.get("name_en") or data.get("district_name") or "District"
            d_code = data.get("district_code", "MH-XX")
            score = data.get("composite_index")
            pillars = data.get("pillars", {})
            raw = data.get("raw_metrics", {})
            sentiment = raw.get("net_sentiment")

            kpis = [
                KpiCardSpec(title="Composite Index", value=_or_no_data(score), unit=_points(score, 100), status="positive" if (score or 0) >= 75 else "neutral"),
                KpiCardSpec(title="Response & SLA Pillar", value=_or_no_data(pillars.get("response_velocity_sla")), unit=_points(pillars.get("response_velocity_sla"), 35)),
                KpiCardSpec(title="Evidence Pillar", value=_or_no_data(pillars.get("evidence_grounding_provenance")), unit=_points(pillars.get("evidence_grounding_provenance"), 35)),
                KpiCardSpec(title="Public Sentiment Pillar", value=_or_no_data(pillars.get("public_sentiment_risk")), unit=_points(pillars.get("public_sentiment_risk"), 30)),
            ]

            pillar_rows = [
                {"Pillar": "Response & SLA", "Score": _or_no_data(pillars.get("response_velocity_sla")), "Max": 35, "Detail": f"{raw.get('active_crisis_tickets', 0)} active rumors"},
                {"Pillar": "Evidence Grounding", "Score": _or_no_data(pillars.get("evidence_grounding_provenance")), "Max": 35, "Detail": f"{raw.get('total_releases', 0)} official releases"},
                {"Pillar": "Public Sentiment", "Score": _or_no_data(pillars.get("public_sentiment_risk")), "Max": 30, "Detail": "No data" if sentiment is None else f"{sentiment:.2f} net sentiment"},
            ]

            table_spec = DataTableSpec(
                columns=["Pillar", "Score", "Max", "Detail"],
                rows=pillar_rows,
                caption=f"3-Pillar Breakdown for {d_name} ({d_code})",
            )

            pillar_chart_data = [
                {"pillar": "Response & SLA (/35)", "score": float(pillars.get("response_velocity_sla", 0) or 0)},
                {"pillar": "Evidence (/35)", "score": float(pillars.get("evidence_grounding_provenance", 0) or 0)},
                {"pillar": "Public Sentiment (/30)", "score": float(pillars.get("public_sentiment_risk", 0) or 0)},
            ]
            eff_view = view_mode if view_mode in ("pie", "donut", "bar", "line") else "bar"
            pillar_chart = _build_categorical_chart(
                eff_view,
                f"{d_name} 3-Pillar Score Profile",
                "pillar",
                "score",
                pillar_chart_data,
                f"{d_name} ({d_code}) Composite Index {_or_no_data(score)}{_points(score, 100) or ''} across response, evidence and public sentiment pillars.",
                table_spec,
            )

            comps: List[AnyComponentSpec] = [
                HeadingSpec(level=2, text=f"{d_name} ({data.get('name_mr', '')}) — Performance Dossier"),
                StackSpec(direction="horizontal", children=kpis[:3]),
                StackSpec(direction="horizontal", children=kpis[3:]),
            ]
            topical_snippets = (
                tool_result.get("topical_snippets")
                or (data.get("topical_snippets") if isinstance(data, dict) else None)
                or []
            )
            if topical_snippets:
                snip_rows = [
                    {
                        "Source": str(s.get("source_table", "canonical_events")),
                        "District": str(s.get("district_code") or d_code),
                        "Evidence": str(s.get("snippet") or "")[:220],
                    }
                    for s in topical_snippets[:5]
                ]
                comps.append(
                    DataTableSpec(
                        columns=["Source", "District", "Evidence"],
                        rows=snip_rows,
                        caption=f"Verified Qdrant & Grounded Evidence Hits for {d_name} ({d_code})",
                    )
                )
            if view_mode != "table" and score is not None:
                comps.append(pillar_chart)
            comps.append(table_spec)

            return ViewSpec(
                title=f"District Profile: {d_name} ({d_code})",
                as_of=as_of,
                source_status=status,
                district_code=d_code,
                fallback=fallback,
                components=comps,
            )

        if tool_name in ("compare_districts", "extreme_compare_districts"):
            districts = data.get("districts", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
            comp_summary = data.get("comparison_summary", {}) if isinstance(data, dict) else {}
            spillover_list = tool_result.get("spillover_analyses") or (data.get("spillover_analyses") if isinstance(data, dict) else None) or []
            hybrid_hits = tool_result.get("hybrid_hits") or (data.get("hybrid_hits") if isinstance(data, dict) else None) or []

            kpis = [
                KpiCardSpec(
                    title=f"{d.get('name_en', d.get('district_code'))} ({d.get('district_code', '')})",
                    value=_or_no_data(d.get("composite_index")),
                    unit=_points(d.get("composite_index"), 100),
                    status="positive" if (d.get("composite_index", 0) or 0) >= 80 else "neutral",
                    caption=f"Rank #{d.get('rank') or '-'} | Events: {d.get('canonical_events_volume', d.get('raw_metrics', {}).get('total_releases', 0))}",
                )
                for d in districts[:5]
            ]
            has_extreme_cols = any("canonical_events_volume" in d or "mean_sentiment_polarity" in d for d in districts)
            if has_extreme_cols:
                table_rows = [
                    {
                        "District": f"{d.get('name_en', '')} ({d.get('district_code', '')})",
                        "Composite": _or_no_data(d.get("composite_index")),
                        "Events": d.get("canonical_events_volume", 0),
                        "Sentiment": _or_no_data(d.get("mean_sentiment_polarity")),
                        "Neg Ratio": _or_no_data(d.get("negative_ratio")),
                        "Alerts": d.get("active_crisis_alerts", 0),
                        "STGNN Risk": d.get("stgnn_risk_score") if d.get("stgnn_risk_score") is not None else d.get("stgnn_risk_level", "OFFLINE"),
                        "Rumors (Open/Refuted)": f"{d.get('open_rumor_tickets', 0)}/{d.get('refuted_rumor_tickets', 0)}",
                        "Top Themes": ", ".join(str(t) for t in (d.get("top_recurring_themes") or [])[:3]),
                    }
                    for d in districts
                ]
                table_cols = ["District", "Composite", "Events", "Sentiment", "Neg Ratio", "Alerts", "STGNN Risk", "Rumors (Open/Refuted)", "Top Themes"]
            else:
                table_rows = [
                    {
                        "District": f"{d.get('name_en', '')} ({d.get('district_code', '')})",
                        "Rank": d.get("rank") or "-",
                        "Composite": _or_no_data(d.get("composite_index")),
                        "Response SLA": _or_no_data(d.get("pillars", {}).get("response_velocity_sla")),
                        "Evidence": _or_no_data(d.get("pillars", {}).get("evidence_grounding_provenance")),
                        "Sentiment": _or_no_data(d.get("pillars", {}).get("public_sentiment_risk")),
                    }
                    for d in districts
                ]
                table_cols = ["District", "Rank", "Composite", "Response SLA", "Evidence", "Sentiment"]

            table_spec = DataTableSpec(
                columns=table_cols,
                rows=table_rows,
                caption="Side-by-Side District Analytical Comparison",
            )
            chart_items = [
                {"district": d.get("name_en", d.get("district_code", "")), "score": float(d["composite_index"])}
                for d in districts
                if d.get("composite_index") is not None
            ]
            eff_view = view_mode if view_mode in ("pie", "donut", "bar", "line") else "bar"
            summary_txt = "Comparing governance and media telemetry across " + ", ".join(d.get("name_en", d.get("district_code", "")) for d in districts) + "."
            if comp_summary:
                summary_txt += (
                    f" Highest volume: {comp_summary.get('highest_volume_district', 'N/A')}; "
                    f"lowest sentiment: {comp_summary.get('lowest_sentiment_district', 'N/A')}."
                )
            chart_spec = _build_categorical_chart(
                eff_view,
                "Composite Governance Score Comparison",
                "district",
                "score",
                chart_items,
                summary_txt,
                table_spec,
            )

            card_children: List[Any] = [TextSpec(content=summary_txt)]
            if kpis:
                card_children.append(StackSpec(direction="horizontal", children=kpis))
            comps: List[AnyComponentSpec] = [
                HeadingSpec(level=2, text="District Governance & Media Comparison"),
                CardSpec(title="Comparative Executive Snapshot", children=card_children),
            ]
            if view_mode != "table" and chart_items:
                comps.append(chart_spec)
            if records:
                comps = [comps[0], *unscored_components(records, language)]
            comps.append(table_spec)

            if spillover_list:
                sp_rows = []
                for sp in spillover_list:
                    sp_data = sp.get("data", sp) if isinstance(sp, dict) else {}
                    if not isinstance(sp_data, dict) or sp_data.get("error"):
                        continue
                    sp_rows.append({
                        "District": f"{sp_data.get('district_name', '')} ({sp_data.get('district_code', '')})",
                        "Spillover Risk": _or_no_data(sp_data.get("spillover_risk_index")),
                        "Tier": sp_data.get("risk_tier", "LOW"),
                        "Authorized Neighbors": sp_data.get("authorized_neighbor_count", 0),
                        "Top Corridors": "; ".join(sp_data.get("top_contagion_corridors", [])[:2]),
                    })
                if sp_rows:
                    comps.append(
                        DataTableSpec(
                            columns=["District", "Spillover Risk", "Tier", "Authorized Neighbors", "Top Corridors"],
                            rows=sp_rows,
                            caption="Cross-Border Graph Spillover Risk (RBAC-Scoped)",
                        )
                    )

            if hybrid_hits:
                hit_rows = [
                    {
                        "Citation": f"[{h['evidence_id']}]" if h.get("evidence_id") else "",
                        "District": str(h.get("district_code") or "Statewide"),
                        "Source": str(h.get("source_type") or h.get("source_table") or "canonical_events"),
                        "Excerpt": str(h.get("snippet") or h.get("title") or "")[:180],
                    }
                    for h in hybrid_hits[:8]
                ]
                comps.append(
                    DataTableSpec(
                        columns=["Citation", "District", "Source", "Excerpt"],
                        rows=hit_rows,
                        caption="3-Way Hybrid RAG Verified Evidence Citations",
                    )
                )

            return ViewSpec(
                title="District Governance Comparison",
                as_of=as_of,
                source_status=status,
                fallback=fallback,
                components=comps,
            )

        if tool_name == "graph_spillover_analysis":
            d_code = data.get("district_code", "MH-XX")
            d_name = data.get("district_name", d_code)
            neighbors = data.get("neighbors", [])
            edges = data.get("edges", [])
            tbl_rows = [
                {
                    "Neighbor": f"{n.get('district_name', '')} ({n.get('district_code', '')})",
                    "Events (14d)": n.get("event_volume_14d", 0),
                    "Neg Ratio": n.get("negative_ratio", 0.0),
                    "Open Rumors": n.get("open_rumor_tickets", 0),
                    "Contagion Risk": _or_no_data(n.get("contagion_risk_score")),
                    "Tier": n.get("risk_tier", "LOW"),
                }
                for n in neighbors
            ]
            tbl_spec = DataTableSpec(
                columns=["Neighbor", "Events (14d)", "Neg Ratio", "Open Rumors", "Contagion Risk", "Tier"],
                rows=tbl_rows,
                caption=f"Cross-Border Spillover Risk for {d_name} ({d_code})",
            )
            nodes = [{"id": d_code, "label": f"{d_name} (Target)", "type": "target"}] + [
                {"id": n.get("district_code"), "label": n.get("district_name"), "type": "neighbor_1"}
                for n in neighbors
            ]
            risk_idx = _or_no_data(data.get("spillover_risk_index"))
            tier = data.get("risk_tier", "LOW")
            summary_txt = (
                f"{d_name} ({d_code}) spillover risk index is {risk_idx} ({tier}) across {len(neighbors)} authorized border neighbor(s)."
                if neighbors
                else f"Spillover risk for {d_name} ({d_code}) cannot be assessed: no neighbouring district is within your authorized scope."
            )
            comps = [
                HeadingSpec(level=2, text=f"Cross-Border Graph Spillover — {d_name} ({d_code})"),
                CardSpec(
                    title="Spillover Risk Overview",
                    children=[
                        TextSpec(content=summary_txt),
                        StackSpec(
                            direction="horizontal",
                            children=[
                                KpiCardSpec(title="Spillover Risk Index", value=risk_idx, status="critical" if tier == "HIGH" else "neutral", caption=f"Tier: {tier}"),
                                KpiCardSpec(title="Authorized Neighbors", value=len(neighbors), status="neutral", caption=str(data.get("graph_source", "graph"))),
                            ],
                        ),
                    ],
                ),
            ]
            if neighbors:
                comps.append(
                    _build_categorical_chart(
                        "bar",
                        f"Neighbor Contagion Risk — {d_name}",
                        "neighbor",
                        "risk",
                        [{"neighbor": n.get("district_name", n.get("district_code")), "risk": float(n["contagion_risk_score"])} for n in neighbors if n.get("contagion_risk_score") is not None],
                        summary_txt,
                        tbl_spec,
                    )
                )
            if edges:
                comps.append(
                    GraphViewSpec(
                        title=f"Border Contagion Network ({d_code})",
                        nodes=nodes,
                        edges=edges,
                        text_summary=summary_txt,
                        table_alternative=tbl_spec,
                    )
                )
            comps.append(tbl_spec)
            return ViewSpec(
                title=f"Graph Spillover Analysis: {d_name} ({d_code})",
                as_of=as_of,
                source_status=status,
                district_code=d_code,
                fallback=fallback,
                components=comps,
            )

        if tool_name == "temporal_anomaly_drilldown":
            d_code = data.get("district_code", "MH-XX")
            d_name = data.get("district_name", d_code)
            series = data.get("daily_series", [])
            peaks = data.get("peak_inflection_days", [])
            headlines = data.get("driving_headlines", [])
            tbl_rows = [
                {
                    "Date": p.get("date"),
                    "Events": p.get("event_count", 0),
                    "Negative": p.get("negative_count", 0),
                    "Neg Ratio": p.get("negative_ratio", 0.0),
                    "Z-Score": p.get("z_score", 0.0),
                    "Top Headline": str(p.get("top_headline", ""))[:100],
                }
                for p in peaks
            ]
            tbl_spec = DataTableSpec(
                columns=["Date", "Events", "Negative", "Neg Ratio", "Z-Score", "Top Headline"],
                rows=tbl_rows,
                caption=f"Peak Negative-Sentiment Inflection Days ({d_name})",
            )
            summary_txt = (
                f"{d_name} ({d_code}) recorded {data.get('total_events', 0)} events over {data.get('window_days', 14)} days "
                f"with baseline negative ratio {data.get('baseline_negative_ratio', 0.0)} and {len(peaks)} peak inflection day(s)."
            )
            comps = [
                HeadingSpec(level=2, text=f"Temporal Anomaly Drilldown — {d_name} ({d_code})"),
                CardSpec(
                    title="Anomaly Summary",
                    children=[
                        TextSpec(content=summary_txt),
                        StackSpec(
                            direction="horizontal",
                            children=[
                                KpiCardSpec(title="Total Events", value=data.get("total_events", 0), status="neutral"),
                                KpiCardSpec(title="Baseline Neg Ratio", value=data.get("baseline_negative_ratio", 0.0), status="neutral"),
                                KpiCardSpec(title="Alert Triggers", value=len(data.get("crisis_alert_triggers", [])), status="critical" if data.get("crisis_alert_triggers") else "positive"),
                            ],
                        ),
                    ],
                ),
            ]
            if series:
                comps.append(
                    _build_categorical_chart(
                        "line",
                        f"Daily Negative Sentiment Ratio — {d_name}",
                        "date",
                        "negative_ratio",
                        [{"date": s.get("date"), "negative_ratio": float(s.get("negative_ratio", 0.0) or 0.0)} for s in series],
                        summary_txt,
                        tbl_spec,
                    )
                )
            comps.append(tbl_spec)
            if headlines:
                comps.append(
                    DataTableSpec(
                        columns=["Event ID", "Headline", "Department", "Sentiment"],
                        rows=[
                            {
                                "Event ID": h.get("event_id"),
                                "Headline": str(h.get("title", ""))[:120],
                                "Department": h.get("department_name", ""),
                                "Sentiment": h.get("sentiment_score", h.get("sentiment_label", "")),
                            }
                            for h in headlines[:8]
                        ],
                        caption="Driving Canonical Event Headlines",
                    )
                )
            return ViewSpec(
                title=f"Temporal Anomaly Drilldown: {d_name} ({d_code})",
                as_of=as_of,
                source_status=status,
                district_code=d_code,
                fallback=fallback,
                components=comps,
            )

        if tool_name == "rebuttal_impact_audit":
            scope_lbl = data.get("district_code") or data.get("scope") or "Authorized Scope"
            sla = data.get("sla_adherence", {})
            fb = data.get("feedback_summary", {})
            audited = data.get("tickets_audited", [])
            tbl_rows = [
                {
                    "Ticket ID": t.get("ticket_id"),
                    "District": f"{t.get('district_name', '')} ({t.get('district_code', '')})",
                    "90m SLA": "Met" if t.get("refuted_within_sla_90m") else "Breached",
                    "Status": t.get("effectiveness_status"),
                    "24h Delta": (t.get("window_24h") or {}).get("sentiment_delta"),
                    "72h Delta": (t.get("window_72h") or {}).get("sentiment_delta"),
                }
                for t in audited[:20]
            ]
            tbl_spec = DataTableSpec(
                columns=["Ticket ID", "District", "90m SLA", "Status", "24h Delta", "72h Delta"],
                rows=tbl_rows,
                caption="Post-Rebuttal Sentiment Impact & 90-Minute SLA Audit",
            )
            sla_pct = sla.get("sla_adherence_pct")
            summary_txt = (
                f"Rebuttal audit for {scope_lbl}: {f'{sla_pct}%' if sla_pct is not None else 'no measurable'} 90m SLA adherence across "
                f"{sla.get('total_tickets', 0)} ticket(s), avg 24h delta={data.get('avg_delta_24h')}, avg 72h delta={data.get('avg_delta_72h')}."
            )
            chart_items = [{"outcome": k.title(), "count": int(v or 0)} for k, v in fb.items()]
            comps = [
                HeadingSpec(level=2, text=f"Rebuttal Impact & SLA Audit — {scope_lbl}"),
                CardSpec(
                    title="SLA & Effectiveness Summary",
                    children=[
                        TextSpec(content=summary_txt),
                        StackSpec(
                            direction="horizontal",
                            children=[
                                KpiCardSpec(
                                    title="90m SLA Adherence",
                                    value=_or_no_data(sla_pct),
                                    unit="%" if sla_pct is not None else None,
                                    status="neutral" if sla_pct is None else ("positive" if sla_pct >= 80 else "critical"),
                                ),
                                KpiCardSpec(title="Refuted Tickets", value=sla.get("refuted_tickets", 0), status="neutral"),
                                KpiCardSpec(title="Improved Outcomes", value=fb.get("improved", 0), status="positive"),
                            ],
                        ),
                    ],
                ),
            ]
            if chart_items:
                comps.append(
                    _build_categorical_chart(
                        "bar",
                        "Post-Rebuttal Sentiment Outcome Distribution",
                        "outcome",
                        "count",
                        chart_items,
                        summary_txt,
                        tbl_spec,
                    )
                )
            comps.append(tbl_spec)
            return ViewSpec(
                title=f"Rebuttal Impact Audit: {scope_lbl}",
                as_of=as_of,
                source_status=status,
                district_code=data.get("district_code"),
                fallback=fallback,
                components=comps,
            )

        if tool_name == "scheme_grievance_matrix":
            topic_lbl = data.get("topic", "Policy Topic")
            matrix = data.get("matrix", [])
            tbl_rows = [
                {
                    "District": f"{m.get('district_name', '')} ({m.get('district_code', '')})",
                    "Events": m.get("matching_events", 0),
                    "Negative": m.get("negative_events", 0),
                    "Neg Ratio": _or_no_data(m.get("negative_ratio")),
                    "Mean Sentiment": _or_no_data(m.get("mean_sentiment")),
                    "Open Rumors": m.get("open_rumor_tickets", 0),
                    "Hybrid Hits": m.get("hybrid_hit_count", 0),
                }
                for m in matrix
            ]
            tbl_spec = DataTableSpec(
                columns=["District", "Events", "Negative", "Neg Ratio", "Mean Sentiment", "Open Rumors", "Hybrid Hits"],
                rows=tbl_rows,
                caption=f"Scheme & Grievance Matrix for '{topic_lbl}'",
            )
            summary_txt = f"Cross-tabulated '{topic_lbl}' across {len(matrix)} authorized district(s) with {data.get('total_matching_events', 0)} matching canonical events."
            comps = [
                HeadingSpec(level=2, text=f"Scheme Grievance Matrix — {topic_lbl}"),
                CardSpec(
                    title="Cross-District Matrix Overview",
                    children=[
                        TextSpec(content=summary_txt),
                        StackSpec(
                            direction="horizontal",
                            children=[
                                KpiCardSpec(title="Districts Matched", value=len(matrix), status="neutral"),
                                KpiCardSpec(title="Matching Events", value=data.get("total_matching_events", 0), status="neutral"),
                            ],
                        ),
                    ],
                ),
            ]
            if matrix:
                comps.append(
                    _build_categorical_chart(
                        "bar",
                        f"Event Volume by District — {topic_lbl}",
                        "district",
                        "events",
                        [{"district": m.get("district_name", m.get("district_code")), "events": int(m.get("matching_events", 0) or 0)} for m in matrix[:12]],
                        summary_txt,
                        tbl_spec,
                    )
                )
            comps.append(tbl_spec)
            return ViewSpec(
                title=f"Scheme Grievance Matrix: {topic_lbl}",
                as_of=as_of,
                source_status=status,
                fallback=fallback,
                components=comps,
            )

        if tool_name == "active_rumors":
            tickets = data.get("tickets", []) if isinstance(data, dict) else data
            district_code = data.get("district_code") if isinstance(data, dict) else None
            rows = []
            urgency_counts: Dict[str, int] = {}
            for t in tickets:
                urg = str(t.get("urgency_level", "NORMAL"))
                urgency_counts[urg] = urgency_counts.get(urg, 0) + 1
                rows.append({
                    "Ticket ID": t.get("ticket_id"),
                    "Claim": t.get("claim_text", "")[:60],
                    "District": t.get("district_code"),
                    "SLA Remaining": t.get("sla_remaining_formatted", "N/A"),
                    "Urgency": urg,
                })

            table_spec = DataTableSpec(
                columns=["Ticket ID", "Claim", "District", "SLA Remaining", "Urgency"],
                rows=rows,
                caption="Active Crisis & Rumor SLA Queue",
            )

            urgent_count = sum(1 for t in tickets if t.get("urgency_level") == "CRITICAL")
            callout = CalloutSpec(
                type="critical" if urgent_count > 0 else "info",
                message=f"{len(tickets)} pending fact-check tickets active ({urgent_count} critical SLA breaches pending).",
            )

            comps: List[AnyComponentSpec] = [
                HeadingSpec(
                    level=2,
                    text="90-Minute Crisis SLA Incident Queue" + (f" — {district_code}" if district_code else ""),
                ),
                callout,
            ]
            if urgency_counts:
                urg_items = [{"urgency": k, "count": v} for k, v in urgency_counts.items()]
                eff_view = view_mode if view_mode in ("bar", "pie", "donut") else "donut"
                comps.append(
                    _build_categorical_chart(
                        eff_view,
                        "Active Crisis Tickets by Urgency",
                        "urgency",
                        "count",
                        urg_items,
                        f"{len(tickets)} active rumor tickets grouped by SLA urgency.",
                        table_spec,
                    )
                )
            comps.append(table_spec)

            return ViewSpec(
                title="Active Rumors & Crisis Queue",
                district_code=district_code,
                as_of=as_of,
                source_status=status,
                fallback=fallback,
                components=comps,
            )

        if tool_name == "division_rollup":
            districts_in_div = data.get("districts", []) if isinstance(data, dict) else []
            divisions_data = data.get("divisions", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])

            if districts_in_div:
                div_label = data.get("division", "Revenue Division")
                avg_idx = data.get("average_composite_index")
                scored_count = sum(d.get("composite_index") is not None for d in districts_in_div)
                d_count = data.get("district_count", len(districts_in_div))
                chart_items = [
                    {"district": d.get("name_en", d.get("district_code", "")), "score": float(d["composite_index"])}
                    for d in districts_in_div
                    if d.get("composite_index") is not None
                ]
                tbl_rows = [
                    {
                        "Rank": d.get("rank") or "-",
                        "District": f"{d.get('name_en', '')} ({d.get('district_code', '')})",
                        "Score": _or_no_data(d.get("composite_index")),
                        "Response SLA": _or_no_data(d.get("pillars", {}).get("response_velocity_sla")),
                        "Evidence": _or_no_data(d.get("pillars", {}).get("evidence_grounding_provenance")),
                        "Sentiment": _or_no_data(d.get("pillars", {}).get("public_sentiment_risk")),
                    }
                    for d in districts_in_div
                ]
                tbl_spec = DataTableSpec(
                    columns=["Rank", "District", "Score", "Response SLA", "Evidence", "Sentiment"],
                    rows=tbl_rows,
                    caption=f"{div_label} Division District Performance",
                )
                eff_view = view_mode if view_mode != "auto" else "bar"
                chart_spec = _build_categorical_chart(
                    eff_view,
                    f"{div_label} Division — District Composite Scores",
                    "district",
                    "score",
                    chart_items,
                    f"{div_label} division average composite index is {_or_no_data(avg_idx)}{_points(avg_idx, 100) or ''}. {_scored_note(scored_count, d_count)}",
                    tbl_spec,
                )
                comps: List[AnyComponentSpec] = [
                    HeadingSpec(level=2, text=f"{div_label} Revenue Division Rollup"),
                    StackSpec(
                        direction="horizontal",
                        children=[
                            KpiCardSpec(title=f"{div_label} Average", value=_or_no_data(avg_idx), unit=_points(avg_idx, 100), status="positive" if (avg_idx or 0) >= 75 else "neutral"),
                            KpiCardSpec(title="Districts Covered", value=d_count, unit="Districts", status="neutral"),
                        ],
                    ),
                ]
                if scored_count < len(districts_in_div):
                    comps.append(CalloutSpec(type="info", message=_scored_note(scored_count, len(districts_in_div))))
                if eff_view != "table" and scored_count:
                    comps.append(chart_spec)
                comps.append(tbl_spec)
                return ViewSpec(
                    title=f"{div_label} Division Rollup",
                    as_of=as_of,
                    source_status=status,
                    fallback=fallback,
                    components=comps,
                )

            cats = [d.get("division", f"Division {i+1}") for i, d in enumerate(divisions_data)]
            vals = [d.get("composite_index", d.get("district_count", 0.0)) for d in divisions_data]
            tbl_rows = [{"Division": c, "Value": v} for c, v in zip(cats, vals)]
            tbl_spec = DataTableSpec(columns=["Division", "Value"], rows=tbl_rows, caption="Division Breakdown")
            eff_view = view_mode if view_mode != "auto" else "donut"
            chart_spec = _build_categorical_chart(
                eff_view,
                "Revenue Division Distribution",
                "division",
                "value",
                [{"division": c, "value": v} for c, v in zip(cats, vals)],
                f"Division distribution across {len(cats)} administrative divisions.",
                tbl_spec,
            )
            return ViewSpec(
                title="Division Rollup Overview",
                as_of=as_of,
                source_status=status,
                fallback=fallback,
                components=[
                    HeadingSpec(level=2, text="Administrative Divisions Breakdown"),
                    chart_spec,
                    tbl_spec,
                ],
            )

        if tool_name == "trend":
            trend_points = data.get("points", [])
            d_code = data.get("district_code", "")
            metric_label = "Mean Sentiment" if data.get("metric") == "sentiment" else "Verified Events"
            rows = [{"Day": p["day"], metric_label: p["value"]} for p in trend_points]
            comps: List[AnyComponentSpec] = [HeadingSpec(level=2, text=f"{d_code} {metric_label} Trend".strip())]
            if data.get("composite_index") is not None:
                index = data["composite_index"]
                comps.append(KpiCardSpec(title="Current Composite Index", value=index, unit="/100", status="positive" if index >= 75 else "neutral"))
            comps.extend(CalloutSpec(type="info", message=gap) for gap in data.get("gaps", []))
            if rows:
                tbl_spec = DataTableSpec(columns=["Day", metric_label], rows=rows, caption=f"Daily {metric_label} ({d_code})")
                if view_mode != "table":
                    comps.append(_build_categorical_chart(
                        "bar" if view_mode == "bar" else "line",
                        f"{d_code} Daily {metric_label}",
                        "day",
                        "score",
                        [{"day": p["day"], "score": p["value"]} for p in trend_points],
                        f"Daily {metric_label.lower()} for {d_code} over {data.get('days')} days.",
                        tbl_spec,
                    ))
                comps.append(tbl_spec)
            return ViewSpec(
                title=f"{metric_label} Trend",
                as_of=as_of,
                source_status=status,
                district_code=d_code or None,
                fallback=fallback,
                components=comps,
            )

        if tool_name == "neighbors":
            d_code = data.get("district_code", "District") if isinstance(data, dict) else "District"
            nodes = data.get("nodes", []) if isinstance(data, dict) else []
            edges = data.get("edges", []) if isinstance(data, dict) else []
            hops = data.get("max_hops", 1) if isinstance(data, dict) else 1
            node_labels = {str(n.get("id")): str(n.get("label") or n.get("id")) for n in nodes}
            edge_rows = [
                {
                    "From": node_labels.get(str(e.get("from")), str(e.get("from"))),
                    "Relation": e.get("relation", "BORDERS"),
                    "To": node_labels.get(str(e.get("to")), str(e.get("to"))),
                }
                for e in edges
            ]
            tbl_spec = DataTableSpec(
                columns=["From", "Relation", "To"],
                rows=edge_rows,
                caption=f"Geographic Border Adjacency ({d_code}, {hops}-hop)",
            )
            gv_spec = GraphViewSpec(
                title=f"Geographic Border Network — {node_labels.get(d_code, d_code)} ({d_code})",
                nodes=nodes[:200],
                edges=edges[:300],
                text_summary=f"{len(nodes)} connected districts and {len(edges)} land border links within {hops} hop(s) of {d_code}.",
                table_alternative=tbl_spec,
            )
            return ViewSpec(
                title=f"District Adjacency Graph: {d_code}",
                as_of=as_of,
                source_status=status,
                district_code=d_code,
                fallback=fallback,
                components=[
                    HeadingSpec(level=2, text=f"Border Topology Network — {node_labels.get(d_code, d_code)}"),
                    KpiCardSpec(title="Connected Border Districts", value=max(0, len(nodes) - 1), unit="Districts", status="neutral", caption=f"{hops}-hop radius"),
                    gv_spec,
                    tbl_spec,
                ],
            )

        if tool_name == "forecast":
            labels = forecast_labels(language)
            d_code = data.get("district_code", "District") if isinstance(data, dict) else "District"
            risk_idx = float(data.get("diffusion_risk_index", 0.0) or 0.0) if isinstance(data, dict) else 0.0
            velocity = str(data.get("spread_velocity", "LOW")) if isinstance(data, dict) else "LOW"
            velocity = labels.get(velocity, velocity)
            contagion = data.get("predicted_contagion_districts", []) if isinstance(data, dict) else []
            nodes = [{"id": d_code, "label": f"{d_code} ({labels['source']})", "type": "target"}] + [
                {"id": str(c), "label": str(c), "type": "neighbor_1"} for c in contagion
            ]
            edges = [{"from": d_code, "to": str(c), "relation": "RISK_SPREAD"} for c in contagion]
            source, relation, target = labels["source"], labels["relation"], labels["target"]
            tbl_spec = DataTableSpec(
                columns=[source, relation, target],
                rows=[{source: d_code, relation: labels["spread"], target: str(c)} for c in contagion],
                caption=f"{labels['projection']} ({d_code})",
            )
            comps: List[AnyComponentSpec] = [
                HeadingSpec(level=2, text=f"{labels['heading']} — {d_code}"),
                StackSpec(
                    direction="horizontal",
                    children=[
                        KpiCardSpec(title=labels["diffusion_risk_index"], value=risk_idx, status="critical" if risk_idx >= 0.6 else ("negative" if risk_idx >= 0.4 else "positive"), caption=labels["horizon"]),
                        KpiCardSpec(title=labels["spread_velocity"], value=velocity, status="neutral", caption=str(data.get("model", "STGNN"))),
                    ],
                ),
            ]
            if edges:
                comps.append(
                    GraphViewSpec(
                        title=f"{labels['graph']} ({d_code})",
                        nodes=nodes,
                        edges=edges,
                        text_summary=labels["summary"].format(source=d_code, targets=", ".join(map(str, contagion))),
                        table_alternative=tbl_spec,
                    )
                )
            comps.append(tbl_spec)
            return ViewSpec(
                title=f"{labels['title']}: {d_code}",
                as_of=as_of,
                source_status=status,
                district_code=d_code,
                fallback=fallback,
                components=comps,
            )

        if tool_name == "dossier_summary":
            d_code = data.get("district_code", "District") if isinstance(data, dict) else "District"
            profile = data.get("profile", {}) if isinstance(data, dict) else {}
            rumors = data.get("rumors", {}) if isinstance(data, dict) else {}
            diff_fc = data.get("diffusion_forecast", {}) if isinstance(data, dict) else {}
            d_name = profile.get("name_en", d_code)
            score = profile.get("composite_index")
            pillars = profile.get("pillars", {})
            tickets = rumors.get("tickets", [])
            pillar_rows = [
                {"Pillar": "Response & SLA (/35)", "Score": _or_no_data(pillars.get("response_velocity_sla"))},
                {"Pillar": "Evidence (/35)", "Score": _or_no_data(pillars.get("evidence_grounding_provenance"))},
                {"Pillar": "Public Sentiment (/30)", "Score": _or_no_data(pillars.get("public_sentiment_risk"))},
            ]
            tbl_spec = DataTableSpec(columns=["Pillar", "Score"], rows=pillar_rows, caption=f"{d_name} Pillar Summary")
            bar_spec = BarChartSpec(
                title=f"{d_name} Executive Pillar Breakdown",
                x_key="pillar",
                y_key="score",
                data=[{"pillar": r["Pillar"], "score": float(r["Score"])} for r in pillar_rows if r["Score"] != "No data"],
                text_summary=f"{d_name} composite index is {_or_no_data(score)}{_points(score, 100) or ''} with {len(tickets)} active crisis tickets.",
                table_alternative=tbl_spec,
            )
            return ViewSpec(
                title=f"Executive Dossier: {d_name} ({d_code})",
                as_of=as_of,
                source_status=status,
                district_code=d_code,
                fallback=fallback,
                components=[
                    HeadingSpec(level=2, text=f"{d_name} ({d_code}) — Executive Intelligence Dossier"),
                    StackSpec(
                        direction="horizontal",
                        children=[
                            KpiCardSpec(title="Composite Index", value=_or_no_data(score), unit=_points(score, 100), status="positive" if float(score or 0) >= 75 else "neutral"),
                            KpiCardSpec(title="Active Crisis Tickets", value=len(tickets), status="critical" if tickets else "positive"),
                            KpiCardSpec(title="Diffusion Risk", value=diff_fc.get("diffusion_risk_index", 0.0), caption=str(diff_fc.get("spread_velocity", "N/A"))),
                        ],
                    ),
                    bar_spec,
                    tbl_spec,
                ],
            )

        if tool_name in ("search_media_and_text", "hybrid_retriever"):
            data = data or tool_result  # hybrid results are not wrapped in "data"
            snippets = (
                (data.get("snippets") or data.get("hits") or [])
                if isinstance(data, dict)
                else []
            )
            rows = [
                {
                    "Source": s.get("source_table", "text"),
                    "Title": s.get("title", ""),
                    "Snippet": s.get("snippet", ""),
                    "District": s.get("district_code") or "Statewide",
                    "Date": str(s.get("date", ""))[:10],
                }
                for s in snippets
            ]
            tbl_spec = DataTableSpec(
                columns=["Source", "Title", "Snippet", "District", "Date"],
                rows=rows,
                caption="Ranked text and media snippets matching query.",
            )
            source_counts: Dict[str, int] = {}
            for s in snippets:
                src = str(s.get("source_table", "text"))
                source_counts[src] = source_counts.get(src, 0) + 1
            comps: List[AnyComponentSpec] = [
                HeadingSpec(level=2, text="Text & Media Search Results"),
                CalloutSpec(type="info", message=f"Found {len(snippets)} relevant excerpts across media, clippings, claims, and reports."),
            ]
            if source_counts:
                comps.append(
                    _build_categorical_chart(
                        "bar",
                        "Matched Excerpts by Source",
                        "source",
                        "count",
                        [{"source": k, "count": v} for k, v in source_counts.items()],
                        f"Distribution of {len(snippets)} search hits by source dataset.",
                        tbl_spec,
                    )
                )
            comps.append(tbl_spec)
            return ViewSpec(
                title=f"Text & Media Intelligence: {str(data.get('query', ''))[:40]}",
                as_of=as_of,
                source_status=status,
                fallback=fallback,
                components=comps,
            )

        # Default fallback view for any other tool
        return ViewSpec(
            title=f"Data Summary: {tool_name.replace('_', ' ').title()}",
            as_of=as_of,
            source_status=status,
            fallback=fallback,
            components=[
                HeadingSpec(level=2, text=f"Query Output — {tool_name}"),
                TextSpec(content=f"Report generated as of {as_of} with status '{status}'."),
                DataTableSpec(
                    columns=["Key", "Value"],
                    rows=[{"Key": str(k), "Value": str(v)} for k, v in (data.items() if isinstance(data, dict) else enumerate(data))],
                    caption="Structured Metric Records",
                ),
            ],
        )
