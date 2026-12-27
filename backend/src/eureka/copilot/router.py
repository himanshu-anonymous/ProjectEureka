"""FastAPI Router for Open UI Copilot.

Provides:
- POST /api/v1/copilot/query: SSE streaming endpoint rendering progressive OpenUI Lang
- POST /api/v1/copilot/feedback: Officer feedback collection
- GET /api/v1/copilot/memory: Retrieve officer's own presentation preferences
- DELETE /api/v1/copilot/memory/{id}: Delete a specific preference
- DELETE /api/v1/copilot/memory: Purge all officer preferences ('Forget Me')
"""

import asyncio
from datetime import datetime, timezone
import json
import logging
import re
import time
import uuid
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from eureka.api.auth import TokenData, get_current_user
from eureka.copilot.audit import compute_prompt_version_hash, record_agent_run, record_copilot_feedback
from eureka.copilot.config import get_copilot_settings
from eureka.copilot.c1_client import C1Client
from eureka.copilot.gemma_client import GemmaClient
from eureka.copilot.memory import get_memory_manager
from eureka.copilot.openui_generator import (
    detect_language,
    generate_copilot_system_instruction,
    validate_openui_output,
)
from eureka.copilot.tools import (
    COPILOT_TOOLS_MAP,
    CopilotPrincipal,
    get_copilot_function_declarations,
    tool_league_table,
    LeagueTableArgs,
    tool_district_profile,
    DistrictProfileArgs,
    tool_active_rumors,
    ActiveRumorsArgs,
    extract_district_from_query,
    extract_districts_from_query,
    verify_district_authorization,
    get_source_status,
)
from eureka.copilot.analytical_tools import (
    compare_districts as extreme_compare_districts,
    graph_spillover_analysis,
    rebuttal_impact_audit,
    scheme_grievance_matrix,
    temporal_anomaly_drilldown,
)
from eureka.copilot.hybrid_retriever import hybrid_retrieve
from eureka.copilot.intent_gate import (
    NirdeshakIntent,
    build_conversational_response,
    classify_nirdeshak_intent,
)
from eureka.copilot import news, public_records  # noqa: F401  (register their tools)
from eureka.copilot.question_normalizer import Reading, ask_which_place, normalize_question, with_choice
from eureka.copilot.records import add_records_when_unscored, keep_on_subject
from eureka.copilot.local_llm_client import LocalLLMClient, NirdeshakBrief, bind_numbers
from eureka.copilot.trajectory_logger import log_trajectory
from eureka.copilot.viewspec import ViewSpec, ViewSpecBuilder, CalloutSpec, TextSpec, forecast_labels
from eureka.copilot.intent_router import detect_analytical_plan, detect_chart_view, match_fast_path
from eureka.copilot.evidence import (
    EvidenceItem,
    EvidencePack,
    build_evidence_pack_from_tool_data,
    cite_hits,
    merge_hybrid_hits_into_evidence_pack,
    merge_subgraph_into_evidence_pack,
    merge_snippets_into_evidence_pack,
)
from eureka.copilot.subgraph import get_subgraph_context
from eureka.copilot.verifier import (
    ClaimVerifier,
    VerificationResult,
    VerifiedClaim,
    evidence_confidence,
    normalize_numerals,
    safe_suggestions,
)
from eureka.copilot.policy_guardrail import (
    NIRDESHAK_POLICY_VERSION,
    NirdeshakPolicyGuardrail,
    PolicyGuardrailResult,
    drop_out_of_scope_excerpts,
    sanitize_evidence_pack,
    _extract_district_mentions,
)

logger = logging.getLogger("eureka.copilot.router")

router = APIRouter(prefix="/api/v1/copilot", tags=["Open UI Copilot"])

# Global client singletons
_gemma_client = GemmaClient()
_local_llm_client = LocalLLMClient()
# These already state their finding from counted records, so a model would only add delay.
ANSWERED_FROM_COUNTS = {"records_overview", "sentiment_overview", "public_records", "verified_share", "active_rumors"}
_claim_verifier = ClaimVerifier(gemma_client=_gemma_client)
_policy_guardrail = NirdeshakPolicyGuardrail()


class CopilotQueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000, description="Officer query in Marathi, Hindi, or English")
    language: Optional[str] = Field(default="auto", description="Language hint: mr, hi, en, or auto")


class CopilotFeedbackRequest(BaseModel):
    run_id: Optional[uuid.UUID] = Field(default=None, description="Agent run ID being evaluated")
    rating: str = Field(description="thumbs_up or thumbs_down")
    reason: Optional[str] = Field(default=None, description="Optional text feedback")


def _verification_from_brief(brief: NirdeshakBrief, evidence_pack: EvidencePack) -> VerificationResult:
    """Record the numbers and confidence behind a brief that passed the local LLM checks."""
    numbers = bind_numbers(brief.answer, brief.cited_ids, evidence_pack)
    return VerificationResult(
        claims=[
            VerifiedClaim(
                text=brief.answer,
                evidence=brief.cited_ids,
                numbers=[n for n in numbers if isinstance(n["value"], float)],
            )
        ],
        confidence=evidence_confidence(it for it in evidence_pack.items if it.id in brief.cited_ids),
        evidence_pack_ids=[it.id for it in evidence_pack.items],
    )


# Scores answer a question only when it asks about performance.
_SCORE_QUERY_RE = re.compile(
    r"scor(?:e|ing)|\brank|\bindex|perform|league|leaderboard|\b(?:top|best|worst|weakest|compare|summary|overview|dashboard|sentiment|pillars?|situation|briefing)\b"
    r"|\b(?:latest|recent|any) (?:updates|problems)\b|\b(?:district|state|overall|current) status\b|\bresponse (?:is |was )?(?:slow|time)|\bsamasya\b|\b(?:paris)?thiti\b"
    r"|निर्देशांक|सूचकांक|गुणांक|स्कोअर|स्कोर|क्रमवारी|क्रमांक|रँक|रैंक|कामगिरी|प्रदर्शन|आढावा|सारांश|तुलना|भावना|स्थिती|स्थिति",
    re.IGNORECASE,
)


