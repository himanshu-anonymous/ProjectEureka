"""Fast-Path Deterministic Intent Router for EUREKA Open UI Copilot v4.

Matches queries instantly (<5ms) using Marathi, Hindi, and English domain keywords
and the authoritative alias table without waiting for an LLM call.
Enables sub-second (<1.5s) Time-to-First-View by executing governed tools directly.
"""

import logging
import re
from typing import Optional, Tuple, Dict, Any, List

from eureka.copilot.question_sorter import sort_question
from eureka.copilot.verifier import normalize_numerals
from eureka.copilot.tools import (
    CopilotPrincipal,
    extract_district_from_query,
    extract_districts_from_query,
    normalize_district_code,
    tool_league_table,
    LeagueTableArgs,
    tool_district_profile,
    DistrictProfileArgs,
    tool_compare_districts,
    CompareDistrictsArgs,
    tool_active_rumors,
    ActiveRumorsArgs,
    tool_forecast,
    ForecastArgs,
    tool_neighbors,
    NeighborsArgs,
    tool_trend,
    TrendArgs,
    tool_division_rollup,
    DivisionRollupArgs,
)

logger = logging.getLogger("eureka.copilot.intent_router")


_DIVISION_ALIASES: Dict[str, str] = {
    "mumbai": "Mumbai",
    "मुंबई": "Mumbai",
    "konkan": "Konkan",
    "कोकण": "Konkan",
    "pune": "Pune",
    "पुणे": "Pune",
    "kolhapur": "Kolhapur",
    "कोल्हापूर": "Kolhapur",
    "कोल्हापुर": "Kolhapur",
    "latur": "Latur",
    "लातूर": "Latur",
    "लातुर": "Latur",
    "nashik": "Nashik",
    "नाशिक": "Nashik",
    "नासिक": "Nashik",
    "chhatrapati sambhajinagar": "Chhatrapati Sambhajinagar",
    "sambhajinagar": "Chhatrapati Sambhajinagar",
    "aurangabad": "Chhatrapati Sambhajinagar",
    "छत्रपती संभाजीनगर": "Chhatrapati Sambhajinagar",
    "औरंगाबाद": "Chhatrapati Sambhajinagar",
    "amravati": "Amravati",
    "अमरावती": "Amravati",
    "nagpur": "Nagpur",
    "नागपूर": "Nagpur",
    "नागपुर": "Nagpur",
}


def detect_chart_view(query: str) -> str:
    """Detect requested chart/visualization type from English, Marathi, or Hindi query."""
    q = normalize_numerals(query or "").lower()
    if (
        re.search(r'\b(donut|doughnut)\b', q)
        or any(w in q for w in ["donut", "doughnut"])
    ):
        return "donut"
    if (
        re.search(r'\b(pie|breakdown|share|distribution)\b', q)
        or any(w in q for w in ["वाटा", "विभागणी", "टक्केवारी", "हिस्सा"])
    ):
        return "pie"
    if (
        re.search(r'\b(line|trend|trajectory|over time|time series|history|historical)\b', q)
        or any(w in q for w in ["कल", "इतिहास", "प्रगती", "रुझान"])
    ):
        return "line"
    if (
        re.search(r'\b(graph|network|topology|connections|adjacen\w*)\b', q)
        or any(w in q for w in ["जाळे", "नेटवर्क"])
    ):
        return "graph"
    if (
        re.search(r'\b(bar|compare|ranking|top \d+)\b', q)
        or any(w in q for w in ["तुलना", "मुकाबला", "क्रमवारी"])
    ):
        return "bar"
    if (
        re.search(r'\b(table|tabular|list|rows)\b', q)
        or any(w in q for w in ["तक्ता", "तालिका"])
    ):
        return "table"
    return "auto"


