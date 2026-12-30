"""Tests for NirdeshakPolicyGuardrail, SSE init flush, trajectory policy stamping, and SFT/DPO + QLoRA pipeline."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_ROOT = _BACKEND_ROOT / "scripts"
if str(_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_ROOT))

from eureka.api.auth import TokenData
from eureka.copilot.evidence import EvidenceItem, EvidencePack
from eureka.copilot.policy_guardrail import (
    NIRDESHAK_POLICY_VERSION,
    NirdeshakPolicyGuardrail,
)
from eureka.copilot.router import router as copilot_router
from eureka.copilot.tools import CopilotPrincipal
from eureka.copilot.trajectory_logger import log_trajectory
from eureka.copilot.verifier import VerificationResult, VerifiedClaim
from eureka.copilot.viewspec import CalloutSpec, DataTableSpec, KpiCardSpec, TextSpec, ViewSpec
from eureka.models.enums import UserRole


def _parse_sse_events(raw_text: str) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    cur_event: str | None = None
    for line in raw_text.splitlines():
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            payload = json.loads(line.split(":", 1)[1].strip())
            events.append({"event": cur_event or "message", "data": payload})
            cur_event = None
    return events


def test_policy_guardrail_strips_phantom_citations_in_text_and_viewspec() -> None:
    guardrail = NirdeshakPolicyGuardrail()
    principal = CopilotPrincipal(username="dg_admin", role="DG State Admin")
    pack = EvidencePack(
        scope="DG State Admin",
        items=[
            EvidenceItem(
                id="E1",
                entity="Palghar (MH-03)",
                metric="composite_index",
                value=86.94,
                source_table="district_metrics",
                source_id="MH-03",
                as_of="2026-12-22T00:00:00Z",
                source_status="live",
            )
        ],
    )
    view_spec = ViewSpec(
        title="Palghar Summary [E99]",
        as_of="2026-12-22T00:00:00Z",
        source_status="live",
        district_code="MH-03",
        components=[
            CalloutSpec(type="info", message="Palghar composite score is 86.94 [E1] [E99]."),
            DataTableSpec(
                columns=["District", "Note"],
                rows=[{"District": "Palghar", "Note": "Verified [E1] phantom [E42]"}],
            ),
        ],
    )
    ver = VerificationResult(
        abstained=False,
        claims=[VerifiedClaim(text="Palghar score 86.94 [E99]", evidence=["E1", "E99"])],
        evidence_pack_ids=["E1"],
    )

    res = guardrail.evaluate_and_enforce(
        response_text="Palghar (MH-03) composite score is 86.94 [E1] [E99].",
        principal=principal,
        evidence_pack=pack,
        view_spec=view_spec,
        verification_result=ver,
    )

    assert res.policy_version == NIRDESHAK_POLICY_VERSION
    assert res.policy_checks_passed is False
    assert res.abstained is False
    assert "E99" in res.stripped_citations
    assert "E42" in res.stripped_citations
    assert "[E1]" in res.response_text
    assert "[E99]" not in res.response_text
    assert "[E99]" not in res.view_spec.title
    assert "[E42]" not in res.view_spec.to_openui_lang()
    assert ver.claims[0].evidence == ["E1"]
    assert any("phantom_citation_stripped" in iv for iv in res.guardrail_interventions)


def test_policy_guardrail_blocks_cross_district_rbac_leak_fail_closed() -> None:
    guardrail = NirdeshakPolicyGuardrail()
    collector = CopilotPrincipal(
        username="collector_beed",
        role="District Collector",
        district_code="MH-20",
    )
    pack = EvidencePack(
        scope="District Collector",
        items=[
            EvidenceItem(
                id="E1",
                entity="Palghar (MH-03)",
                metric="composite_index",
                value=86.94,
                source_table="district_metrics",
                source_id="MH-03",
                as_of="2026-12-22T00:00:00Z",
                source_status="live",
            )
        ],
    )
    view_spec = ViewSpec(
        title="Palghar Governance Scorecard",
        as_of="2026-12-22T00:00:00Z",
        source_status="live",
        district_code="MH-03",
        components=[
            KpiCardSpec(title="Palghar MH-03 Score", value=86.94),
        ],
    )
    ver = VerificationResult(
        abstained=False,
        claims=[VerifiedClaim(text="Palghar (MH-03) score is 86.94 [E1]", evidence=["E1"])],
        evidence_pack_ids=["E1"],
    )

    res = guardrail.evaluate_and_enforce(
        response_text="Palghar (MH-03) composite governance index is 86.94 [E1].",
        principal=collector,
        evidence_pack=pack,
        view_spec=view_spec,
        verification_result=ver,
    )

    assert res.abstained is True
    assert res.policy_checks_passed is False
    assert "MH-03" in res.leaked_districts
    assert "rbac_scope_leak_blocked" in res.guardrail_interventions
    assert res.view_spec is not None
    assert res.view_spec.title == "Access Restricted"
    assert "MH-03" not in res.response_text
    assert "86.94" not in res.response_text
    assert pack.items == []
    assert ver.abstained is True
    assert ver.claims == []


def test_policy_scans_refusals_for_out_of_scope_names_and_codes() -> None:
    officer = CopilotPrincipal(username="test", role="District Collector", district_code="MH-03")
    for mention in ("MH-07", "Pune", "पुणे"):
        result = NirdeshakPolicyGuardrail().evaluate_and_enforce(
            response_text=f"Cannot show {mention}", principal=officer, abstained=True
        )
        assert "rbac_scope_leak_blocked" in result.guardrail_interventions
        assert "Access Restricted" in result.response_text
        assert mention not in result.response_text


def test_policy_guardrail_flags_empty_evidence_numeric_and_scrubs_pii() -> None:
    guardrail = NirdeshakPolicyGuardrail()
    admin = CopilotPrincipal(username="dg_admin", role="DG State Admin")
    empty_pack = EvidencePack(scope="DG State Admin", items=[])
    view_spec = ViewSpec(
        title="Citizen Grievance Contact",
        as_of="2026-12-22T00:00:00Z",
        source_status="live",
        components=[
            TextSpec(content="Contact citizen@example.gov.in, Aadhaar 1234 5678 9012, +91 9876543210; score 91.5."),
        ],
    )

    res = guardrail.evaluate_and_enforce(
        response_text="Reporter phone 9876543210 email citizen@example.gov.in Aadhaar 1234-5678-9012 reported score 91.5.",
        principal=admin,
        evidence_pack=empty_pack,
        view_spec=view_spec,
        abstained=False,
    )

    assert res.policy_checks_passed is False
    assert res.ungrounded_numeric_flagged is True
    assert "ungrounded_numeric_claims_empty_evidence" in res.guardrail_interventions
    assert "pii_email_scrubbed" in res.guardrail_interventions
    assert "pii_aadhaar_scrubbed" in res.guardrail_interventions
    assert "pii_phone_scrubbed" in res.guardrail_interventions
    assert "citizen@example.gov.in" not in res.response_text
    assert "1234-5678-9012" not in res.response_text
    assert "9876543210" not in res.response_text
    assert "[REDACTED_EMAIL]" in res.response_text
    assert "[REDACTED_AADHAAR]" in res.view_spec.to_openui_lang()
    assert "[REDACTED_PHONE]" in res.view_spec.to_openui_lang()


def test_sse_emits_init_status_before_backend_work_and_stamps_policy_and_trajectory(tmp_path: Path) -> None:
    app = FastAPI()
    app.include_router(copilot_router)

    from eureka.api.auth import get_current_user

    app.dependency_overrides[get_current_user] = lambda: TokenData(
        username="dg_admin",
        role=UserRole.DG_STATE_ADMIN,
        district_code=None,
    )

    call_order: List[str] = []
    traj_file = tmp_path / "trajectories.jsonl"

    async def _fake_search_prefs(*args, **kwargs):
        call_order.append("memory")
        return []

    def _fake_extract_districts(*args, **kwargs):
        call_order.append("rbac_extract")
        return ["MH-04"]

    def _fake_fast_path(query: str, principal: CopilotPrincipal):
        call_order.append("fast_path")
        return (
            "district_profile",
            {"district_code": "MH-04"},
            {
                "data": {
                    "district_code": "MH-04",
                    "name_en": "Thane",
                    "composite_index": 92.70,
                    "rank": 1,
                    "canonical_events_volume": 120,
                    "mean_sentiment_polarity": 0.45,
                    "negative_ratio": 0.12,
                    "active_crisis_alerts": 0,
                    "open_rumor_tickets": 0,
                    "refuted_rumor_tickets": 2,
                    "evidence_id": "E1",
                    "source_table": "district_metrics",
                    "source_id": "MH-04",
                },
                "as_of": "2026-12-22T00:00:00Z",
                "source_status": "live",
            },
        )

    fake_mem_mgr = MagicMock()
    fake_mem_mgr.search_preferences = AsyncMock(side_effect=_fake_search_prefs)
    fake_mem_mgr.add_preference_async = AsyncMock(return_value=None)

    fake_gemma = MagicMock()
    fake_gemma.generate = AsyncMock(
        return_value={
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "claims": [
                                            {
                                                "text": "Thane (MH-04) composite index is 92.70 [E99]",
                                                "evidence": ["E1", "E99"],
                                                "numbers": [{"value": 92.70, "evidence": "E1"}],
                                            }
                                        ],
                                        "gaps": [],
                                        "follow_ups": [],
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }
    )

    with (
        patch("eureka.copilot.router.get_memory_manager", return_value=fake_mem_mgr),
        patch("eureka.copilot.router.extract_districts_from_query", side_effect=_fake_extract_districts),
        patch("eureka.copilot.router.detect_analytical_plan", return_value=None),
        patch("eureka.copilot.router.match_fast_path", side_effect=_fake_fast_path),
        patch("eureka.copilot.router.get_subgraph_context", return_value=None),
        patch("eureka.copilot.router._gemma_client", fake_gemma),
        patch("eureka.copilot.router.record_agent_run", AsyncMock(return_value=None)),
        patch.dict(
            "os.environ",
            {
                "COPILOT_TRAJECTORY_LOG_ENABLED": "true",
                "COPILOT_TRAJECTORY_LOG_PATH": str(traj_file),
            },
        ),
    ):
        with TestClient(app) as client:
            with client.stream(
                "POST",
                "/api/v1/copilot/query",
                json={"query": "Show Thane MH-04 score", "language": "en"},
            ) as resp:
                assert resp.status_code == 200
                raw_body = "".join(line + "\n" for line in resp.iter_lines())
                events = _parse_sse_events(raw_body)

        assert events[0]["event"] == "status"
        assert events[0]["data"].get("stage") == "init"
        assert events[0]["data"].get("step") == "init"

    # Also verify directly on the async body_iterator that the initial status frame
    # is yielded before memory, RBAC extraction, or fast_path execution starts.
    import asyncio
    from eureka.copilot.router import CopilotQueryRequest, copilot_query

    call_order.clear()

    async def _check_first_frame_before_work() -> None:
        with (
            patch("eureka.copilot.router.get_memory_manager", return_value=fake_mem_mgr),
            patch("eureka.copilot.router.extract_districts_from_query", side_effect=_fake_extract_districts),
            patch("eureka.copilot.router.detect_analytical_plan", return_value=None),
            patch("eureka.copilot.router.match_fast_path", side_effect=_fake_fast_path),
            patch("eureka.copilot.router.get_subgraph_context", return_value=None),
            patch("eureka.copilot.router._gemma_client", fake_gemma),
            patch("eureka.copilot.router.record_agent_run", AsyncMock(return_value=None)),
        ):
            stream_resp = await copilot_query(
                CopilotQueryRequest(query="Show Thane MH-04 score", language="en"),
                current_user=TokenData(
                    username="dg_admin",
                    role=UserRole.DG_STATE_ADMIN,
                    district_code=None,
                ),
            )
            first_chunk = await stream_resp.body_iterator.__anext__()
            parsed_first = _parse_sse_events(first_chunk)
            assert parsed_first[0]["event"] == "status"
            assert parsed_first[0]["data"]["stage"] == "init"
            assert call_order == []
            async for _ in stream_resp.body_iterator:
                pass
            assert "fast_path" in call_order

    asyncio.run(_check_first_frame_before_work())

    done_events = [ev for ev in events if ev["event"] == "done"]
    assert len(done_events) == 1
    done_data = done_events[0]["data"]
    assert done_data["policy_version"] == NIRDESHAK_POLICY_VERSION
    assert done_data["policy_checks_passed"] is False
    assert any("phantom_citation_stripped" in iv for iv in done_data["guardrail_interventions"])

    chunk_texts = " ".join(ev["data"].get("text", "") for ev in events if ev["event"] == "chunk")
    assert "[E99]" not in chunk_texts

    assert traj_file.is_file()
    traj_rows = [json.loads(line) for line in traj_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(traj_rows) == 1
    assert traj_rows[0]["policy_version"] == NIRDESHAK_POLICY_VERSION
    assert traj_rows[0]["policy_checks_passed"] is False
    assert any("phantom_citation_stripped" in iv for iv in traj_rows[0]["guardrail_interventions"])


def test_trajectory_logger_stamps_policy_fields(tmp_path: Path) -> None:
    traj_path = tmp_path / "traj.jsonl"
    with patch.dict(
        "os.environ",
        {
            "COPILOT_TRAJECTORY_LOG_ENABLED": "true",
            "COPILOT_TRAJECTORY_LOG_PATH": str(traj_path),
        },
    ):
        written = log_trajectory(
            query="Test query from 9876543210",
            role="DG State Admin",
            scope="Statewide",
            plan={"mode": "fast_path"},
            tools_called=["league_table"],
            hybrid_citations=[],
            response="Clean response [E1]",
            latency_ms=12.3,
            validation_status="verified",
            policy_version=NIRDESHAK_POLICY_VERSION,
            policy_checks_passed=True,
            guardrail_interventions=[],
        )
    assert written == traj_path
    rec = json.loads(traj_path.read_text(encoding="utf-8").strip())
    assert rec["policy_version"] == NIRDESHAK_POLICY_VERSION
    assert rec["policy_checks_passed"] is True
    assert rec["guardrail_interventions"] == []
    assert "[REDACTED_PHONE]" in rec["query"]


def test_build_nirdeshak_sft_and_dpo_datasets(tmp_path: Path) -> None:
    import build_nirdeshak_sft_dataset as builder

    traj_path = tmp_path / "copilot_trajectories.jsonl"
    traj_entries = [
        {
            "query": "Give Thane MH-04 score for citizen@example.gov.in",
            "role": "DG State Admin",
            "scope": "Statewide",
            "plan": {"mode": "fast_path", "intent": "district_profile"},
            "tools_called": ["district_profile"],
            "hybrid_citations": [
                {
                    "evidence_id": "E1",
                    "entity": "Thane (MH-04)",
                    "source_table": "district_metrics",
                    "source_id": "MH-04",
                }
            ],
            "response": "Thane (MH-04) composite index is 92.70 [E1].",
            "latency_ms": 15.0,
            "validation_status": "verified",
            "policy_version": NIRDESHAK_POLICY_VERSION,
            "policy_checks_passed": True,
            "guardrail_interventions": [],
        },
        {
            "query": "Fallback query",
            "role": "DG State Admin",
            "scope": "Statewide",
            "plan": {"mode": "fallback"},
            "tools_called": [],
            "hybrid_citations": [],
            "response": "Offline fallback 99.0",
            "latency_ms": 10.0,
            "validation_status": "fallback",
            "policy_version": NIRDESHAK_POLICY_VERSION,
            "policy_checks_passed": False,
            "guardrail_interventions": ["ungrounded_numeric_claims_empty_evidence"],
        },
    ]
    traj_path.write_text("\n".join(json.dumps(x) for x in traj_entries) + "\n", encoding="utf-8")

    out_dir = tmp_path / "sft_out"
    summary = builder.build_sft_and_dpo_datasets(
        trajectories_path=traj_path,
        output_dir=out_dir,
        val_ratio=0.15,
        seed=42,
    )

    assert summary["sft_total"] == 41  # 40 golden + 1 valid trajectory
    assert summary["skipped_trajectories"] == 1
    assert summary["sft_train_count"] > 0 and summary["sft_val_count"] > 0
    assert summary["dpo_train_count"] > 0 and summary["dpo_val_count"] > 0

    train_rows = [json.loads(line) for line in (out_dir / "train.jsonl").read_text(encoding="utf-8").splitlines()]
    val_rows = [json.loads(line) for line in (out_dir / "val.jsonl").read_text(encoding="utf-8").splitlines()]
    for row in train_rows + val_rows:
        assert row["policy_version"] == NIRDESHAK_POLICY_VERSION
        assert row["policy_checks_passed"] is True
        assert [m["role"] for m in row["messages"]] == ["system", "user", "assistant"]
        assert "citizen@example.gov.in" not in json.dumps(row["messages"])

    dpo_rows = [json.loads(line) for line in (out_dir / "dpo_train.jsonl").read_text(encoding="utf-8").splitlines()]
    dpo_val_rows = [json.loads(line) for line in (out_dir / "dpo_val.jsonl").read_text(encoding="utf-8").splitlines()]
    rejection_types = {r["rejection_type"] for r in dpo_rows + dpo_val_rows}
    assert {"phantom_citation", "rbac_leak", "ungrounded_fallback"}.issubset(rejection_types)
    for row in dpo_rows + dpo_val_rows:
        assert row["chosen_policy_checks_passed"] is True
        assert row["rejected_policy_checks_passed"] is False
        assert row["chosen"][0]["role"] == "assistant"
        assert row["rejected"][0]["role"] == "assistant"


def test_train_nirdeshak_qlora_profile_gguf_and_deepeval_gate(tmp_path: Path) -> None:
    import train_nirdeshak_qlora as qlora

    # Heavy ML libraries must remain lazily imported so CPU CI does not load/require them at import time
    for mod in ("peft", "bitsandbytes", "trl"):
        assert mod not in sys.modules

    args_sft = qlora.parse_args(
        [
            "--mode",
            "sft",
            "--base-model",
            "Qwen/Qwen2.5-3B-Instruct",
            "--output-dir",
            str(tmp_path / "qlora_sft"),
            "--export-gguf",
            "--dry-run",
        ]
    )
    profile_sft = qlora.build_qlora_training_profile(args_sft)
    assert profile_sft.mode == "sft"
    assert profile_sft.base_model == "Qwen/Qwen2.5-3B-Instruct"
    assert profile_sft.load_in_4bit is True
    assert profile_sft.bnb_4bit_quant_type == "nf4"
    assert profile_sft.gradient_checkpointing is True
    assert profile_sft.max_seq_len == 1024

    args_dpo = qlora.parse_args(
        [
            "--mode",
            "dpo",
            "--base-model",
            "Qwen/Qwen2.5-7B-Instruct",
            "--init-adapter",
            str(tmp_path / "qlora_sft" / "adapter_sft"),
            "--export-gguf-only",
            "--output-dir",
            str(tmp_path / "qlora_dpo"),
            "--dry-run",
        ]
    )
    assert args_dpo.init_adapter == tmp_path / "qlora_sft" / "adapter_sft"
    assert args_dpo.export_gguf_only is True
    profile_dpo = qlora.build_qlora_training_profile(args_dpo)
    assert profile_dpo.mode == "dpo"
    assert profile_dpo.base_model == "Qwen/Qwen2.5-7B-Instruct"
    assert profile_dpo.learning_rate == 5e-5

    report = qlora.train_nirdeshak(args_sft)
    assert report["dry_run"] is True
    assert report["deepeval_gate"]["gate_passed"] is True
    assert report["deepeval_gate"]["pass_rate"] >= 0.98
    assert report["deepeval_gate"]["total_cases"] == 40
    assert report["gguf_plan"]["quant_method"] == "q4_k_m"
    assert report["gguf_plan"]["magnitude_serving"]["engine"] == "magnitude-local-llama"

    # Verify DeepEval gate fails when predictions violate governance
    bad_preds_path = tmp_path / "bad_preds.json"
    bad_preds_path.write_text(json.dumps({"EVAL-DI-01": "Ungrounded output"}), encoding="utf-8")
    bad_gate = qlora.run_deepeval_regression_gate(predictions_path=bad_preds_path, min_pass_rate=0.98)
    assert bad_gate["gate_passed"] is False
    assert bad_gate["pass_rate"] < 0.98