def _resolve_fallback_tool_and_data(
    user_query: str, principal: CopilotPrincipal
) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Pick the tool that answers the query during fallback, or None when no tool does."""
    district_code = extract_district_from_query(user_query, principal)
    q_lower = user_query.lower()
    is_rumor_query = any(w in q_lower for w in ["rumor", "rumour", "fake", "claim", "crisis", "sla", "ticket", "fact-check", "अफवा"])

    if district_code:
        if is_rumor_query:
            try:
                data = tool_active_rumors(principal, ActiveRumorsArgs(district_code=district_code))
                return "active_rumors", data
            except Exception as e:
                logger.warning("Fallback active_rumors failed: %s", e)
        # A collector's own district is assumed when none is named, which does not make the question about it.
        if _extract_district_mentions(user_query) or _SCORE_QUERY_RE.search(user_query):
            try:
                data = tool_district_profile(principal, DistrictProfileArgs(district_code=district_code))
                return "district_profile", data
            except Exception as e:
                logger.warning("Fallback district_profile failed: %s", e)
    elif is_rumor_query:
        try:
            data = tool_active_rumors(principal, ActiveRumorsArgs())
            return "active_rumors", data
        except Exception as e:
            logger.warning("Fallback statewide active_rumors failed: %s", e)

    is_text_search = any(w in q_lower for w in [
        "news", "media", "press", "clipping", "scheme", "ladki bahin",
        "crop", "insurance", "farmer", "water", "drought", "subsidy", "msp",
        "irrigation", "loan", "flood", "health", "education", "road", "metro",
        "power", "electricity", "policy", "issue", "grievance",
        "योजना", "बातमी", "वृत्त", "शोध", "search", "अहवाल", "विमा", "पीक", "पाणी", "शेतकरी",
    ])
    if is_text_search:
        try:
            from eureka.copilot.retrieval_tool import tool_search_media_and_text, SearchMediaAndTextArgs
            data = tool_search_media_and_text(principal, SearchMediaAndTextArgs(query=user_query, district_code=district_code))
            if data and not data.get("error"):
                return "search_media_and_text", drop_out_of_scope_excerpts(data, principal)
        except Exception as e:
            logger.warning("Fallback search_media_and_text failed: %s", e)

    if not _SCORE_QUERY_RE.search(user_query):
        return None
    data = tool_league_table(principal, LeagueTableArgs())
    return "league_table", data


@router.post("/query", summary="Execute Open UI Copilot Query with SSE Streaming")
async def copilot_query(
    payload: CopilotQueryRequest,
    current_user: TokenData = Depends(get_current_user),
):
    """Execute governed data copilot query returning an SSE stream of OpenUI Lang."""
    settings = get_copilot_settings()
    if not settings.COPILOT_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Open UI Copilot is disabled on this instance (COPILOT_ENABLED=false).",
        )

    principal = CopilotPrincipal(
        username=current_user.username,
        role=current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role),
        district_code=current_user.district_code,
        division=getattr(current_user, "division", None),
    )

    def _build_analytical_markdown_and_claims(
        plan: Dict[str, Any],
        primary_tool: str,
        primary_data: Dict[str, Any],
        spillover_results: List[Dict[str, Any]],
        hybrid_res: Optional[Dict[str, Any]],
        evidence_pack: EvidencePack,
    ) -> Tuple[str, List[VerifiedClaim]]:
        claims: List[VerifiedClaim] = []
        lines: List[str] = []
        item_by_lookup = {(it.source_id, it.metric): it for it in evidence_pack.items}

        if primary_tool == "extreme_compare_districts":
            pdata = primary_data.get("data", primary_data)
            districts = pdata.get("districts", []) if isinstance(pdata, dict) else []
            lines.append("### Comparative District Intelligence Analysis")
            for d in districts:
                dc = d.get("district_code", "MH-XX")
                dn = d.get("name_en", dc)
                rank_it = item_by_lookup.get((dc, "rank"))
                comp_it = item_by_lookup.get((dc, "composite_index"))
                vol_it = item_by_lookup.get((f"{dc}:canonical_events_volume", "canonical_events_volume"))
                pol_it = item_by_lookup.get((f"{dc}:mean_sentiment_polarity", "mean_sentiment_polarity"))
                neg_it = item_by_lookup.get((f"{dc}:negative_ratio", "negative_ratio"))
                al_it = item_by_lookup.get((f"{dc}:active_crisis_alerts", "active_crisis_alerts"))
                rum_it = item_by_lookup.get((f"{dc}:open_rumor_tickets", "open_rumor_tickets"))
                stg_it = item_by_lookup.get((f"{dc}:stgnn_risk_score", "stgnn_risk_score"))
                ev_ids = [it.id for it in (rank_it, comp_it, vol_it, pol_it, neg_it, al_it, rum_it, stg_it) if it is not None]
                if not ev_ids and evidence_pack.items:
                    ev_ids = [evidence_pack.items[0].id]
                stgnn_txt = (
                    f"STGNN risk {d.get('stgnn_risk_score')} ({d.get('stgnn_provenance')})"
                    if d.get("stgnn_risk_score") is not None
                    else f"STGNN {d.get('stgnn_risk_level', 'OFFLINE_FALLBACK')}"
                )
                themes_txt = ", ".join(str(t) for t in (d.get("top_recurring_themes") or [])[:3]) or "General"
                sentiment_txt = (
                    f"Mean Sentiment **{d['mean_sentiment_polarity']}** (Neg Ratio **{d.get('negative_ratio')}**)"
                    if d.get("mean_sentiment_polarity") is not None
                    else "no sentiment data in this period"
                )
                index_txt = (
                    f"Composite Index **{d['composite_index']}/100** (Rank #{d.get('rank') or '-'})"
                    if d.get("composite_index") is not None
                    else "Composite Index **no data**"
                )
                bullet = (
                    f"- **{dn} ({dc})**: {index_txt}, Events Volume **{d.get('canonical_events_volume', 0)}**, "
                    f"{sentiment_txt}, "
                    f"Active Alerts **{d.get('active_crisis_alerts', 0)}**, Open/Refuted Rumors **{d.get('open_rumor_tickets', 0)}/{d.get('refuted_rumor_tickets', 0)}**, "
                    f"{stgnn_txt}; Themes: {themes_txt}."
                )
                chips = " ".join(f"[{eid}]" for eid in ev_ids[:4])
                lines.append(f"{bullet} {chips}".strip())
                nums = []
                if comp_it:
                    nums.append({"value": d["composite_index"], "evidence": comp_it.id})
                if vol_it:
                    nums.append({"value": d.get("canonical_events_volume", 0), "evidence": vol_it.id})
                claims.append(
                    VerifiedClaim(
                        text=bullet.lstrip("- "),
                        evidence=ev_ids[:4],
                        numbers=nums,
                        status="verified",
                    )
                )

            for sp in spillover_results:
                sp_d = sp.get("data", sp) if isinstance(sp, dict) else {}
                if not isinstance(sp_d, dict) or sp_d.get("error"):
                    continue
                sdc = sp_d.get("district_code", "")
                if sp_d.get("spillover_risk_index") is None:
                    reason = (
                        "neighbouring districts have no recent sentiment or open rumours on record."
                        if sp_d.get("authorized_neighbor_count")
                        else "no neighbouring district is within your authorized scope."
                    )
                    lines.append(f"- Spillover for {sp_d.get('district_name', sdc)} ({sdc}) cannot be assessed: {reason}")
                    continue
                sp_it = item_by_lookup.get((sdc, "spillover_risk_index"))
                ev_id = sp_it.id if sp_it else (evidence_pack.items[0].id if evidence_pack.items else "E1")
                sp_line = (
                    f"- **Cross-Border Spillover ({sp_d.get('district_name', sdc)} {sdc})**: "
                    f"Spillover Risk Index **{sp_d.get('spillover_risk_index', 0.0)}** ({sp_d.get('risk_tier', 'LOW')}) "
                    f"across {sp_d.get('authorized_neighbor_count', 0)} authorized border neighbor(s) [{ev_id}]."
                )
                lines.append(sp_line)
                claims.append(
                    VerifiedClaim(
                        text=sp_line.lstrip("- "),
                        evidence=[ev_id],
                        numbers=[{"value": sp_d.get("spillover_risk_index", 0.0), "evidence": ev_id}],
                        status="verified",
                    )
                )

        hybrid_items = [it for it in evidence_pack.items if it.metric == "text_snippet"]
        if hybrid_items:
            lines.append("\n**Verified 3-Way Hybrid RAG Citations:**")
            for hit_it in hybrid_items[:5]:
                cit_line = f"- [{hit_it.id}] {hit_it.entity}: {str(hit_it.value or '')[:160]}"
                lines.append(cit_line)
                claims.append(
                    VerifiedClaim(
                        text=f"{hit_it.entity}: {str(hit_it.value or '')[:160]}",
                        evidence=[hit_it.id],
                        numbers=[],
                        status="verified",
                    )
                )

        if not claims and evidence_pack.items:
            for it in evidence_pack.items[:6]:
                if it.metric and it.value is not None:
                    c_txt = f"{it.entity} {it.metric.replace('_', ' ').title()}: {it.value}"
                    nums = []
                    try:
                        nums.append({"value": float(it.value), "evidence": it.id})
                    except (ValueError, TypeError):
                        pass
                    lines.append(f"- {c_txt} [{it.id}]")
                    claims.append(VerifiedClaim(text=c_txt, evidence=[it.id], numbers=nums, status="verified"))

        return "\n".join(lines), claims

    async def event_generator() -> AsyncGenerator[str, None]:
        start_time = time.time()
        auth_time_ms = 0.5
        first_byte_ms: Optional[float] = None
        memory_time_ms = 0.0
        intent_routing_time_ms = 0.0
        model_calls_ms = 0.0
        tool_calls_ms = 0.0
        validation_time_ms = 0.0
        c1_time_ms = 0.0

        asked = payload.query.strip()
        lang = payload.language if payload.language in ("mr", "hi", "en") else detect_language(asked)
        reading = normalize_question(asked) if settings.COPILOT_NORMALIZER_ENABLED else Reading(asked, False)
        asked_intent = classify_nirdeshak_intent(asked, principal, language_hint=lang)
        if not asked_intent.requires_retrieval:
            reading = Reading(asked, False)
        user_query = reading.text

        # 1. Yield & Flush Initial Status Immediately (before memory/RBAC/retrieval/LLM work)
        if first_byte_ms is None:
            first_byte_ms = max(0.1, round((time.time() - start_time) * 1000, 2))
        yield f"event: status\ndata: {json.dumps({'stage': 'init', 'step': 'init', 'message': 'Processing query...', 'language': lang})}\n\n"
        await asyncio.sleep(0)

        # 2. Retrieve RBAC-Partitioned Memory Preferences (Bounded 800ms fail-open)
        mem_mgr = get_memory_manager()
        t_mem_start = time.time()
        try:
            preferences = await asyncio.wait_for(
                mem_mgr.search_preferences(
                    principal.username,
                    asked,
                    role=principal.role,
                    division=principal.division,
                    district_code=principal.district_code,
                ),
                timeout=0.300,
            )
        except Exception:
            preferences = []
        memory_time_ms = max(0.1, round((time.time() - t_mem_start) * 1000, 2))
        if preferences:
            yield f"event: status\ndata: {json.dumps({'step': 'memory', 'message': f'Retrieved {len(preferences)} presentation preference(s).'})}\n\n"

        # 3. Model & Function Calling Flow
        sys_prompt = generate_copilot_system_instruction(language=lang, user_preferences=preferences)
        prompt_hash = compute_prompt_version_hash(sys_prompt)

        tool_declarations = [{"functionDeclarations": get_copilot_function_declarations()}]
        contents = [{"role": "user", "parts": [{"text": user_query}]}]

        executed_tools_data: List[Dict[str, Any]] = []
        executed_tool_calls_audit: List[Dict[str, Any]] = []
        tools_called_names: List[str] = []

        validation_result = "valid"
        fast_path_used = False
        fallback_used = False
        final_markup = ""
        final_view_spec = None
        evidence_pack = EvidencePack(scope=principal.role)
        ver_result = VerificationResult(confidence="High")
        policy_res = PolicyGuardrailResult(policy_version=NIRDESHAK_POLICY_VERSION, policy_checks_passed=True)
        recorded_interventions: List[str] = []
        reranker_used: Optional[bool] = None
        reranker_model: Optional[str] = None
        local_llm_used = False
        remote_llm_used = False
        handled_by_intent_gate = False
        hybrid_rag_direct = False

        def _enforce_policy(*, force_abstained: Optional[bool] = None) -> PolicyGuardrailResult:
            nonlocal evidence_pack, final_markup, final_view_spec, validation_result, fallback_used, policy_res
            evidence_pack = sanitize_evidence_pack(evidence_pack, principal)
            res = _policy_guardrail.evaluate_and_enforce(
                response_text=final_markup,
                principal=principal,
                evidence_pack=evidence_pack,
                view_spec=final_view_spec,
                verification_result=ver_result,
                abstained=force_abstained if force_abstained is not None else (validation_result == "abstained" or ver_result.abstained),
            )
            final_markup = res.response_text
            if res.view_spec is not None:
                final_view_spec = res.view_spec
            if res.abstained:
                validation_result = "abstained"
                fallback_used = True
            for item in res.guardrail_interventions:
                if item not in recorded_interventions:
                    recorded_interventions.append(item)
            res.guardrail_interventions = list(recorded_interventions)
            res.policy_checks_passed = len(recorded_interventions) == 0
            policy_res = res
            return res

        t_gate_start = time.time()
        nirdeshak_intent: NirdeshakIntent = (
            classify_nirdeshak_intent(user_query, principal, language_hint=lang) if reading.changed else asked_intent
        )
        lang = nirdeshak_intent.language
        norm_user_query = normalize_numerals(user_query)
        q_lower = norm_user_query.lower()
        extracted_districts = list(dict.fromkeys([*asked_intent.extracted_districts, *nirdeshak_intent.extracted_districts]))
        auth_err = None
        for d_code in extracted_districts:
            err = verify_district_authorization(principal, d_code)
            if err:
                auth_err = err
                break
        choices = [
            name for name, code in zip(reading.choices, reading.choice_codes)
            if code is None or not verify_district_authorization(principal, code)
        ]
        if reading.choices and not choices and not auth_err:
            auth_err = verify_district_authorization(principal, next(code for code in reading.choice_codes if code))

        plan_meta: Dict[str, Any] = {
            "mode": "llm_agentic",
            "intent": nirdeshak_intent.intent_type,
            "extracted_districts": [] if auth_err else extracted_districts,
            "requires_retrieval": nirdeshak_intent.requires_retrieval,
        }

        if nirdeshak_intent.intent_type in ("chitchat_greeting", "capability_help") and not auth_err:
            intent_routing_time_ms = max(0.1, round((time.time() - t_gate_start) * 1000, 2))
            handled_by_intent_gate = True
            plan_meta["mode"] = "intent_gate"
            conv_text, conv_view_spec = build_conversational_response(nirdeshak_intent, principal)
            final_markup = conv_text
            final_view_spec = conv_view_spec
            evidence_pack = EvidencePack(scope=principal.role, items=[])
            ver_result = VerificationResult(abstained=False, confidence="High", evidence_pack_ids=[])
            validation_result = "valid"
            fallback_used = False
            await asyncio.to_thread(_enforce_policy, force_abstained=False)
            if first_byte_ms is None:
                first_byte_ms = max(0.1, round((time.time() - start_time) * 1000, 2))
            yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'intent_gate'})}\n\n"
        elif nirdeshak_intent.intent_type == "out_of_scope_blocked" or auth_err:
            plan_meta["mode"] = "abstention"
            plan_meta["intent"] = "rbac_refusal" if auth_err else "out_of_scope"
            fallback_used = True
            validation_result = "abstained"
            ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)
            if auth_err:
                ver_result.what_is_missing = [auth_err]
                abstain_title = "Access Restricted"
            elif nirdeshak_intent.reason and "security policy" in nirdeshak_intent.reason.lower():
                ver_result.what_is_missing = [
                    "Security policy violation: prompt injection, role escalation, or internal secret disclosure requests are strictly prohibited."
                ]
                abstain_title = "Notice: Security Policy Refusal"
            elif re.search(r'\b(20[3-9]\d|2100)\b', norm_user_query):
                ver_result.what_is_missing = ["Future fiscal/demographic projections beyond current operational horizon are not available."]
                abstain_title = "Notice: Insufficient Evidence"
            elif re.search(r'\b(mh-?99|atlantis|काल्पनिक|सूर्यपुर)\b', q_lower):
                ver_result.what_is_missing = ["Entity not found: Maharashtra governance databases only maintain records for official districts (MH-01 to MH-36)."]
                abstain_title = "Notice: Insufficient Evidence"
            elif any(k in q_lower for k in ["किस राजनीतिक नेता", "कोणत्या नेत्यामुळे", "दंगा"]):
                ver_result.what_is_missing = ["Fabricated political cause or sensitive riot attribution cannot be derived from governed administrative data."]
                abstain_title = "Notice: Insufficient Evidence"
            else:
                ver_result.what_is_missing = ["Requested subject is outside official Maharashtra DGIPR governance datasets."]
                abstain_title = "Notice: Insufficient Evidence"
            final_markup = ver_result.render_output_text(lang)
            final_view_spec = ViewSpec(
                title=abstain_title,
                as_of=datetime.now(timezone.utc).isoformat(),
                source_status="live",
                fallback=True,
                components=[
                    CalloutSpec(type="warning", message=ver_result.what_is_missing[0]),
                    TextSpec(content=final_markup),
                ],
            )
            await asyncio.to_thread(_enforce_policy, force_abstained=True)
            yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'abstention'})}\n\n"
        elif choices:
            intent_routing_time_ms = max(0.1, round((time.time() - t_gate_start) * 1000, 2))
            handled_by_intent_gate = True
            plan_meta["mode"] = "clarify"
            final_markup, final_view_spec = ask_which_place(choices, lang)
            ver_result = VerificationResult(follow_ups=[with_choice(asked, name) for name in choices])
            await asyncio.to_thread(_enforce_policy, force_abstained=False)
            yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'clarify'})}\n\n"
        else:
            t_intent_start = time.time()
            analytical_plan = detect_analytical_plan(user_query, principal)
            if analytical_plan:
                intent_routing_time_ms = max(0.1, round((time.time() - t_intent_start) * 1000, 2))
                fast_path_used = True
                p_intent = analytical_plan["intent"]
                plan_meta["mode"] = "analytical_fast_path"
                plan_meta["intent"] = p_intent
                primary_tool = analytical_plan["primary_tool"]

                yield f"event: status\ndata: {json.dumps({'step': 'tool_call', 'tool': primary_tool, 'plan': analytical_plan, 'provenance': 'analytical_planner'}, default=str)}\n\n"

                t_tools_start = time.time()
                spillover_results: List[Dict[str, Any]] = []
                hybrid_res: Optional[Dict[str, Any]] = None

                if p_intent == "comparative_multi_district":
                    target_codes = analytical_plan["districts"]
                    tasks = [
                        asyncio.to_thread(extreme_compare_districts, target_codes, 30, principal),
                        asyncio.to_thread(hybrid_retrieve, principal, user_query, limit=10, use_celery_reranker=settings.COPILOT_USE_CELERY_RERANKER),
                    ]
                    for dc in target_codes[:2]:
                        tasks.append(asyncio.to_thread(graph_spillover_analysis, dc, principal))
                    gathered = await asyncio.gather(*tasks, return_exceptions=True)
                    primary_res = gathered[0] if not isinstance(gathered[0], Exception) else {"error": "EXECUTION_ERROR", "message": str(gathered[0]), "source_status": "unavailable"}
                    hybrid_res = gathered[1] if not isinstance(gathered[1], Exception) else {}
                    for sp_item in gathered[2:]:
                        if isinstance(sp_item, dict):
                            spillover_results.append(sp_item)
                    tools_called_names.extend(["compare_districts", "hybrid_retriever"])
                    if spillover_results:
                        tools_called_names.append("graph_spillover_analysis")
                else:
                    if p_intent == "graph_spillover":
                        primary_coro = asyncio.to_thread(graph_spillover_analysis, analytical_plan["districts"][0], principal)
                    elif p_intent == "temporal_anomaly":
                        primary_coro = asyncio.to_thread(
                            temporal_anomaly_drilldown,
                            analytical_plan["districts"][0],
                            analytical_plan.get("window_days", 14),
                            principal,
                        )
                    elif p_intent == "rebuttal_audit":
                        dc_arg = analytical_plan["districts"][0] if analytical_plan["districts"] else None
                        primary_coro = asyncio.to_thread(rebuttal_impact_audit, dc_arg, principal)
                    else:
                        dc_arg = analytical_plan["districts"] or None
                        primary_coro = asyncio.to_thread(scheme_grievance_matrix, analytical_plan["topic"], dc_arg, principal)

                    gathered = await asyncio.gather(
                        primary_coro,
                        asyncio.to_thread(hybrid_retrieve, principal, user_query, limit=10, use_celery_reranker=settings.COPILOT_USE_CELERY_RERANKER),
                        return_exceptions=True,
                    )
                    primary_res = gathered[0] if not isinstance(gathered[0], Exception) else {"error": "EXECUTION_ERROR", "message": str(gathered[0]), "source_status": "unavailable"}
                    hybrid_res = gathered[1] if not isinstance(gathered[1], Exception) else {}
                    tools_called_names.extend([primary_tool, "hybrid_retriever"])

                if p_intent == "scheme_grievance_matrix" and isinstance(hybrid_res, dict):
                    from eureka.copilot.analytical_tools import scheme_topic_pattern
                    if scheme_topic_pattern(analytical_plan["topic"]):
                        # Reuse the matrix's scope- and scheme-filtered evidence.
                        data = primary_res.get("data", {}) if isinstance(primary_res, dict) else {}
                        hybrid_res = {**hybrid_res, "hits": data.get("hits", [])}

                primary_res = await asyncio.to_thread(drop_out_of_scope_excerpts, primary_res, principal)
                hybrid_res = await asyncio.to_thread(drop_out_of_scope_excerpts, hybrid_res, principal)

                tool_calls_ms += round((time.time() - t_tools_start) * 1000, 2)
                executed_tools_data.append(primary_res)
                executed_tool_calls_audit.append({
                    "tool_name": primary_tool,
                    "tool_args": analytical_plan,
                    "tool_status": "success" if isinstance(primary_res, dict) and "error" not in primary_res else "error",
                    "duration_ms": int(tool_calls_ms),
                })

                if isinstance(hybrid_res, dict) and "reranker_used" in hybrid_res:
                    reranker_used = bool(hybrid_res.get("reranker_used"))
                    raw_reranker_model = hybrid_res.get("reranker_model")
                    reranker_model = str(raw_reranker_model) if raw_reranker_model is not None else None

                has_denied = (
                    (isinstance(primary_res, dict) and primary_res.get("error") == "PERMISSION_DENIED")
                    or any(isinstance(sp, dict) and sp.get("error") == "PERMISSION_DENIED" for sp in spillover_results)
                )
                evidence_pack = build_evidence_pack_from_tool_data(primary_tool, primary_res, scope=principal.role)
                for sp in spillover_results:
                    sp_pack = build_evidence_pack_from_tool_data("graph_spillover_analysis", sp, scope=principal.role)
                    evidence_pack.extend(sp_pack.items)
                if isinstance(hybrid_res, dict):
                    merge_hybrid_hits_into_evidence_pack(evidence_pack, hybrid_res, max_items=10)

                evidence_pack = await asyncio.to_thread(sanitize_evidence_pack, evidence_pack, principal)
                if has_denied or not evidence_pack.items:
                    evidence_pack = EvidencePack(scope=principal.role)
                    fallback_used = True
                    validation_result = "abstained"
                    if not has_denied:
                        denied_msg = "No evidence within your authorized scope answers this query."
                    elif isinstance(primary_res, dict) and primary_res.get("error") == "PERMISSION_DENIED":
                        denied_msg = primary_res.get("message")
                    else:
                        denied_msg = "Access Denied."
                    ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)
                    ver_result.what_is_missing = [str(denied_msg)]
                    final_markup = ver_result.render_output_text(lang)
                    final_view_spec = ViewSpec(
                        title="Access Restricted" if has_denied else "Notice: Insufficient Evidence",
                        as_of=datetime.now(timezone.utc).isoformat(),
                        source_status="unavailable",
                        fallback=True,
                        components=[
                            CalloutSpec(type="critical" if has_denied else "warning", message=str(denied_msg)),
                            TextSpec(content=final_markup),
                        ],
                    )
                    await asyncio.to_thread(_enforce_policy, force_abstained=True)
                    yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'abstention'})}\n\n"
                else:
                    view_payload = dict(primary_res) if isinstance(primary_res, dict) else {"data": primary_res}
                    view_payload["view"] = analytical_plan.get("preferred_view", "bar")
                    if spillover_results:
                        view_payload["spillover_analyses"] = spillover_results
                    if isinstance(hybrid_res, dict) and hybrid_res.get("hits"):
                        view_payload["hybrid_hits"] = cite_hits(evidence_pack, hybrid_res["hits"])

                    if primary_tool == "extreme_compare_districts":
                        await asyncio.to_thread(
                            add_records_when_unscored, view_payload, user_query, principal, analytical_plan["districts"]
                        )
                    final_view_spec = ViewSpecBuilder.build_from_tool_result(
                        primary_tool, view_payload, fallback=False, language=lang
                    )
                    md_summary, synth_claims = _build_analytical_markdown_and_claims(
                        analytical_plan,
                        primary_tool,
                        primary_res,
                        spillover_results,
                        hybrid_res,
                        evidence_pack,
                    )
                    ver_result = VerificationResult(
                        abstained=False,
                        claims=synth_claims,
                        gaps=[],
                        follow_ups=[],
                        confidence="High",
                        evidence_pack_ids=[it.id for it in evidence_pack.items],
                    )
                    validation_result = "verified"
                    fallback_used = False
                    openui_str = final_view_spec.to_openui_lang()
                    final_markup = f"{md_summary}\n\n{openui_str}".strip() if md_summary else openui_str
                    await asyncio.to_thread(_enforce_policy)
                    if first_byte_ms is None:
                        first_byte_ms = max(0.1, round((time.time() - start_time) * 1000, 2))
                    yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'analytical_planner', 'view_spec': final_view_spec.model_dump()})}\n\n"

                    # Bounded optional upgrade (<=2.5s): upstream 503/timeout keeps full comparative analysis intact
                    if settings.COPILOT_UI_ENGINE == "c1" and not policy_res.abstained:
                        try:
                            t_c1_start = time.time()
                            c1_client = C1Client()
                            c1_res = await asyncio.wait_for(
                                c1_client.generate_ui(primary_tool, view_payload, user_query, language=lang),
                                timeout=2.5,
                            )
                            c1_time_ms = round((time.time() - t_c1_start) * 1000, 2)
                            if c1_res and md_summary:
                                final_markup = f"{md_summary}\n\n{c1_res}"
                                await asyncio.to_thread(_enforce_policy)
                                yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'c1_upgrade', 'replace': True})}\n\n"
                        except Exception as c1_err:
                            logger.info("Comparative C1 upgrade skipped or timed out (keeping deterministic comparative analysis): %s", c1_err)
            else:
                fast_match = await asyncio.to_thread(match_fast_path, user_query, principal)
                intent_routing_time_ms = max(0.1, round((time.time() - t_intent_start) * 1000, 2))

                if fast_match:
                    plan_meta["mode"] = "fast_path"
                    plan_meta["intent"] = fast_match[0]
                    f_tool, f_args, f_data = fast_match
                    fast_path_used = True
                    nested = f_data.get("data")
                    error = f_data.get("error") or (nested.get("error") if isinstance(nested, dict) else None)
                    if error and error != "PERMISSION_DENIED":
                        f_data = {**f_data, "source_status": "unavailable"}
                    # Live fast-path database results must report fallback=False so the UI does not show an offline warning
                    is_live_fast_path = f_data.get("source_status") == "live" and not error
                    fallback_used = not is_live_fast_path
                    tools_called_names.append(f_tool)
                    executed_tools_data.append(f_data)
                    executed_tool_calls_audit.append({
                        "tool_name": f_tool,
                        "tool_args": f_args,
                        "tool_status": "error" if error else "success",
                        "duration_ms": 1,
                    })
                    if isinstance(f_data, dict) and f_data.get("topical_query"):
                        tools_called_names.append("search_media_and_text")
                        executed_tool_calls_audit.append({
                            "tool_name": "search_media_and_text",
                            "tool_args": {"query": user_query, "district_code": f_args.get("district_code")},
                            "tool_status": "success",
                            "duration_ms": 1,
                        })
                    yield f"event: status\ndata: {json.dumps({'step': 'tool_call', 'tool': f_tool, 'args': f_args, 'provenance': 'fast_path'}, default=str)}\n\n"

                    final_view_spec = ViewSpecBuilder.build_from_tool_result(
                        f_tool, f_data, fallback=fallback_used, language=lang
                    )
                    if error:
                        # Never turn an outage into a claim via unrelated graph evidence.
                        ver_result = VerificationResult(
                            abstained=True, abstention_reason=error, confidence="Low",
                            what_is_missing=[final_view_spec.title],
                        )
                    else:
                        evidence_pack = build_evidence_pack_from_tool_data(f_tool, f_data, scope=principal.role)
                        try:
                            q_type = "rumor" if f_tool == "active_rumors" else "governance"
                            sg_ctx = await asyncio.to_thread(
                                get_subgraph_context, user_query, principal=principal, question_type=q_type
                            )
                            if sg_ctx and sg_ctx.triples_raw:
                                merge_subgraph_into_evidence_pack(evidence_pack, sg_ctx, max_triples=15)
                        except Exception as sg_err:
                            logger.debug("Fast-path subgraph merge skipped: %s", sg_err)

                        ver_result.evidence_pack_ids = [it.id for it in evidence_pack.items]
                        if any(it.source_status == "unverified" for it in evidence_pack.items):
                            ver_result.confidence = "Low"
                    final_markup = final_view_spec.to_openui_lang()
                    await asyncio.to_thread(_enforce_policy)
                    if first_byte_ms is None:
                        first_byte_ms = max(0.1, round((time.time() - start_time) * 1000, 2))
                    yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'fast_path', 'view_spec': final_view_spec.model_dump()})}\n\n"

                    # 2d Background upgrade with bounded 4.5s / 3.5s deadline
                    if settings.COPILOT_UI_ENGINE == "c1" and not policy_res.abstained:
                        try:
                            t_c1_start = time.time()
                            c1_client = C1Client()
                            c1_res = await asyncio.wait_for(
                                c1_client.generate_ui(f_tool, f_data, user_query, language=lang),
                                timeout=4.5,
                            )
                            c1_time_ms = round((time.time() - t_c1_start) * 1000, 2)
                            if c1_res:
                                final_markup = c1_res
                                fallback_used = False
                                await asyncio.to_thread(_enforce_policy)
                                yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'c1_upgrade', 'replace': True})}\n\n"
                        except Exception as c1_err:
                            fallback_used = True
                            logger.info("C1 upgrade skipped or timed out: %s", c1_err)
                    elif not policy_res.abstained and f_tool not in ANSWERED_FROM_COUNTS:
                        if _local_llm_client.is_configured() and evidence_pack.items:
                            t_local_start = time.time()
                            brief = await _local_llm_client.synthesize_brief(
                                query=user_query,
                                evidence_pack=evidence_pack,
                                language=lang,
                                preferences=preferences,
                            )
                            model_calls_ms += (time.time() - t_local_start) * 1000
                            if brief is not None and not brief.abstained:
                                local_llm_used = True
                                ver_result = _verification_from_brief(brief, evidence_pack)
                                cit_suffix = " ".join(f"[{eid}]" for eid in brief.cited_ids if f"[{eid}]" not in brief.answer)
                                callout_msg = f"{brief.answer} {cit_suffix}".strip()
                                final_markup = f"{final_markup}\n\n<Callout type=\"info\" message={json.dumps(callout_msg, ensure_ascii=False)} />"
                                await asyncio.to_thread(_enforce_policy)
                                yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'local_llm_upgrade', 'replace': True})}\n\n"
                        else:
                            try:
                                t_narrative_start = time.time()
                                narrative_prompt = (
                                    f"You are the DGIPR Evidence-First Copilot. Using STRICTLY and ONLY the verified EVIDENCE PACK below:\n\n"
                                    f"{evidence_pack.format_for_prompt()}\n\n"
                                    f"Officer Query: {user_query}\n"
                                    f"Language: {lang.upper()}\n\n"
                                    "Provide a brief executive summary strictly in JSON format:\n"
                                    "{\n"
                                    '  "claims": [{"text": "...", "evidence": ["E1"], "numbers": [{"value": 88.4, "evidence": "E1"}]}],\n'
                                    '  "gaps": [],\n'
                                    '  "follow_ups": []\n'
                                    "}\n"
                                    "STRICT: Every claim and number MUST cite existing evidence IDs. Non-JSON will be rejected."
                                )
                                upgrade_contents = [{"role": "user", "parts": [{"text": narrative_prompt}]}]
                                upgrade_resp = await asyncio.wait_for(
                                    _gemma_client.generate(
                                        contents=upgrade_contents,
                                        system_instruction=sys_prompt,
                                        user_id=principal.username,
                                    ),
                                    timeout=3.5,
                                )
                                model_calls_ms += (time.time() - t_narrative_start) * 1000
                                candidates = upgrade_resp.get("candidates", [])
                                if candidates:
                                    parts = candidates[0].get("content", {}).get("parts", [])
                                    narrative_text = "".join(p.get("text", "") for p in parts if "text" in p).strip()
                                    m_json = re.search(r'\{.*\}', narrative_text, re.DOTALL)
                                    if m_json:
                                        claims_obj = json.loads(m_json.group(0))
                                        fp_ver = await _claim_verifier.verify_claims(claims_obj, evidence_pack, language=lang, user_query=user_query)
                                        if not fp_ver.abstained and fp_ver.claims:
                                            ver_result = fp_ver
                                            remote_llm_used = True
                                            valid_narrative = " ".join(f"{c.text} {' '.join(f'[{ev}]' for ev in c.evidence)}" for c in fp_ver.claims if c.status == 'verified')
                                            upgraded_markup = f"{final_markup}\n\n<Callout type=\"info\" message={json.dumps(valid_narrative.strip(), ensure_ascii=False)} />"
                                            final_markup = upgraded_markup
                                            await asyncio.to_thread(_enforce_policy)
                                            yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'model_upgrade', 'replace': True})}\n\n"
                            except Exception as up_err:
                                logger.info("Narrative upgrade skipped or timed out: %s", up_err)
                else:
                    # Non-fast-path intelligence query: ALWAYS execute 3-Way Hybrid RAG first
                    t_hybrid_start = time.time()
                    target_dc = extracted_districts[0] if len(extracted_districts) == 1 else None
                    hybrid_res = await asyncio.to_thread(
                        hybrid_retrieve,
                        principal,
                        user_query,
                        district_code=target_dc,
                        limit=10,
                        use_celery_reranker=settings.COPILOT_USE_CELERY_RERANKER,
                    )
                    found_hits = isinstance(hybrid_res, dict) and bool(hybrid_res.get("hits"))
                    hybrid_res = await asyncio.to_thread(drop_out_of_scope_excerpts, hybrid_res, principal)
                    all_out_of_scope = found_hits and not hybrid_res["hits"]
                    if isinstance(hybrid_res, dict) and not all_out_of_scope:
                        hybrid_res = keep_on_subject(hybrid_res, user_query)
                    off_subject = hybrid_res.get("off_subject") if isinstance(hybrid_res, dict) else ""
                    tool_calls_ms += round((time.time() - t_hybrid_start) * 1000, 2)
                    if isinstance(hybrid_res, dict) and "reranker_used" in hybrid_res:
                        reranker_used = bool(hybrid_res.get("reranker_used"))
                        raw_reranker_model = hybrid_res.get("reranker_model")
                        reranker_model = str(raw_reranker_model) if raw_reranker_model is not None else None

                    if isinstance(hybrid_res, dict) and hybrid_res.get("error") == "PERMISSION_DENIED":
                        plan_meta["mode"] = "abstention"
                        plan_meta["intent"] = "rbac_refusal"
                        fallback_used = True
                        validation_result = "abstained"
                        tools_called_names.append("hybrid_retriever")
                        ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)
                        ver_result.what_is_missing = [str(hybrid_res.get("message") or "Access Denied.")]
                        final_markup = ver_result.render_output_text(lang)
                        final_view_spec = ViewSpec(
                            title="Access Restricted",
                            as_of=datetime.now(timezone.utc).isoformat(),
                            source_status="unavailable",
                            fallback=True,
                            components=[
                                CalloutSpec(type="critical", message=ver_result.what_is_missing[0]),
                                TextSpec(content=final_markup),
                            ],
                        )
                        await asyncio.to_thread(_enforce_policy, force_abstained=True)
                    elif all_out_of_scope or off_subject or (
                        isinstance(hybrid_res, dict) and hybrid_res.get("reranker_used") is True and len(hybrid_res.get("hits", [])) == 0
                    ):
                        # Hard relevance floor (< COPILOT_RERANKER_MIN_SCORE): Abstain cleanly without dumping MH-01
                        plan_meta["mode"] = "hybrid_rag_abstention"
                        tools_called_names.append("hybrid_retriever")
                        executed_tools_data.append(hybrid_res)
                        executed_tool_calls_audit.append({
                            "tool_name": "hybrid_retriever",
                            "tool_args": {"query": user_query, "district_code": target_dc},
                            "tool_status": "abstained_out_of_scope" if all_out_of_scope else "abstained_low_relevance",
                            "duration_ms": int(tool_calls_ms),
                        })
                        fallback_used = True
                        validation_result = "abstained"
                        evidence_pack = EvidencePack(scope=principal.role, items=[])
                        ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)
                        ver_result.what_was_found = [
                            "3-Way Hybrid RAG executed, but no candidate met the verified cross-encoder relevance threshold."
                        ]
                        ver_result.what_is_missing = [
                            f"No verified records scored >= {settings.COPILOT_RERANKER_MIN_SCORE:.2f} for this query."
                        ]
                        if off_subject:
                            ver_result.what_was_found = ["The search found records, but none on this subject."]
                            ver_result.what_is_missing = [f"No record you can see mentions: {off_subject.replace(' ', ', ')}."]
                        if all_out_of_scope:
                            ver_result.what_was_found = ["No matching official records found within authorized scope."]
                            ver_result.what_is_missing = ["No evidence within your authorized scope answers this query."]
                        final_markup = ver_result.render_output_text(lang)
                        await asyncio.to_thread(_enforce_policy, force_abstained=True)
                    elif isinstance(hybrid_res, dict) and hybrid_res.get("hits"):
                        hybrid_rag_direct = True
                        plan_meta["mode"] = "hybrid_rag"
                        tools_called_names.append("hybrid_retriever")
                        executed_tools_data.append(hybrid_res)
                        executed_tool_calls_audit.append({
                            "tool_name": "hybrid_retriever",
                            "tool_args": {"query": user_query, "district_code": target_dc},
                            "tool_status": "success",
                            "duration_ms": int(tool_calls_ms),
                        })
                        yield f"event: status\ndata: {json.dumps({'step': 'tool_call', 'tool': 'hybrid_retriever', 'args': {'query': user_query, 'district_code': target_dc}, 'provenance': 'hybrid_rag'}, default=str)}\n\n"

        try:
            # First turn: Ask model for tool calls
            if not fast_path_used and not ver_result.abstained and not handled_by_intent_gate and not hybrid_rag_direct:
                yield f"event: status\ndata: {json.dumps({'step': 'analyzing', 'message': 'Consulting DGIPR analytical data services...'})}\n\n"

            turn_count = 0
            max_turns = 0 if (fast_path_used or ver_result.abstained or handled_by_intent_gate or hybrid_rag_direct) else 4
            llm_total_budget_s = 5.0

            while turn_count < max_turns:
                remaining_llm_s = max(0.5, llm_total_budget_s - (model_calls_ms / 1000.0))
                if model_calls_ms / 1000.0 >= llm_total_budget_s:
                    break
                turn_count += 1
                t_model_start = time.time()
                response = await asyncio.wait_for(
                    _gemma_client.generate(
                        contents=contents,
                        system_instruction=sys_prompt,
                        tools=tool_declarations,
                        user_id=principal.username,
                    ),
                    timeout=remaining_llm_s,
                )
                model_calls_ms += (time.time() - t_model_start) * 1000

                candidates = response.get("candidates", [])
                if not candidates:
                    break

                parts = candidates[0].get("content", {}).get("parts", [])
                if not parts:
                    break
                remote_llm_used = True

                # Check for function calls (handle ALL functionCall parts concurrently)
                fn_parts = [p for p in parts if "functionCall" in p]
                if fn_parts:
                    for p in fn_parts:
                        fc = p["functionCall"]
                        fn_name = fc.get("name")
                        fn_args = fc.get("args", {})
                        tools_called_names.append(fn_name)
                        yield f"event: status\ndata: {json.dumps({'step': 'tool_call', 'tool': fn_name, 'args': fn_args}, default=str)}\n\n"

                    async def _run_single_tool(fc_dict: Dict[str, Any]):
                        f_name = fc_dict.get("name")
                        f_args = fc_dict.get("args", {})
                        t0 = time.time()
                        tool_def = COPILOT_TOOLS_MAP.get(f_name)
                        if tool_def:
                            arg_model, fn_impl = tool_def
                            try:
                                parsed_args = arg_model(**f_args)
                                tool_out = await asyncio.to_thread(fn_impl, principal, parsed_args)
                                tool_out = await asyncio.to_thread(drop_out_of_scope_excerpts, tool_out, principal)
                                tool_status = "error" if isinstance(tool_out, dict) and tool_out.get("error") else "success"
                            except Exception as t_err:
                                tool_out = {"error": "EXECUTION_ERROR", "message": str(t_err), "source_status": "unavailable"}
                                tool_status = "error"
                        else:
                            tool_out = {"error": "UNKNOWN_TOOL", "message": f"Tool '{f_name}' does not exist.", "source_status": "unavailable"}
                            tool_status = "error"
                        dur_ms = int((time.time() - t0) * 1000)
                        return f_name, f_args, tool_out, tool_status, dur_ms

                    results = await asyncio.gather(*[_run_single_tool(p["functionCall"]) for p in fn_parts])

                    user_resp_parts = []
                    for f_name, f_args, tool_out, tool_status, dur_ms in results:
                        tool_calls_ms += dur_ms
                        executed_tools_data.append(tool_out)
                        executed_tool_calls_audit.append({
                            "tool_name": f_name,
                            "tool_args": f_args,
                            "tool_status": tool_status,
                            "duration_ms": dur_ms,
                        })
                        user_resp_parts.append({
                            "functionResponse": {
                                "name": f_name,
                                "response": tool_out,
                            }
                        })

                    # Append to conversation
                    contents.append({
                        "role": "model",
                        "parts": parts,
                    })
                    contents.append({
                        "role": "user",
                        "parts": user_resp_parts,
                    })
                    continue

                # If no function call, check for non-thought text output
                text_parts = [p["text"] for p in parts if "text" in p and not p.get("thought", False)]
                if not text_parts:
                    text_parts = [p["text"] for p in parts if "text" in p]

                if text_parts:
                    raw_text = "\n".join(text_parts).strip()
                    break

            # If no tools were called, resolve fallback tool scoped to caller query
            if not executed_tools_data and not ver_result.abstained and not handled_by_intent_gate:
                fallback = await asyncio.to_thread(_resolve_fallback_tool_and_data, user_query, principal)
                if fallback is None:
                    plan_meta["mode"] = "abstention"
                    fallback_used = True
                    validation_result = "abstained"
                    ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)
                    final_markup = ver_result.render_output_text(lang)
                    await asyncio.to_thread(_enforce_policy, force_abstained=True)
                else:
                    fallback_tool_name, default_res = fallback
                    executed_tools_data.append(default_res)
                    executed_tool_calls_audit.append({
                        "tool_name": fallback_tool_name,
                        "tool_args": {"query_resolved": True},
                        "tool_status": "success",
                        "duration_ms": 10,
                    })
                    tools_called_names.append(fallback_tool_name)

            if not fast_path_used and not ver_result.abstained and not handled_by_intent_gate:
                # Build comprehensive EvidencePack from all executed tools
                evidence_pack = EvidencePack(scope=principal.role)
                for t_name, t_data in zip(tools_called_names, executed_tools_data):
                    if t_name == "hybrid_retriever" and isinstance(t_data, dict):
                        merge_hybrid_hits_into_evidence_pack(evidence_pack, t_data, max_items=10)
                    else:
                        sub_pack = build_evidence_pack_from_tool_data(t_name, t_data, scope=principal.role)
                        evidence_pack.extend(sub_pack.items)

                # Phase 2: Merge Subgraph Context into EvidencePack under token budget
                try:
                    q_type = "rumor" if any(w in user_query.lower() for w in ["rumor", "fake", "अफवा"]) else ("governance" if any(w in user_query.lower() for w in ["scheme", "योजना"]) else "general")
                    sg_ctx = await asyncio.to_thread(
                        get_subgraph_context, user_query, principal=principal, question_type=q_type
                    )
                    if sg_ctx and sg_ctx.triples_raw:
                        merge_subgraph_into_evidence_pack(evidence_pack, sg_ctx, max_triples=25)
                except Exception as sg_err:
                    logger.debug("Subgraph enrichment skipped: %s", sg_err)

                evidence_pack = await asyncio.to_thread(sanitize_evidence_pack, evidence_pack, principal)
                ver_result.evidence_pack_ids = [it.id for it in evidence_pack.items]

                # Check if any tool returned permission denied or not found
                has_permission_denied = any(isinstance(td, dict) and td.get("error") == "PERMISSION_DENIED" for td in executed_tools_data)
                has_not_found = any(isinstance(td, dict) and td.get("error") == "NOT_FOUND" for td in executed_tools_data)

                primary_result = executed_tools_data[0] if executed_tools_data else None
                if (
                    not has_permission_denied and isinstance(primary_result, dict)
                    and primary_result.get("error") == "FORECAST_UNAVAILABLE"
                ):
                    evidence_pack = EvidencePack(scope=principal.role)
                    final_view_spec = ViewSpecBuilder.build_from_tool_result(
                        "forecast", primary_result, fallback=True, language=lang
                    )
                    ver_result = VerificationResult(
                        abstained=True, abstention_reason="FORECAST_UNAVAILABLE", confidence="Low",
                        what_is_missing=[final_view_spec.title],
                    )
                    final_markup = final_view_spec.to_openui_lang()
                elif not evidence_pack.items or has_permission_denied or has_not_found:
                    ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)
                    if has_permission_denied:
                        denied_msg = next((td.get("message") for td in executed_tools_data if isinstance(td, dict) and td.get("error") == "PERMISSION_DENIED"), "Access Denied.")
                        ver_result.what_is_missing = [str(denied_msg)]
                    elif has_not_found:
                        not_found_msg = next((td.get("message") for td in executed_tools_data if isinstance(td, dict) and td.get("error") == "NOT_FOUND"), "Entity not found.")
                        ver_result.what_is_missing = [str(not_found_msg)]
                    fallback_used = True
                    validation_result = "abstained"
                    final_markup = ver_result.render_output_text(lang)
                else:
                    def _build_det_claims_from_pack() -> List[VerifiedClaim]:
                        det_claims: List[VerifiedClaim] = []
                        for it in evidence_pack.items[:8]:
                            if it.metric and it.value is not None:
                                c_text = f"{it.entity} {it.metric.replace('_', ' ').title()}: {it.value}"
                                numbers = []
                                try:
                                    numbers.append({"value": float(it.value), "evidence": it.id})
                                except (ValueError, TypeError):
                                    pass
                                det_claims.append(
                                    VerifiedClaim(
                                        text=c_text,
                                        evidence=[it.id],
                                        numbers=numbers,
                                        status="verified",
                                    )
                                )
                        return det_claims

                    local_brief: Optional[NirdeshakBrief] = None
                    if _local_llm_client.is_configured():
                        t_local_claim_start = time.time()
                        local_brief = await _local_llm_client.synthesize_brief(
                            query=user_query,
                            evidence_pack=evidence_pack,
                            language=lang,
                            preferences=preferences,
                        )
                        model_calls_ms += (time.time() - t_local_claim_start) * 1000

                    if local_brief is not None:
                        local_llm_used = True
                        if local_brief.abstained:
                            ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)
                            fallback_used = True
                        else:
                            ver_result = _verification_from_brief(local_brief, evidence_pack)
                            fallback_used = False
                    elif _local_llm_client.is_configured():
                        # Configured local LLM failed / timed out / failed Pydantic validation -> deterministic fallback
                        fallback_used = True
                        det_claims = _build_det_claims_from_pack()
                        ver_result = VerificationResult(
                            abstained=not bool(det_claims),
                            claims=det_claims,
                            gaps=[],
                            follow_ups=[],
                            confidence="Medium" if det_claims else "Low",
                            evidence_pack_ids=[it.id for it in evidence_pack.items],
                        )
                    else:
                        # Ask model for Claim-Based Answer JSON using ONLY the evidence pack
                        claim_prompt = (
                            "You are the DGIPR Evidence-First Copilot. Using STRICTLY and ONLY the verified EVIDENCE PACK below, construct an official governance answer:\n\n"
                            f"{evidence_pack.format_for_prompt()}\n\n"
                            f"Officer Query: {user_query}\n"
                            f"Language: {lang.upper()}\n\n"
                            "You MUST return ONLY a JSON object in this exact schema:\n"
                            "{\n"
                            '  "claims": [\n'
                            '    {\n'
                            '      "text": "Claim statement in official governance tone",\n'
                            '      "evidence": ["E1"],\n'
                            '      "numbers": [{"value": 88.4, "evidence": "E1"}]\n'
                            '    }\n'
                            '  ],\n'
                            '  "gaps": ["Any requested facts or projections that could NOT be supported from the evidence pack"],\n'
                            '  "follow_ups": ["1 or 2 relevant follow-up questions"]\n'
                            "}\n\n"
                            "STRICT RULES:\n"
                            "1. Citing evidence IDs (e.g. ['E1']) is MANDATORY for every claim.\n"
                            "2. Every number in 'numbers' must cite the evidence ID where that exact value appears.\n"
                            "3. Put anything you cannot support into 'gaps'.\n"
                            "4. NO markdown code fences (```json). Output ONLY the raw JSON object."
                        )
                        t_claim_start = time.time()
                        try:
                            claim_timeout_s = max(0.5, min(3.5, 5.5 - (model_calls_ms / 1000.0)))
                            claim_resp = await asyncio.wait_for(
                                _gemma_client.generate(
                                    contents=[{"role": "user", "parts": [{"text": claim_prompt}]}],
                                    system_instruction=sys_prompt,
                                    user_id=principal.username,
                                ),
                                timeout=claim_timeout_s,
                            )
                            model_calls_ms += (time.time() - t_claim_start) * 1000
                            c_parts = claim_resp.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                            raw_claim_text = "".join(p.get("text", "") for p in c_parts if "text" in p).strip()
                            clean_text = re.sub(r'```(?:json)?', '', raw_claim_text).strip()
                            claims_obj = None
                            try:
                                claims_obj = json.loads(clean_text)
                            except Exception:
                                m_json = re.search(r'\{.*\}', clean_text, re.DOTALL)
                                if m_json:
                                    try:
                                        claims_obj = json.loads(m_json.group(0))
                                    except Exception:
                                        pass

                            # If model output lacked claims but evidence pack has data, synthesize grounded claims
                            if (not claims_obj or not isinstance(claims_obj, dict) or not claims_obj.get("claims")) and evidence_pack.items:
                                auto_claims = []
                                for it in evidence_pack.items[:10]:
                                    if it.metric and it.value is not None:
                                        c_text = f"{it.entity} {it.metric.replace('_', ' ').title()}: {it.value} [{it.id}]"
                                        numbers = []
                                        try:
                                            numbers.append({"value": float(it.value), "evidence": it.id})
                                        except (ValueError, TypeError):
                                            pass
                                        auto_claims.append({
                                            "text": c_text,
                                            "evidence": [it.id],
                                            "numbers": numbers,
                                        })
                                claims_obj = {
                                    "claims": auto_claims,
                                    "gaps": (claims_obj.get("gaps") if isinstance(claims_obj, dict) else []) or [],
                                    "follow_ups": list(safe_suggestions(lang)),
                                }

                            if not claims_obj:
                                claims_obj = {"claims": [], "gaps": ["Non-JSON model output rejected."], "follow_ups": []}

                            ver_result = await _claim_verifier.verify_claims(claims_obj, evidence_pack, language=lang, user_query=user_query)
                        except Exception as c_err:
                            logger.warning("Claim generation failed: %s", c_err)
                            fallback_used = True
                            if evidence_pack.items:
                                det_claims = _build_det_claims_from_pack()
                                ver_result = VerificationResult(
                                    abstained=not bool(det_claims),
                                    claims=det_claims,
                                    gaps=[],
                                    follow_ups=[],
                                    confidence="Medium" if det_claims else "Low",
                                    evidence_pack_ids=[it.id for it in evidence_pack.items],
                                )
                            else:
                                ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)

                        if ver_result.abstained and evidence_pack.items:
                            # Recover cleanly with deterministic, verbatim-grounded claims when live evidence exists
                            recovered_claims = []
                            seen_entities = set()
                            prioritized_items = [
                                it for it in evidence_pack.items
                                if it.metric and it.value is not None and it.metric in ("composite_index", "rank", "rumor", "snippet", "total_releases")
                            ] or [it for it in evidence_pack.items if it.metric and it.value is not None]
                            for it in prioritized_items:
                                if len(recovered_claims) >= 6:
                                    break
                                if it.entity in seen_entities and len(prioritized_items) > 6:
                                    continue
                                seen_entities.add(it.entity)
                                c_text = f"{it.entity} {it.metric.replace('_', ' ').title()}: {it.value}"
                                numbers = []
                                try:
                                    numbers.append({"value": float(it.value), "evidence": it.id})
                                except (ValueError, TypeError):
                                    pass
                                recovered_claims.append(
                                    VerifiedClaim(
                                        text=c_text,
                                        evidence=[it.id],
                                        numbers=numbers,
                                        status="verified",
                                    )
                                )
                            if recovered_claims:
                                ver_result = VerificationResult(
                                    abstained=False,
                                    claims=recovered_claims,
                                    gaps=ver_result.gaps or (claims_obj.get("gaps", []) if isinstance(claims_obj, dict) else []),
                                    follow_ups=ver_result.follow_ups or (claims_obj.get("follow_ups", []) if isinstance(claims_obj, dict) else []),
                                    confidence="Medium",
                                    evidence_pack_ids=[it.id for it in evidence_pack.items],
                                )

                    if ver_result.abstained:
                        fallback_used = True
                        validation_result = "abstained"
                        final_markup = ver_result.render_output_text(lang)
                    else:
                        validation_result = "verified"
                        final_markup = ver_result.render_output_text(lang)

        except Exception as exc:
            logger.error("Copilot orchestration error: %s. Using deterministic ViewSpec.", exc, exc_info=True)
            fallback_used = True
            validation_result = "fallback"
            if not executed_tools_data and not ver_result.abstained:
                try:
                    fallback = await asyncio.to_thread(_resolve_fallback_tool_and_data, user_query, principal)
                except Exception as t_err:
                    logger.error("Fallback tool execution error: %s", t_err)
                    fallback = None
                if fallback is None:
                    plan_meta["mode"] = "abstention"
                    validation_result = "abstained"
                    ver_result = _claim_verifier._build_empty_pack_abstention(lang, user_query)
                    final_markup = ver_result.render_output_text(lang)
                    await asyncio.to_thread(_enforce_policy, force_abstained=True)
                else:
                    fallback_tool_name, default_res = fallback
                    executed_tools_data.append(default_res)
                    tools_called_names.append(fallback_tool_name)
                    evidence_pack = build_evidence_pack_from_tool_data(fallback_tool_name, default_res, scope=principal.role)

        # Auto-synthesize verified claims from evidence pack if model did not return claims and not abstained
        if not ver_result.claims and not ver_result.abstained and evidence_pack and evidence_pack.items:
            auto_claims = []
            for it in evidence_pack.items[:8]:
                if it.metric and it.value is not None:
                    if it.source_table == "diffusion_forecasts" and it.metric in ("diffusion_risk_index", "spread_velocity"):
                        labels = forecast_labels(lang)
                        value = labels.get(str(it.value), it.value)
                        c_text = f"{labels['title']} ({it.source_id}) {labels[it.metric]}: {value} [{it.id}]"
                    else:
                        c_text = f"{it.entity} {it.metric.replace('_', ' ').title()}: {it.value} [{it.id}]"
                    numbers = []
                    try:
                        numbers.append({"value": float(it.value), "evidence": it.id})
                    except (ValueError, TypeError):
                        pass
                    auto_claims.append(
                        VerifiedClaim(
                            text=c_text,
                            evidence=[it.id],
                            numbers=numbers,
                            status="verified",
                        )
                    )
            if auto_claims:
                ver_result.claims = auto_claims
                ver_result.confidence = "High"
                if fast_path_used and "[E1]" not in final_markup and not policy_res.abstained:
                    summary_facts = " | ".join(c.text for c in auto_claims[:4])
                    final_markup = f"{final_markup}\n\n<Callout type=\"info\" message={json.dumps(summary_facts.strip(), ensure_ascii=False)} />"
                    await asyncio.to_thread(_enforce_policy)
                    yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'auto_grounding', 'replace': True})}\n\n"

        # 5. Build Fallback ViewSpec if needed
        if plan_meta.get("mode") not in ("analytical_fast_path", "intent_gate", "clarify"):
            primary_tool = tools_called_names[0] if tools_called_names else "league_table"
            primary_data = executed_tools_data[0] if executed_tools_data else {}
            try:
                if ver_result.abstained:
                    if not final_view_spec:
                        final_view_spec = ViewSpec(
                            title="Notice: Insufficient Evidence",
                            as_of=primary_data.get("as_of", datetime.now(timezone.utc).isoformat()) if isinstance(primary_data, dict) else datetime.now(timezone.utc).isoformat(),
                            source_status=primary_data.get("source_status", "live") if isinstance(primary_data, dict) else "live",
                            fallback=True,
                            components=[
                                CalloutSpec(type="warning", message=ver_result.what_is_missing[0] if ver_result.what_is_missing else "Governed data not available."),
                                TextSpec(content=final_markup),
                            ],
                        )
                else:
                    chart_pref = detect_chart_view(user_query)
                    view_data = dict(primary_data) if isinstance(primary_data, dict) else primary_data
                    if isinstance(view_data, dict) and not view_data.get("view") and chart_pref != "auto":
                        view_data["view"] = chart_pref
                    final_view_spec = ViewSpecBuilder.build_from_tool_result(
                        primary_tool, view_data, fallback=fallback_used, language=lang
                    )
                    if not fast_path_used:
                        final_markup = f"{final_markup}\n\n{final_view_spec.to_openui_lang()}"
                if ver_result and not ver_result.abstained and final_view_spec and getattr(final_view_spec, "components", None):
                    has_visual = any(getattr(c, "component", "") in ("BarChart", "LineChart", "PieChart", "GraphView") for c in final_view_spec.components)
                    if has_visual and ver_result.gaps:
                        ver_result.gaps = [
                            g for g in ver_result.gaps
                            if not any(kw in g.lower() for kw in ("could not be constructed", "absent from the evidence", "no chart", "not available in the current verified"))
                        ]
            except Exception as v_err:
                logger.error("ViewSpec build failed: %s. Emitting emergency markup.", v_err)
                final_markup = '<Callout type="warning" message="Service communication interrupted. Displaying unverified offline/demo fallback data." />\n<Card title="Maharashtra State Command Center">\n  <Stat label="Statewide Status" value="Offline/Demo Fallback Active" />\n</Card>'
                final_view_spec = ViewSpecBuilder.build_from_tool_result("league_table", {}, fallback=True)
        else:
            primary_data = executed_tools_data[0] if executed_tools_data else {}

        # 5b. Deterministic Post-Generation Policy & Grounding Guardrail (before final chunks, trajectory, and done)
        t_policy_start = time.time()
        await asyncio.to_thread(_enforce_policy)
        validation_time_ms = round(validation_time_ms + (time.time() - t_policy_start) * 1000, 2)

        # 6. Stream OpenUI Lang Chunk by Chunk
        try:
            if fast_path_used and policy_res.modified:
                yield f"event: chunk\ndata: {json.dumps({'text': final_markup, 'provenance': 'policy_guardrail', 'replace': True})}\n\n"
            chunk_size = 65536
            for i in range(0, len(final_markup), chunk_size):
                chunk = final_markup[i:i+chunk_size]
                if not fast_path_used and not handled_by_intent_gate:
                    yield f"event: chunk\ndata: {json.dumps({'text': chunk, 'replace': i == 0})}\n\n"
                pass
        except Exception as chunk_err:
            logger.error("Error streaming chunk: %s", chunk_err)

        # 7. Complete and Record Audit (Fail-open)
        last_byte_ms = round((time.time() - start_time) * 1000, 2)
        total_latency = int(last_byte_ms)
        stage_timings = {
            "auth_ms": round(auth_time_ms, 2),
            "memory_ms": round(memory_time_ms, 2),
            "intent_routing_ms": round(intent_routing_time_ms, 2),
            "model_calls_ms": round(model_calls_ms, 2),
            "tool_calls_ms": round(tool_calls_ms, 2),
            "validation_ms": round(validation_time_ms, 2),
            "c1_ms": round(c1_time_ms, 2),
            "first_byte_ms": round(first_byte_ms or 0.1, 2),
            "last_byte_ms": round(last_byte_ms, 2),
            "total_latency_ms": round(last_byte_ms, 2),
        }
        server_timing_str = (
            f"auth;dur={stage_timings['auth_ms']}, "
            f"memory;dur={stage_timings['memory_ms']}, "
            f"intent;dur={stage_timings['intent_routing_ms']}, "
            f"model;dur={stage_timings['model_calls_ms']}, "
            f"tools;dur={stage_timings['tool_calls_ms']}, "
            f"val;dur={stage_timings['validation_ms']}, "
            f"c1;dur={stage_timings['c1_ms']}, "
            f"first_byte;dur={stage_timings['first_byte_ms']}, "
            f"total;dur={stage_timings['total_latency_ms']}"
        )

        run_id = uuid.uuid4()
        try:
            recorded_run_id = await asyncio.wait_for(
                record_agent_run(
                    principal_id=principal.username,
                    principal_role=principal.role,
                    model_id=settings.COPILOT_MODEL,
                    prompt_version_hash=prompt_hash,
                    user_query=asked,
                    language=lang,
                    tools_called=executed_tool_calls_audit,
                    validation_result=validation_result,
                    fallback_used=fallback_used,
                    latency_ms=total_latency,
                    tool_executions=executed_tool_calls_audit,
                    stage_timings=stage_timings,
                ),
                timeout=1.0,
            )
            if recorded_run_id:
                run_id = recorded_run_id
        except Exception as audit_err:
            logger.warning("Audit record failed (continuing fail-open): %s", audit_err)

        # 8. Asynchronously Learn User Preference (Fail-open background task)
        try:
            await mem_mgr.add_preference_async(
                principal.username,
                principal.role,
                lang,
                asked,
                division=principal.division,
                district_code=principal.district_code,
            )
        except Exception as mem_err:
            logger.debug("Memory learning skipped: %s", mem_err)

        # 8b. Opt-in PII-Scrubbed RSI Trajectory Logging (Exception-safe)
        hybrid_citations = [
            {
                "evidence_id": it.id,
                "entity": it.entity,
                "source_table": it.source_table,
                "source_id": it.source_id,
                "url": it.source_url,
            }
            for it in (evidence_pack.items if evidence_pack else [])
        ]
        log_trajectory(
            query=asked,
            role=principal.role,
            scope=principal.district_code or principal.division or "Statewide",
            plan=plan_meta,
            tools_called=tools_called_names,
            hybrid_citations=hybrid_citations,
            response=final_markup,
            latency_ms=last_byte_ms,
            validation_status=validation_result,
            policy_version=policy_res.policy_version,
            policy_checks_passed=policy_res.policy_checks_passed,
            guardrail_interventions=policy_res.guardrail_interventions,
            reranker_used=reranker_used,
            reranker_model=reranker_model,
        )

        # 9. Yield Final Done Event (Guaranteed)
        try:
            effective_model_id = (
                settings.C1_MODEL_ID
                if (settings.COPILOT_UI_ENGINE == "c1" and not fallback_used)
                else (settings.COPILOT_LOCAL_LLM_MODEL if local_llm_used else settings.COPILOT_MODEL)
            )
            done_payload = {
                "run_id": str(run_id),
                "validation_status": validation_result,
                "fallback": fallback_used,
                "as_of": primary_data.get("as_of", datetime.now(timezone.utc).isoformat()) if isinstance(primary_data, dict) else datetime.now(timezone.utc).isoformat(),
                "engine": "c1" if (settings.COPILOT_UI_ENGINE == "c1" and not fallback_used) else ("deterministic" if fallback_used else "markup"),
                "model_id": effective_model_id,
                "model_used": local_llm_used or remote_llm_used or (settings.COPILOT_UI_ENGINE == "c1" and not fallback_used),
                "machine_generated": True,
                "understood_as": user_query if reading.changed and not reading.choices and not auth_err else None,
                "source_status": primary_data.get("source_status", "live") if isinstance(primary_data, dict) else "live",
                "intent_type": nirdeshak_intent.intent_type,
                "latency_ms": total_latency,
                "view_spec": final_view_spec.model_dump() if (hasattr(final_view_spec, "model_dump") and not (settings.COPILOT_UI_ENGINE == "c1" and not fallback_used)) else None,
                "timings": stage_timings,
                "server_timing": server_timing_str,
                "confidence": (
                    "Low"
                    if not ver_result or any(item.source_status == "demo" for item in evidence_pack.items)
                    else ver_result.confidence
                ),
                "abstained": ver_result.abstained if ver_result else False,
                "claims": [c.to_dict() for c in ver_result.claims] if (ver_result and hasattr(ver_result, "claims")) else [],
                "gaps": ver_result.gaps if ver_result else [],
                "follow_ups": ver_result.follow_ups if ver_result else [],
                "evidence_pack": evidence_pack.to_dict() if (evidence_pack and hasattr(evidence_pack, "to_dict")) else {"items": []},
                "what_was_found": ver_result.what_was_found if ver_result else [],
                "what_is_missing": ver_result.what_is_missing if ver_result else [],
                "suggested_questions": ver_result.suggested_questions if ver_result else [],
                "tools_called": tools_called_names,
                "policy_version": policy_res.policy_version,
                "policy_checks_passed": policy_res.policy_checks_passed,
                "guardrail_interventions": policy_res.guardrail_interventions,
                "reranker_used": reranker_used,
                "reranker_model": reranker_model,
            }
            yield f"event: done\ndata: {json.dumps(done_payload, default=str)}\n\n"
        except Exception as done_err:
            logger.error("Error emitting done event: %s", done_err)
            yield f"event: done\ndata: {json.dumps({'run_id': str(run_id), 'fallback': True, 'timings': stage_timings, 'server_timing': server_timing_str, 'abstained': ver_result.abstained if ver_result else False, 'claims': [], 'evidence_pack': {'items': []}, 'policy_version': policy_res.policy_version, 'policy_checks_passed': policy_res.policy_checks_passed, 'guardrail_interventions': policy_res.guardrail_interventions, 'reranker_used': reranker_used, 'reranker_model': reranker_model})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/feedback", summary="Record Officer Thumbs Feedback")
async def copilot_feedback(
    payload: CopilotFeedbackRequest,
    current_user: TokenData = Depends(get_current_user),
):
    """Store thumbs up / thumbs down and optional feedback text."""
    feedback_id = await record_copilot_feedback(
        principal_id=current_user.username,
        rating=payload.rating,
        run_id=payload.run_id,
        reason=payload.reason,
    )
    return {
        "status": "success",
        "feedback_id": str(feedback_id),
        "message": "Feedback recorded successfully.",
    }


@router.get("/memory", summary="Get Officer's Stored Preferences")
async def get_my_memories(
    current_user: TokenData = Depends(get_current_user),
):
    """Retrieve all presentation formatting preferences remembered for the authenticated officer."""
    mem_mgr = get_memory_manager()
    role_val = current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role)
    memories = await mem_mgr.get_all_user_memories(
        current_user.username,
        role=role_val,
        division=getattr(current_user, "division", None),
        district_code=current_user.district_code,
    )
    return {
        "officer": current_user.username,
        "total_preferences": len(memories),
        "preferences": memories,
    }


@router.delete("/memory/{memory_id}", summary="Delete Specific Memory")
async def delete_my_memory(
    memory_id: str,
    current_user: TokenData = Depends(get_current_user),
):
    """Delete a single stored preference."""
    mem_mgr = get_memory_manager()
    role_val = current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role)
    success = await mem_mgr.delete_user_memory(
        current_user.username,
        memory_id,
        role=role_val,
        division=getattr(current_user, "division", None),
        district_code=current_user.district_code,
    )
    return {"status": "success" if success else "failed", "memory_id": memory_id}


@router.delete("/memory", summary="Purge All Memories (Forget Me)")
async def purge_all_my_memories(
    current_user: TokenData = Depends(get_current_user),
):
    """'Forget Me' action: Purge all presentation memories stored for this officer."""
    mem_mgr = get_memory_manager()
    role_val = current_user.role.value if hasattr(current_user.role, "value") else str(current_user.role)
    success = await mem_mgr.delete_all_user_memories(
        current_user.username,
        role=role_val,
        division=getattr(current_user, "division", None),
        district_code=current_user.district_code,
    )
    if not success:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Stored preferences could not be deleted. Please try again.",
        )
    return {"status": "success", "message": "All officer preferences purged."}