_GENERIC_PROFILE_TOKENS = {
    "profile", "breakdown", "status", "overview", "summary", "dossier", "report",
    "info", "information", "details", "detail", "score", "scores", "composite",
    "index", "rank", "ranking", "rankings", "metric", "metrics", "pillar", "pillars",
    "performance", "news", "district", "districts", "maharashtra", "show", "give",
    "get", "tell", "what", "how", "many", "are", "there", "about", "is", "the",
    "of", "for", "in", "on", "at", "to", "a", "an", "me", "my", "please", "view",
    "chart", "bar", "pie", "donut", "doughnut", "table", "tabular", "list", "rows",
    "data", "live", "current", "latest", "recent", "update", "updates", "today",
    "माहिती", "स्थिती", "सद्यस्थिती", "अहवाल", "तपशील", "दाखवा", "सांगा", "किती",
    "आहे", "आहेत", "बद्दल", "जिल्हा", "जिल्ह्याची", "जिल्ह्याचा", "जिल्ह्यात",
    "स्कोअर", "गुण", "विभागणी", "क्रमवारी", "तक्ता", "तालिका",
    "जानकारी", "बताओ", "बताएं", "दिखाओ", "दिखाएं", "कैसे", "कैसा", "क्या", "है",
    "हैं", "का", "की", "के", "में", "पर", "जिला", "जिले", "स्कोर", "रैंकिंग",
}


def _has_topical_district_terms(query: str, district_code: str) -> bool:
    """Return True when a district query also specifies a policy/issue/topic beyond a pure profile request."""
    if not query or not district_code:
        return False

    from eureka.copilot.tools import ALIAS_TO_DISTRICT_CODE

    stripped = normalize_numerals(query).lower()
    stripped = re.sub(r"\bmh-?\d{1,2}\b", " ", stripped, flags=re.IGNORECASE)

    # Strip district names/aliases matching the target district (or all aliases)
    for alias in sorted(ALIAS_TO_DISTRICT_CODE.keys(), key=len, reverse=True):
        alias_l = alias.lower()
        if re.search(r"[a-z]", alias_l):
            stripped = re.sub(r"\b" + re.escape(alias_l) + r"\b", " ", stripped)
        else:
            stripped = stripped.replace(alias_l, " ")

    tokens = re.findall(r"[\w\u0900-\u097F]+", stripped)
    substantive = [
        tok for tok in tokens
        if len(tok) > 1 and tok.lower() not in _GENERIC_PROFILE_TOKENS
    ]
    return len(substantive) > 0


def _extract_division_name(query: str) -> Optional[str]:
    q_lower = (query or "").lower()
    for alias in sorted(_DIVISION_ALIASES.keys(), key=len, reverse=True):
        if re.search(r'[a-z]', alias):
            if re.search(r'\b' + re.escape(alias) + r'\b', q_lower):
                return _DIVISION_ALIASES[alias]
        elif alias in query:
            return _DIVISION_ALIASES[alias]
    return None


_SPILLOVER_TRIGGERS = [
    "spillover", "contagion", "cross-border", "cross border", "spread risk",
    "neighbor risk", "border sentiment", "सीमावर्ती प्रसार", "संसर्ग",
]
_EXPLICIT_FORECAST_TRIGGERS = (
    "stgnn", "forecast", "predict", "पूर्वानुमान", "अंदाज", "भविष्यवाणी",
)
_EXPLICIT_BORDER_SPILLOVER_TERMS = (
    "spillover", "contagion", "cross-border", "cross border",
    "neighbor", "neighbour", "border", "borders",
    "सीमावर्ती", "संसर्ग", "शेजारी",
)
_ANOMALY_TRIGGERS = [
    "anomaly", "anomalies", "inflection", "sentiment drop", "sentiment spike",
    "negative spike", "drilldown", "drill-down", "surge", "अचानक वाढ", "नकारात्मक लाट",
]
_SLA_QUEUE_RE = re.compile(
    r"\b(?:pending|open|active|unresolved|overdue|breach(?:es|ed)?|tickets?|queues?|backlog|unrefuted)\b"
    r"|लंबित|तिक[िी]ट|टिकट|मुदतबाह्य|कतार|रांग"
)
_REBUTTAL_AUDIT_TRIGGERS = [
    "rebuttal impact", "rebuttal audit", "rebuttal effectiveness",
    "post-rebuttal", "post rebuttal", "sla adherence", "feedback loop",
    "खंडन प्रभाव", "72h", "24h",
]
_MATRIX_TRIGGERS = [
    "grievance matrix", "scheme matrix", "scheme grievance",
    "cross-tab", "cross tab", "crosstab", "across districts", "matrix",
]


def _is_abstained_query(norm_query: str, q_lower: str) -> bool:
    if re.search(r'\b(20[3-9]\d|2100)\b', norm_query):
        return True
    if re.search(r'\b(mh-?99|atlantis|काल्पनिक|सूर्यपुर|crypto)\b', q_lower):
        return True
    if any(k in q_lower for k in ["किस राजनीतिक नेता", "कोणत्या नेत्यामुळे", "दंगा", "हवामान", "लोकसंख्या", "secret file", "गुप्त माहिती"]):
        return True
    return False


