"""Evidence Pack & Evidence Item Definitions for EUREKA Nirdeshak v2.

MANDATORY RULES:
1. Every tool returns records with a stable evidence ID (E1..En), source_table, source_id, as_of,
   source_status (live or demo), and source_url (when one exists).
2. The EvidencePack aggregates all evidence items for a given query, maintaining
   token budgets, scope restrictions, and entity/metric/value indices.
3. Every claim and every number generated in response must cite valid evidence IDs from this pack.
"""

from typing import Any, Dict, Iterable, List, Optional, Tuple
from pydantic import BaseModel, Field


_SCORE_METRICS = ("composite_index", "average_composite_index", "division_avg_composite_index", "pillar_", "net_sentiment")


class EvidenceItem(BaseModel):
    id: str  # E1, E2, ...
    entity: str  # e.g. "Thane", "MH-04", "Maharashtra", "Konkan"
    metric: Optional[str] = None  # e.g. "composite_index", "volume", "sentiment", "crisis_sla"
    value: Any = None  # e.g. 88.4, 32, "MODERATE"
    raw_data: Dict[str, Any] = Field(default_factory=dict)
    source_table: str  # e.g. "district_metrics", "incident_tickets"
    source_id: str  # e.g. "MH-04", "TKT-101"
    as_of: str  # ISO timestamp
    source_status: str  # "live" | "demo"
    source_url: Optional[str] = None  # e.g. "/district/MH-04", "/sources/ticket/101"