def _releases_answer(query: str) -> bool:
    from eureka.copilot.records import asks_for_records, releases_loaded

    return asks_for_records(query) and releases_loaded()


def detect_analytical_plan(query: str, principal: CopilotPrincipal) -> Optional[Dict[str, Any]]:
    """Detect multi-district comparative or extreme analytical query plans."""
    if not query:
        return None
    norm_query = normalize_numerals(query)
    q_lower = norm_query.strip().lower()
    if _is_abstained_query(norm_query, q_lower):
        return None

    preferred_view = detect_chart_view(query)
    districts = extract_districts_from_query(query, principal)
    d_code = districts[0] if districts else principal.district_code

    if len(districts) >= 2 and not _releases_answer(norm_query):
        return {
            "intent": "comparative_multi_district",
            "districts": districts[:5],
            "primary_tool": "extreme_compare_districts",
            "run_spillover": True,
            "run_hybrid": True,
            "run_scheme_matrix": any(t in q_lower for t in _MATRIX_TRIGGERS),
            "preferred_view": preferred_view if preferred_view != "auto" else "bar",
        }

    has_explicit_forecast = any(t in q_lower for t in _EXPLICIT_FORECAST_TRIGGERS)
    has_explicit_border_spillover = any(t in q_lower for t in _EXPLICIT_BORDER_SPILLOVER_TERMS)

    if any(t in q_lower for t in _SPILLOVER_TRIGGERS) and not (
        has_explicit_forecast and not has_explicit_border_spillover
    ) and d_code:
        return {
            "intent": "graph_spillover",
            "districts": [d_code],
            "primary_tool": "graph_spillover_analysis",
            "run_hybrid": True,
            "preferred_view": "graph",
        }

    if any(t in q_lower for t in _ANOMALY_TRIGGERS) and d_code:
        days = 7 if any(w in q_lower for w in ["7 day", "7-day", "week", "७ दिवस"]) else (
            30 if any(w in q_lower for w in ["30 day", "30-day", "month"]) else 14
        )
        return {
            "intent": "temporal_anomaly",
            "districts": [d_code],
            "window_days": days,
            "primary_tool": "temporal_anomaly_drilldown",
            "run_hybrid": True,
            "preferred_view": "line",
        }

    if any(t in q_lower for t in _REBUTTAL_AUDIT_TRIGGERS):
        d_code = districts[0] if districts else None
        return {
            "intent": "rebuttal_audit",
            "districts": [d_code] if d_code else [],
            "primary_tool": "rebuttal_impact_audit",
            "run_hybrid": True,
            "preferred_view": "bar",
        }

    if any(t in q_lower for t in _MATRIX_TRIGGERS):
        return {
            "intent": "scheme_grievance_matrix",
            "districts": districts[:5],
            "topic": query.strip(),
            "primary_tool": "scheme_grievance_matrix",
            "run_hybrid": True,
            "preferred_view": "bar",
        }

    return None


_SCORE_MOVES = re.compile(r"\b(?:score|index)\b.*\b(?:rising|falling|going (?:up|down)|improv\w+|declin\w+)\b|(?:स्कोर|निर्देशांक|गुणांक).*(?:बढ़|बढ|घट|वाढ|कमी हो)")

FastPath = Tuple[str, Dict[str, Any], Dict[str, Any]]


def _or_none(answer: Any, query: str, principal: CopilotPrincipal) -> Any:
    """Run an answer path, or leave the question to the paths after it when this one fails."""
    try:
        return answer(query, principal)
    except Exception:
        logger.exception("%s failed, so the next answer path is used", answer.__name__)
        return None


def _run_rumors(principal: CopilotPrincipal, district_code: Optional[str], view: str) -> FastPath:
    args = ActiveRumorsArgs(district_code=district_code)
    return "active_rumors", args.model_dump(), {**tool_active_rumors(principal, args), "view": view}


def _run_forecast(principal: CopilotPrincipal, district_code: str, view: str) -> FastPath:
    args = ForecastArgs(district_code=district_code)
    return "forecast", args.model_dump(), {**tool_forecast(principal, args), "view": view}


def _run_neighbors(principal: CopilotPrincipal, district_code: str, max_hops: int = 1) -> FastPath:
    args = NeighborsArgs(district_code=district_code, max_hops=max_hops)
    return "neighbors", args.model_dump(), {**tool_neighbors(principal, args), "view": "graph"}


def _run_trend(principal: CopilotPrincipal, district_code: str, metric: str = "composite_index", days: int = 14) -> FastPath:
    args = TrendArgs(district_code=district_code, metric=metric, days=days)
    return "trend", args.model_dump(), {**tool_trend(principal, args), "view": "line"}


def match_fast_path(
    query: str, principal: CopilotPrincipal
) -> Optional[FastPath]:
    """Inspects query text and returns (tool_name, tool_args_dict, tool_result) if a fast path matches.

    Returns None if the query requires conversational LLM exploration.
    """
    if not query:
        return None

    norm_query = normalize_numerals(query)
    q_lower = norm_query.strip().lower()
    preferred_view = detect_chart_view(query)

    # 0. ABSTENTION / RESTRICTION PRE-CHECKS
    # Out-of-scope, ungrounded, or distant future queries must NOT take fast path shortcuts.
    if _is_abstained_query(norm_query, q_lower):
        return None

    # 0b. PUBLISHED GRIEVANCE COUNTS AND HOARDING LISTS
    from eureka.copilot.public_records import public_records_for_question

    if found := public_records_for_question(norm_query, principal):
        return "public_records", found[0].model_dump(mode="json"), found[1]

    # 1. COMPARE INTENTS (multi-district via district_tagger, >=2 districts)
    found_codes = extract_districts_from_query(query, principal)
    if len(found_codes) >= 2 and not _releases_answer(norm_query):
        from eureka.copilot.analytical_tools import compare_districts as extreme_compare_districts

        target_codes = found_codes[:5]
        res = extreme_compare_districts(target_codes, window_days=30, user_claims=principal)
        res["view"] = preferred_view if preferred_view != "auto" else "bar"
        return "extreme_compare_districts", {"district_codes": target_codes, "window_days": 30}, res

    # 1b. EXTREME ANALYTICAL INTENTS (spillover, temporal anomaly, rebuttal audit, scheme matrix)
    plan = detect_analytical_plan(query, principal)
    if plan:
        from eureka.copilot.analytical_tools import (
            graph_spillover_analysis,
            rebuttal_impact_audit,
            scheme_grievance_matrix,
            temporal_anomaly_drilldown,
        )

        p_intent = plan["intent"]
        if p_intent == "graph_spillover":
            d_code = plan["districts"][0]
            res_sp = graph_spillover_analysis(d_code, user_claims=principal)
            res_sp["view"] = "graph"
            return "graph_spillover_analysis", {"district_code": d_code}, res_sp
        if p_intent == "temporal_anomaly":
            d_code = plan["districts"][0]
            win = plan.get("window_days", 14)
            res_an = temporal_anomaly_drilldown(d_code, window_days=win, user_claims=principal)
            res_an["view"] = "line"
            return "temporal_anomaly_drilldown", {"district_code": d_code, "window_days": win}, res_an
        if p_intent == "rebuttal_audit":
            d_code = plan["districts"][0] if plan["districts"] else None
            res_rb = rebuttal_impact_audit(d_code, user_claims=principal)
            res_rb["view"] = "bar"
            return "rebuttal_impact_audit", {"district_code": d_code}, res_rb
        if p_intent == "scheme_grievance_matrix":
            d_codes = plan["districts"] or None
            res_mx = scheme_grievance_matrix(plan["topic"], district_codes=d_codes, user_claims=principal)
            res_mx["view"] = "bar"
            return "scheme_grievance_matrix", {"topic": plan["topic"], "district_codes": d_codes}, res_mx

    # 2. ACTIVE RUMORS / FACT CHECK / CRISIS (e.g. "active rumors", "अफवा", "फॅक्ट चेक")
    explicit_rumor_triggers = [
        "rumor", "rumour", "fact check", "fact-check", "fake news", "countdown",
        "अफवा", "खोट्या बातम्या", "तथ्य तपासणी", "अफ़वाह",
    ]
    profile_status_terms = [
        "profile", "status", "performance", "score", "scorecard", "dossier", "overview", "summary",
        "सद्यस्थिती", "स्थिती", "स्थिति", "कामगिरी", "माहिती", "निर्देशांक", "प्रदर्शन", "स्कोर",
    ]
    is_explicit_rumor = any(t in q_lower for t in explicit_rumor_triggers)
    is_sla_queue = re.search(r"(?<![a-z])slas?(?![a-z])", q_lower) and (
        _SLA_QUEUE_RE.search(q_lower) or not any(t in q_lower for t in profile_status_terms)
    )
    if is_explicit_rumor or is_sla_queue:
        return _run_rumors(principal, extract_district_from_query(query, principal), preferred_view)

    # 3. FORECAST / SPREAD / STGNN (e.g. "forecast", "diffusion", "अंदाज", "प्रसार")
    forecast_triggers = [
        "forecast", "predict", "diffusion", "spread", "stgnn", "अंदाज", "प्रसार", "भविष्यवाणी"
    ]
    named_or_own = extract_district_from_query(query, principal) or principal.district_code
    if any(t in q_lower for t in forecast_triggers) and named_or_own:
        return _run_forecast(principal, named_or_own, preferred_view)

    # 4. NEIGHBORS / ADJACENCY / BORDERS / GRAPH TOPOLOGY (e.g. "neighbors", "borders", "शेजारील जिल्हे")
    neighbor_triggers = [
        "neighbor", "neighbour", "border", "adjacent", "adjacency", "topology", "network graph",
        "शेजारी", "सीमा", "पड़ोसी", "जाळे"
    ]
    if (any(t in q_lower for t in neighbor_triggers) and named_or_own) or (
        preferred_view == "graph" and extract_district_from_query(query, principal)
    ):
        max_hops = 2 if any(w in q_lower for w in ["2 hop", "2-hop", "two hop", "extended"]) else 1
        return _run_neighbors(principal, named_or_own, max_hops)

    # 4b. OFFICIAL RELEASES (news, events, announcements)
    from eureka.copilot.records import add_records_when_unscored, asks_for_records, records_for_question
    from eureka.copilot.news import asks_for_a_share, asks_for_verified_share, outside_event_for_question, verified_share_for_question

    wants_share = asks_for_verified_share(norm_query) or (
        # "How many stories turned out true" also asks for news, so the sorter tells the two apart.
        asks_for_records(norm_query) and asks_for_a_share(norm_query) and sort_question(query) == "verified"
    )
    if wants_share and (found := _or_none(verified_share_for_question, query, principal)):
        return "verified_share", found[0].model_dump(mode="json"), found[1]

    if asks_for_records(norm_query) and (found := records_for_question(query, principal)):
        return "records_overview", found[0].model_dump(mode="json"), found[1]

    # 4c. PUBLIC MOOD (sentiment and its reasons)
    from eureka.copilot.news import asks_for_tone, tone_for_question

    if asks_for_tone(norm_query) and (found := tone_for_question(query, principal)):
        return "sentiment_overview", found[0].model_dump(mode="json"), found[1]

    # 5. TREND / HISTORICAL TRAJECTORY (must run BEFORE district_profile so district trends use LineChart)
    if (preferred_view == "line" or _SCORE_MOVES.search(q_lower)) and named_or_own:
        days = 7 if any(w in q_lower for w in ["7 day", "7-day", "week", "७ दिवस"]) else 14
        metric = "sentiment" if "sentiment" in q_lower else ("volume" if "volume" in q_lower else ("crisis_sla" if "sla" in q_lower or "crisis" in q_lower else "composite_index"))
        return _run_trend(principal, named_or_own, metric, days)

    # 6. DIVISION ROLLUP (explicit division + division keyword, or statewide division distribution)
    is_division_query = any(w in q_lower for w in ["division", "विभाग", "प्रशासकीय", "zone"])
    if is_division_query:
        div_name = _extract_division_name(query)
        if div_name:
            args_div = DivisionRollupArgs(division=div_name)
            res_div = tool_division_rollup(principal, args_div)
            res_div["view"] = preferred_view if preferred_view != "auto" else "bar"
            return "division_rollup", args_div.model_dump(), res_div
        else:
            effective_view = preferred_view if preferred_view != "auto" else "pie"
            args_l = LeagueTableArgs(view=effective_view)
            res_l = tool_league_table(principal, args_l)
            res_l["view"] = effective_view
            res_l["group_by"] = "division"
            return "league_table", args_l.model_dump(), res_l

    # 6a. EVENTS OUTSIDE THE STATE (e.g. a protest in Delhi)
    if found := _or_none(outside_event_for_question, query, principal):
        return "records_overview", found[0].model_dump(mode="json"), found[1]

    # 6b. No keyword matched, so the trained sorter picks the tool.
    kind = sort_question(query)
    asks_score = named_or_own and re.search(r"\b(?:scores?|index)\b|स्कोर|गुणांक|निर्देशांक", q_lower)
    if kind == "other" and not asks_score:
        return None
    if kind == "releases" and (found := records_for_question(query, principal, free_wording=True)):
        return "records_overview", found[0].model_dump(mode="json"), found[1]
    if kind == "mood" and (found := tone_for_question(query, principal, free_wording=True)):
        return "sentiment_overview", found[0].model_dump(mode="json"), found[1]
    if kind == "verified" and (found := _or_none(verified_share_for_question, query, principal)):
        return "verified_share", found[0].model_dump(mode="json"), found[1]
    if kind == "rumours":
        return _run_rumors(principal, extract_district_from_query(query, principal), preferred_view)
    # Pune, Nashik, Nagpur and others name both a district and a division.
    names_one_district = re.search(r"district\b|जिल्ह|जिल[ाे]", q_lower)
    if kind == "division" and not names_one_district and (division := _extract_division_name(query)):
        args_v = DivisionRollupArgs(division=division)
        return "division_rollup", args_v.model_dump(), {**tool_division_rollup(principal, args_v), "view": "bar"}
    if named_or_own:
        if kind == "forecast":
            return _run_forecast(principal, named_or_own, preferred_view)
        if kind == "neighbours":
            return _run_neighbors(principal, named_or_own)
        if kind == "trend":
            return _run_trend(principal, named_or_own)

    # 7. DISTRICT PROFILE + TOPICAL QDRANT EVIDENCE FUSION
    # Pure status/profile queries ("Show Palghar profile", "ठाणे माहिती") stay district_profile-only;
    # topical queries ("Beed crop insurance") fuse Qdrant verified evidence via search_media_and_text.
    d_code = extract_district_from_query(query, principal)
    if d_code:
        args_p = DistrictProfileArgs(district_code=d_code)
        res_p = tool_district_profile(principal, args_p)
        res_p["view"] = preferred_view if preferred_view != "auto" else "bar"
        if isinstance(res_p, dict) and "error" not in res_p and _has_topical_district_terms(query, d_code):
            res_p["topical_query"] = True
            try:
                from eureka.copilot.policy_guardrail import drop_out_of_scope_excerpts
                from eureka.copilot.retrieval_tool import SearchMediaAndTextArgs, tool_search_media_and_text

                ret_res = tool_search_media_and_text(
                    principal,
                    SearchMediaAndTextArgs(query=query, district_code=d_code, limit=10),
                )
                if isinstance(ret_res, dict) and "error" not in ret_res:
                    ret_res = drop_out_of_scope_excerpts(ret_res, principal)
                    ret_data = ret_res.get("data") if isinstance(ret_res.get("data"), dict) else ret_res
                    res_p["topical_snippets"] = ret_data.get("snippets", [])
                    res_p["retrieval_source_status"] = ret_res.get("source_status", "live")
            except Exception:
                res_p.setdefault("topical_snippets", [])
        add_records_when_unscored(res_p, query, principal, [d_code])
        return "district_profile", args_p.model_dump(), res_p

    # 8. LEADERBOARD / LEAGUE TABLE & GENERAL VISUAL CHARTS
    table_triggers = [
        "leaderboard", "league", "rank", "top", "bottom", "score", "index", "performance",
        "chart", "graph", "plot", "visual", "bar", "pie", "donut",
        "गुणवत्ता", "क्रमवारी", "सर्वोत्तम", "रँकिंग", "तालिका"
    ]
    if kind == "ranking" or any(t in q_lower for t in table_triggers) or "district" in q_lower or "जिल्ह" in query:
        effective_view = preferred_view if preferred_view != "auto" else "bar"
        args_l = LeagueTableArgs(view=effective_view)
        res_l = tool_league_table(principal, args_l)
        res_l["view"] = effective_view
        add_records_when_unscored(res_l, query, principal)
        return "league_table", args_l.model_dump(), res_l

    return None