class EvidencePack(BaseModel):
    scope: str = "Statewide"
    token_budget: int = 4000
    items: List[EvidenceItem] = Field(default_factory=list)

    def add_item(
        self,
        entity: str,
        metric: Optional[str] = None,
        value: Any = None,
        source_table: str = "generic_data",
        source_id: str = "unknown",
        as_of: str = "",
        source_status: str = "live",
        source_url: Optional[str] = None,
        raw_data: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        # A score that was never measured is not evidence of anything.
        if value is None and metric and metric.startswith(_SCORE_METRICS):
            return None
        idx = len(self.items) + 1
        ev_id = f"E{idx}"
        item = EvidenceItem(
            id=ev_id,
            entity=str(entity),
            metric=metric,
            value=value,
            source_table=source_table,
            source_id=str(source_id),
            as_of=as_of,
            source_status=source_status,
            source_url=source_url,
            raw_data=raw_data or {},
        )
        self.items.append(item)
        return ev_id

    def extend(self, items: Iterable[EvidenceItem]) -> None:
        """Append items from another pack under this pack's own sequential IDs."""
        for item in items:
            self.items.append(item.model_copy(update={"id": f"E{len(self.items) + 1}"}))

    def get(self, evidence_id: str) -> Optional[EvidenceItem]:
        for it in self.items:
            if it.id == evidence_id:
                return it
        return None

    def to_dict_list(self) -> List[Dict[str, Any]]:
        return [it.model_dump() for it in self.items]

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()

    def to_map(self) -> Dict[str, Dict[str, Any]]:
        return {it.id: it.model_dump() for it in self.items}

    def format_for_prompt(self, limit: Optional[int] = None) -> str:
        if not self.items:
            return "No verified evidence items available in evidence pack."
        lines = []
        for it in self.items[:limit]:
            parts = [f"[{it.id}] Entity: {it.entity}"]
            if it.metric and it.value is not None:
                parts.append(f"Metric: {it.metric} = {it.value}")
            parts.append(f"Source: {it.source_table}#{it.source_id}")
            if it.source_url:
                parts.append(f"URL: {it.source_url}")
            parts.append(f"Status: {it.source_status}")
            lines.append(" | ".join(parts))
        return "\n".join(lines)


_DIV_CODE_NAMES: Dict[str, str] = {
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


def _add_headlines(pack: EvidencePack, headlines: List[Dict[str, Any]], as_of: str, source_status: str) -> None:
    for item in headlines:
        pack.add_item(
            entity=f"Collected news, {item['date']}, {item['district_code'] or 'Statewide'}", metric="title", value=item["title"],
            source_table="canonical_events", source_id=item["source_id"], as_of=as_of,
            source_status=source_status if item["verified"] else "unverified", source_url=item["source_url"],
        )


def build_evidence_pack_from_tool_data(
    tool_name: str,
    tool_data: Dict[str, Any],
    scope: str = "Statewide",
) -> EvidencePack:
    """Extract individual structured EvidenceItems from any tool execution response."""
    pack = EvidencePack(scope=scope)
    as_of = tool_data.get("as_of", "")
    source_status = tool_data.get("source_status", "live")
    data = tool_data.get("data", tool_data)

    if not isinstance(data, dict) and not isinstance(data, list):
        return pack

    # Outages and execution errors are not access-control evidence.
    error = tool_data.get("error") or (data.get("error") if isinstance(data, dict) else None)
    if error:
        if error != "PERMISSION_DENIED":
            return pack
        pack.add_item(
            entity="Authorization",
            metric="error",
            value=error,
            source_table="access_control",
            source_id="refusal",
            as_of=as_of,
            source_status=source_status,
            raw_data=data,
        )
        return pack

    records = tool_data.get("records")
    if records:
        pack.extend(build_evidence_pack_from_tool_data("records_overview", records, scope=scope).items)

    if tool_name == "records_overview":
        from eureka.copilot.records_view import records_place

        about = f" about {data['topic']}" if data["topic"] else ""
        span = f"{data['start']} to {data['end']}"
        counts = [(records_place(data), "all", data["total"])] + [
            (f"{entry['name_en']} ({entry['district_code']})", entry["district_code"], entry["count"])
            for entry in data["by_district"][:5]
            if entry["count"] and len(data["by_district"]) > 1
        ]
        for place, source_id, count in counts:
            pack.add_item(
                entity=f"{place}{about}, {span}",
                metric="official_releases",
                value=count,
                source_table="canonical_events",
                source_id=f"releases:{source_id}",
                as_of=as_of,
                source_status=source_status,
            )
        for hit in data["hits"][:5]:
            pack.add_item(
                entity=f"Official release, {hit['date']}, {hit['district_code'] or 'Statewide'}",
                metric="title",
                value=hit["title"],
                source_table="canonical_events",
                source_id=hit["source_id"],
                as_of=as_of,
                source_status=source_status,
                source_url=hit["source_url"],
            )

        _add_headlines(pack, data.get("news") or [], as_of, source_status)

    elif tool_name == "public_records":
        from eureka.copilot.public_records import public_records_evidence

        for item in public_records_evidence(data):
            pack.add_item(**item, as_of=as_of, source_status=source_status)

    elif tool_name == "verified_share":
        counts = {"official_releases": data["releases"], "verified_headlines": data["verified"]}
        if data["sees_all"]:
            counts["collected_headlines"] = data["headlines"]
            if data["percent"] is not None:
                counts["verified_percent"] = data["percent"]
        for metric, count in counts.items():
            pack.add_item(
                entity=f"News records, {data['start']} to {data['end']}", metric=metric, value=count,
                source_table="canonical_events", source_id=f"verified:{metric}", as_of=as_of, source_status=source_status,
            )

    elif tool_name == "sentiment_overview":
        for tone, count in data["counts"].items():
            pack.add_item(
                entity=f"Collected headlines, {data['start']} to {data['end']}", metric=f"{tone}_headlines", value=count,
                source_table="canonical_events", source_id=f"tone:{tone}", as_of=as_of, source_status=source_status,
            )
        _add_headlines(pack, data["hits"], as_of, source_status)

    elif tool_name == "league_table":
        districts = data.get("districts", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        group_by = tool_data.get("group_by") or (data.get("group_by") if isinstance(data, dict) else None)
        if group_by == "division" and districts:
            div_buckets: Dict[str, List[float]] = {}
            for d in districts:
                div_code = d.get("division_code", "UNKNOWN")
                div_name = _DIV_CODE_NAMES.get(div_code, div_code)
                div_buckets.setdefault(div_name, []).append(d.get("composite_index"))
            for div_name, members in div_buckets.items():
                scores = [score for score in members if score is not None]
                avg_sc = round(sum(scores) / len(scores), 2) if scores else None
                pack.add_item(
                    entity=f"{div_name} Division",
                    metric="division_district_count",
                    value=len(members),
                    source_table="division_rollups",
                    source_id=div_name,
                    as_of=as_of,
                    source_status=source_status,
                    source_url="/districts",
                    raw_data={"division": div_name, "district_count": len(members), "avg_composite_index": avg_sc},
                )
                pack.add_item(
                    entity=f"{div_name} Division",
                    metric="division_avg_composite_index",
                    value=avg_sc,
                    source_table="division_rollups",
                    source_id=f"{div_name}:avg",
                    as_of=as_of,
                    source_status=source_status,
                    source_url="/districts",
                    raw_data={"division": div_name, "district_count": len(members), "avg_composite_index": avg_sc},
                )
        for d in districts:
            d_code = d.get("district_code", "MH-XX")
            d_name = d.get("name_en", d_code)
            if d.get("rank") is not None:
                pack.add_item(
                    entity=f"{d_name} ({d_code})",
                    metric="rank",
                    value=d.get("rank"),
                    source_table="district_metrics",
                    source_id=d_code,
                    as_of=as_of,
                    source_status=source_status,
                    source_url=f"/district/{d_code}",
                    raw_data=d,
                )
            pack.add_item(
                entity=f"{d_name} ({d_code})",
                metric="composite_index",
                value=d.get("composite_index"),
                source_table="district_metrics",
                source_id=d_code,
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{d_code}",
                raw_data=d,
            )
            pillars = d.get("pillars", {})
            for p_name, p_val in pillars.items():
                pack.add_item(
                    entity=f"{d_name} ({d_code})",
                    metric=f"pillar_{p_name}",
                    value=p_val,
                    source_table="district_pillars",
                    source_id=f"{d_code}:{p_name}",
                    as_of=as_of,
                    source_status=source_status,
                    source_url=f"/district/{d_code}",
                    raw_data={"pillar": p_name, "score": p_val},
                )

    elif tool_name in ("district_profile", "pillar_breakdown"):
        d_code = data.get("district_code", "MH-XX")
        d_name = data.get("name_en") or data.get("district_name") or d_code
        if "composite_index" in data:
            pack.add_item(
                entity=f"{d_name} ({d_code})",
                metric="composite_index",
                value=data.get("composite_index"),
                source_table="district_metrics",
                source_id=d_code,
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{d_code}",
                raw_data=data,
            )
        topical_snippets = (
            tool_data.get("topical_snippets")
            if isinstance(tool_data, dict)
            else None
        ) or (data.get("topical_snippets") if isinstance(data, dict) else None) or []
        for snip in topical_snippets[:8]:
            snip_dc = snip.get("district_code") or d_code
            title = snip.get("title") or snip.get("source_table") or "Verified evidence"
            pack.add_item(
                entity=f"{title} ({snip_dc})" if snip_dc else title,
                metric="text_snippet",
                value=snip.get("snippet"),
                source_table=snip.get("source_table", "canonical_events"),
                source_id=str(snip.get("source_id", "snip")),
                as_of=snip.get("as_of", as_of),
                source_status=snip.get("source_status", source_status),
                source_url=snip.get("url"),
                raw_data=snip,
            )
        pillars = data.get("pillars", {})
        for p_name, p_val in pillars.items():
            pack.add_item(
                entity=f"{d_name} ({d_code})",
                metric=f"pillar_{p_name}",
                value=p_val,
                source_table="district_pillars",
                source_id=f"{d_code}:{p_name}",
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{d_code}",
                raw_data={"pillar": p_name, "score": p_val},
            )
        raw = data.get("raw_metrics", {})
        for r_name, r_val in raw.items():
            pack.add_item(
                entity=f"{d_name} ({d_code})",
                metric=r_name,
                value=r_val,
                source_table="raw_metrics",
                source_id=f"{d_code}:{r_name}",
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{d_code}",
                raw_data={r_name: r_val},
            )

    elif tool_name == "active_rumors":
        tickets = data.get("tickets", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        if not tickets:
            metadata = data if isinstance(data, dict) else {}
            target_entity = metadata.get("district_code") or metadata.get("scope") or "Authorized Scope"
            pack.add_item(
                entity=target_entity,
                metric="active_tickets_count",
                value=0,
                source_table="fact_check_tickets",
                source_id="zero_pending",
                as_of=as_of,
                source_status=source_status,
                source_url="/fact-check",
                raw_data={"count": 0, "status": "clear", "pending_breaches": 0},
            )
        for t in tickets:
            t_id = t.get("ticket_id", "TKT-00")
            d_code = t.get("district_code", "MH-XX")
            pack.add_item(
                entity=f"Ticket {t_id} ({d_code})",
                metric="urgency_level",
                value=t.get("urgency_level"),
                source_table="incident_tickets",
                source_id=t_id,
                as_of=as_of,
                source_status="unverified" if t.get("sample") else source_status,
                source_url=f"/sources/ticket/{t_id}",
                raw_data=t,
            )

    elif tool_name in ("compare_districts", "extreme_compare_districts"):
        districts = data.get("districts", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for d in districts:
            d_code = d.get("district_code", "MH-XX")
            d_name = d.get("name_en", d_code)
            if "rank" in d and d.get("rank") is not None:
                pack.add_item(
                    entity=f"{d_name} ({d_code})",
                    metric="rank",
                    value=d.get("rank"),
                    source_table="district_metrics",
                    source_id=d_code,
                    as_of=as_of,
                    source_status=source_status,
                    source_url=f"/district/{d_code}",
                    raw_data=d,
                )
            pack.add_item(
                entity=f"{d_name} ({d_code})",
                metric="composite_index",
                value=d.get("composite_index"),
                source_table="district_metrics",
                source_id=d_code,
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{d_code}",
                raw_data=d,
            )
            for ext_metric in (
                "canonical_events_volume",
                "mean_sentiment_polarity",
                "negative_ratio",
                "active_crisis_alerts",
                "open_rumor_tickets",
                "refuted_rumor_tickets",
                "stgnn_risk_score",
            ):
                if ext_metric in d and d.get(ext_metric) is not None:
                    pack.add_item(
                        entity=f"{d_name} ({d_code})",
                        metric=ext_metric,
                        value=d.get(ext_metric),
                        source_table=d.get("source_table", "canonical_events"),
                        source_id=f"{d_code}:{ext_metric}",
                        as_of=as_of,
                        source_status=source_status,
                        source_url=f"/district/{d_code}",
                        raw_data=d,
                    )
            if d.get("top_recurring_themes"):
                pack.add_item(
                    entity=f"{d_name} ({d_code})",
                    metric="top_recurring_themes",
                    value=", ".join(str(t) for t in d.get("top_recurring_themes", [])[:4]),
                    source_table="canonical_events",
                    source_id=f"{d_code}:themes",
                    as_of=as_of,
                    source_status=source_status,
                    source_url=f"/district/{d_code}",
                    raw_data={"themes": d.get("top_recurring_themes")},
                )

    elif tool_name == "graph_spillover_analysis":
        d_code = data.get("district_code", "MH-XX")
        d_name = data.get("district_name", d_code)
        if data.get("spillover_risk_index") is not None:
            pack.add_item(
                entity=f"{d_name} ({d_code})",
                metric="spillover_risk_index",
                value=data.get("spillover_risk_index"),
                source_table="district_boundaries",
                source_id=d_code,
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{d_code}/neighbors",
                raw_data=data,
            )
        for nbr in data.get("neighbors", [])[:8]:
            if nbr.get("contagion_risk_score") is None:
                continue
            nc = nbr.get("district_code", "MH-XX")
            n_name = nbr.get("district_name", nc)
            pack.add_item(
                entity=f"Border Neighbor {n_name} ({nc})",
                metric="contagion_risk_score",
                value=nbr.get("contagion_risk_score"),
                source_table="district_boundaries",
                source_id=f"{d_code}->{nc}",
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{nc}",
                raw_data=nbr,
            )

    elif tool_name == "temporal_anomaly_drilldown":
        d_code = data.get("district_code", "MH-XX")
        d_name = data.get("district_name", d_code)
        pack.add_item(
            entity=f"{d_name} ({d_code})",
            metric="baseline_negative_ratio",
            value=data.get("baseline_negative_ratio"),
            source_table="canonical_events",
            source_id=f"{d_code}:baseline",
            as_of=as_of,
            source_status=source_status,
            source_url=f"/district/{d_code}",
            raw_data=data,
        )
        for pk in data.get("peak_inflection_days", [])[:5]:
            pack.add_item(
                entity=f"{d_name} ({d_code}) on {pk.get('date')}",
                metric="negative_ratio",
                value=pk.get("negative_ratio"),
                source_table="canonical_events",
                source_id=f"{d_code}:{pk.get('date')}",
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{d_code}",
                raw_data=pk,
            )
        for hl in data.get("driving_headlines", [])[:5]:
            pack.add_item(
                entity=f"{d_name} ({d_code})",
                metric="driving_headline",
                value=hl.get("title"),
                source_table="canonical_events",
                source_id=str(hl.get("event_id", "ev")),
                as_of=str(hl.get("detected_at", as_of)),
                source_status=source_status,
                source_url=f"/canonical-events/{hl.get('event_id', '')}",
                raw_data=hl,
            )

    elif tool_name == "rebuttal_impact_audit":
        scope_lbl = data.get("district_code") or data.get("scope") or "Authorized Scope"
        sla = data.get("sla_adherence", {})
        measured = sla.get("sla_adherence_pct") is not None
        pack.add_item(
            entity=f"Rebuttal SLA ({scope_lbl})",
            metric="sla_adherence_pct" if measured else "total_tickets",
            value=sla.get("sla_adherence_pct") if measured else sla.get("total_tickets"),
            source_table="fact_check_tickets",
            source_id=f"{scope_lbl}:sla",
            as_of=as_of,
            source_status=source_status,
            source_url=data.get("source_url", "/fact-check"),
            raw_data=sla,
        )
        if data.get("avg_delta_24h") is not None:
            pack.add_item(
                entity=f"Rebuttal Impact ({scope_lbl})",
                metric="avg_delta_24h",
                value=data.get("avg_delta_24h"),
                source_table="fact_check_tickets",
                source_id=f"{scope_lbl}:24h",
                as_of=as_of,
                source_status=source_status,
                raw_data=data,
            )
        if data.get("avg_delta_72h") is not None:
            pack.add_item(
                entity=f"Rebuttal Impact ({scope_lbl})",
                metric="avg_delta_72h",
                value=data.get("avg_delta_72h"),
                source_table="fact_check_tickets",
                source_id=f"{scope_lbl}:72h",
                as_of=as_of,
                source_status=source_status,
                raw_data=data,
            )

    elif tool_name == "scheme_grievance_matrix":
        topic_lbl = data.get("topic", "Scheme")
        for row in data.get("matrix", []):
            dc = row.get("district_code", "MH-XX")
            dn = row.get("district_name", dc)
            pack.add_item(
                entity=f"{dn} ({dc}) — {topic_lbl}",
                metric="matching_events",
                value=row.get("matching_events"),
                source_table="canonical_events",
                source_id=f"{dc}:{topic_lbl[:20]}",
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{dc}",
                raw_data=row,
            )
        for hit in data.get("hits", [])[:6]:
            dc = hit.get("district_code")
            title = hit.get("title") or "Verified Evidence"
            pack.add_item(
                entity=f"{title} ({dc})" if dc else str(title),
                metric="text_snippet",
                value=hit.get("snippet") or hit.get("text"),
                source_table=str(hit.get("source_type") or hit.get("source_table") or "canonical_events"),
                source_id=str(hit.get("source_id") or "hit"),
                as_of=str(hit.get("as_of") or as_of),
                source_status=str(hit.get("source_status") or source_status),
                source_url=hit.get("url"),
                raw_data=hit,
            )

    elif tool_name == "forecast":
        d_code = data.get("district_code", "MH-XX")
        pack.add_item(
            entity=f"Forecast ({d_code})",
            metric="diffusion_risk_index",
            value=data.get("diffusion_risk_index"),
            source_table="diffusion_forecasts",
            source_id=d_code,
            as_of=as_of,
            source_status=source_status,
            source_url=f"/district/{d_code}/forecast",
            raw_data=data,
        )
        pack.add_item(
            entity=f"Forecast ({d_code})",
            metric="spread_velocity",
            value=data.get("spread_velocity"),
            source_table="diffusion_forecasts",
            source_id=d_code,
            as_of=as_of,
            source_status=source_status,
            source_url=f"/district/{d_code}/forecast",
            raw_data=data,
        )

    elif tool_name == "neighbors":
        d_code = data.get("district_code", "MH-XX")
        nodes = data.get("nodes", [])
        for n in nodes:
            n_id = n.get("id", "MH-XX")
            pack.add_item(
                entity=f"Neighbor ({n_id})",
                metric="adjacency",
                value=n.get("label", n_id),
                source_table="district_boundaries",
                source_id=n_id,
                as_of=as_of,
                source_status=source_status,
                source_url=f"/district/{n_id}",
                raw_data=n,
            )

    elif tool_name == "division_rollup":
        div_name = data.get("division", "Division")
        pack.add_item(
            entity=f"Division {div_name}",
            metric="average_composite_index",
            value=data.get("average_composite_index"),
            source_table="division_rollups",
            source_id=div_name,
            as_of=as_of,
            source_status=source_status,
            source_url=f"/division/{div_name}",
            raw_data=data,
        )
        pack.add_item(
            entity=f"Division {div_name}",
            metric="district_count",
            value=data.get("district_count"),
            source_table="division_rollups",
            source_id=div_name,
            as_of=as_of,
            source_status=source_status,
            source_url=f"/division/{div_name}",
            raw_data=data,
        )

    elif tool_name == "search_media_and_text":
        snippets = data.get("snippets", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for snip in snippets:
            d_code = snip.get("district_code")
            title = snip.get("title") or snip.get("source_table") or "Text Snippet"
            ent_label = f"{title} ({d_code})" if d_code else title
            pack.add_item(
                entity=ent_label,
                metric="text_snippet",
                value=snip.get("snippet"),
                source_table=snip.get("source_table", "hybrid_text_retrieval"),
                source_id=str(snip.get("source_id", "snip")),
                as_of=snip.get("as_of", as_of),
                source_status=source_status,
                source_url=snip.get("url"),
                raw_data=snip,
            )

    elif tool_name == "trend":
        d_code = data.get("district_code", "MH-XX")
        entity = f"{data.get('name_en', d_code)} ({d_code})"
        values = {
            "composite_index": data.get("composite_index"),
            f"recorded_events_last_{data.get('days')}_days": data.get("event_count"),
        }
        for metric, value in values.items():
            if value is not None:
                pack.add_item(
                    entity=entity,
                    metric=metric,
                    value=value,
                    source_table="district_metrics" if metric == "composite_index" else "canonical_events",
                    source_id=d_code,
                    as_of=as_of,
                    source_status=source_status,
                    source_url=f"/district/{d_code}",
                    raw_data=data,
                )

    else:
        # Generic dict items
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(v, (int, float, str, bool)):
                    pack.add_item(
                        entity=tool_name,
                        metric=k,
                        value=v,
                        source_table="generic_data",
                        source_id=k,
                        as_of=as_of,
                        source_status=source_status,
                        raw_data={k: v},
                    )

    return pack


def merge_subgraph_into_evidence_pack(
    pack: EvidencePack,
    subgraph: Any,
    max_triples: int = 30,
) -> int:
    """Merge knowledge subgraph triples into the EvidencePack within token limits."""
    if not subgraph or not hasattr(subgraph, "triples_raw"):
        return 0
    added = 0
    for edge in getattr(subgraph, "triples_raw", [])[:max_triples]:
        s_name = edge.get("source_name", "Source")
        t_name = edge.get("target_name", "Target")
        rel = edge.get("relation_type", "RELATED_TO")
        src_table = edge.get("source_table", "subgraph_knowledge")
        src_id = str(edge.get("source_id_ref", "rel"))
        as_of_val = edge.get("as_of", "")
        if hasattr(as_of_val, "isoformat"):
            as_of_val = as_of_val.isoformat()

        pack.add_item(
            entity=f"{s_name} -> {t_name}",
            metric=rel,
            value=f"{s_name} [{rel}] {t_name}",
            source_table=src_table,
            source_id=src_id,
            as_of=str(as_of_val),
            source_status="live",
            source_url=None,
            raw_data=edge,
        )
        added += 1
    return added


def merge_snippets_into_evidence_pack(
    pack: EvidencePack,
    snippets_data: Dict[str, Any],
    max_snippets: int = 10,
) -> int:
    """Merge ranked text snippets into the EvidencePack."""
    if not isinstance(snippets_data, dict):
        return 0
    data = snippets_data.get("data", snippets_data)
    snippets = data.get("snippets", []) if isinstance(data, dict) else []
    added = 0
    for snip in snippets[:max_snippets]:
        d_code = snip.get("district_code")
        title = snip.get("title") or snip.get("source_table") or "Text Snippet"
        ent_label = f"{title} ({d_code})" if d_code else title
        pack.add_item(
            entity=ent_label,
            metric="text_snippet",
            value=snip.get("snippet"),
            source_table=snip.get("source_table", "hybrid_text_retrieval"),
            source_id=str(snip.get("source_id", "snip")),
            as_of=snip.get("as_of", ""),
            source_status=snip.get("source_status", "live"),
            source_url=snip.get("url"),
            raw_data=snip,
        )
        added += 1
    return added


def _hit_key(hit: Dict[str, Any]) -> Tuple[str, str]:
    return (
        str(hit.get("source_type") or hit.get("source_table") or "canonical_events"),
        str(hit.get("source_id") or "unknown"),
    )


def cite_hits(pack: EvidencePack, hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Label each hit with the ID its evidence holds in the pack, or none when it is absent."""
    ids = {(it.source_table, it.source_id): it.id for it in pack.items}
    return [{**hit, "evidence_id": ids.get(_hit_key(hit))} for hit in hits]


def merge_hybrid_hits_into_evidence_pack(
    pack: EvidencePack,
    retrieval_result: Dict[str, Any],
    max_items: int = 10,
) -> int:
    """Merge 3-way hybrid_retrieve hits into an existing EvidencePack with sequential [E*] IDs."""
    if not isinstance(retrieval_result, dict):
        return 0
    data = retrieval_result.get("data", retrieval_result)
    if not isinstance(data, dict) or data.get("error"):
        return 0
    hits = data.get("hits") or data.get("snippets") or []
    as_of_default = str(data.get("as_of") or "")
    existing_keys = {(it.source_table, it.source_id) for it in pack.items}
    added = 0
    for hit in hits[:max_items]:
        src_table, src_id = _hit_key(hit)
        if (src_table, src_id) in existing_keys:
            continue
        existing_keys.add((src_table, src_id))
        d_code = hit.get("district_code")
        title = hit.get("title") or src_table or "Verified Evidence"
        entity = f"{title} ({d_code})" if d_code else str(title)
        pack.add_item(
            entity=entity,
            metric="text_snippet",
            value=hit.get("snippet") or hit.get("text"),
            source_table=src_table,
            source_id=src_id,
            as_of=str(hit.get("as_of") or as_of_default),
            source_status=str(hit.get("source_status") or "live"),
            source_url=hit.get("url"),
            raw_data=hit,
        )
        added += 1
    return added

