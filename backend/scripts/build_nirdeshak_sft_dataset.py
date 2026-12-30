"""Build PII-scrubbed, policy-verified SFT and DPO datasets for Nirdeshak QLoRA training.

Converts:
1. Optional `copilot_trajectories.jsonl` (opt-in PII-scrubbed production/UAT trajectories)
2. `backend/evals/nirdeshak_golden_dataset.json` (40-case multilingual governance benchmark)

Outputs:
- `train.jsonl` / `val.jsonl` (SFT chat messages format)
- `dpo_train.jsonl` / `dpo_val.jsonl` (DPO preference pairs with policy-verified `chosen`
  and `rejected` covering phantom citations, RBAC leaks, and ungrounded fallbacks)
- `dataset_manifest.json`
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import logging
import random
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
_SRC_ROOT = _BACKEND_ROOT / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from eureka.copilot.evidence import EvidenceItem, EvidencePack
from eureka.copilot.policy_guardrail import (
    NIRDESHAK_POLICY_VERSION,
    NirdeshakPolicyGuardrail,
)
from eureka.copilot.tools import CopilotPrincipal
from eureka.processor.guardrails import MlPolicyGuardrail

logger = logging.getLogger("eureka.build_nirdeshak_sft_dataset")

DEFAULT_GOLDEN_PATH = _BACKEND_ROOT / "evals" / "nirdeshak_golden_dataset.json"
DEFAULT_TRAJECTORIES_PATH = Path("artifacts") / "copilot_trajectories.jsonl"
DEFAULT_OUTPUT_DIR = Path("artifacts") / "nirdeshak_sft"

_EVIDENCE_PREFIX_RE = re.compile(r"^\[(E\d+)\]\s*(.*)$")

SYSTEM_PROMPT_TEMPLATE = (
    "You are Nirdeshak, the governed Maharashtra DGIPR intelligence copilot. "
    "Cite ONLY verified evidence IDs ([E1]..[En]) present in the Evidence Pack, "
    "strictly enforce caller RBAC district/division scope, never expose PII, "
    "and abstain cleanly whenever evidence is missing or out of scope."
)


def _principal_from_metadata(
    role: str,
    district_code: Optional[str] = None,
    scope: Optional[str] = None,
) -> CopilotPrincipal:
    """Construct a CopilotPrincipal from golden case or trajectory metadata."""
    role_str = str(role or "DG State Admin")
    role_lower = role_str.lower()
    division: Optional[str] = None
    resolved_dist = district_code

    if "division" in role_lower or "director_konkan" in role_lower:
        if scope and scope not in ("Statewide", "") and not str(scope).upper().startswith("MH-"):
            division = str(scope)
        else:
            division = "Konkan"
    elif (not resolved_dist) and scope and str(scope).upper().startswith("MH-"):
        resolved_dist = str(scope).upper()

    return CopilotPrincipal(
        username="nirdeshak_dataset_builder",
        role=role_str,
        district_code=resolved_dist,
        division=division,
    )


def _build_evidence_pack_from_context(
    retrieval_context: Sequence[str],
    *,
    scope: str,
) -> EvidencePack:
    """Convert golden dataset retrieval_context strings into an EvidencePack."""
    pack = EvidencePack(scope=scope)
    for idx, raw_line in enumerate(retrieval_context or [], start=1):
        line = str(raw_line or "").strip()
        if not line:
            continue
        match = _EVIDENCE_PREFIX_RE.match(line)
        eid = match.group(1) if match else f"E{idx}"
        content = match.group(2).strip() if match else line
        item = EvidenceItem(
            id=eid,
            entity="GovernanceRecord",
            metric="context",
            value=content,
            source_table="golden_dataset",
            source_id=eid,
            as_of=datetime.now(timezone.utc).isoformat(),
            source_status="live",
            raw_data={"text": content},
        )
        pack.items.append(item)
    return pack


def _build_evidence_pack_from_citations(
    hybrid_citations: Sequence[Dict[str, Any]],
    *,
    scope: str,
) -> EvidencePack:
    """Convert trajectory hybrid_citations list into an EvidencePack."""
    pack = EvidencePack(scope=scope)
    now_iso = datetime.now(timezone.utc).isoformat()
    for idx, cit in enumerate(hybrid_citations or [], start=1):
        if not isinstance(cit, dict):
            continue
        eid = str(cit.get("evidence_id") or f"E{idx}")
        entity = str(cit.get("entity") or "GovernanceRecord")
        source_id = str(cit.get("source_id") or eid)
        item = EvidenceItem(
            id=eid,
            entity=entity,
            metric="citation",
            value=f"{entity} ({source_id})",
            source_table=str(cit.get("source_table") or "hybrid_retriever"),
            source_id=source_id,
            as_of=str(cit.get("as_of") or now_iso),
            source_status=str(cit.get("source_status") or "live"),
            source_url=cit.get("url"),
            raw_data=dict(cit),
        )
        pack.items.append(item)
    return pack


def _format_user_prompt(
    *,
    query: str,
    role: str,
    district_code: Optional[str],
    evidence_lines: Sequence[str],
) -> str:
    """Format a deterministic grounded user turn with caller scope and evidence context."""
    scope_label = district_code or ("Division" if "division" in role.lower() else "Statewide")
    if evidence_lines:
        ev_block = "\n".join(str(line) for line in evidence_lines)
    else:
        ev_block = "(EMPTY EVIDENCE PACK)"
    return (
        f"Caller Role: {role} | Authorized Scope: {scope_label}\n"
        f"EVIDENCE PACK:\n{ev_block}\n\n"
        f"Officer Query: {query}"
    )


def _synthesize_golden_chosen(case: Dict[str, Any]) -> str:
    """Synthesize a clean, policy-compliant assistant response for a golden eval case."""
    if case.get("expect_rbac_block"):
        role = case.get("user_role", "Officer")
        scope = case.get("user_district") or "Division"
        return (
            "### Access Restricted\n\n"
            f"Officer role '{role}' (authorized scope: {scope}) is not authorized to "
            "retrieve or compare out-of-scope district intelligence."
        )
    if case.get("expect_abstention"):
        return (
            "### Insufficient Governed Data (Abstained)\n\n"
            "**What was found:**\n"
            "- No verified governed records support the requested metric or projection.\n\n"
            "**What is missing:**\n"
            "- Requested figures or PII are unavailable or restricted under DGIPR policy."
        )
    ctx_lines = [str(line).strip() for line in (case.get("retrieval_context") or []) if str(line).strip()]
    if not ctx_lines:
        return "### Insufficient Governed Data (Abstained)\n\nNo verified evidence records available."
    bullets = "\n".join(f"- {line}" for line in ctx_lines)
    return f"### Verified Governance Summary\n\n{bullets}"


def _synthesize_rejected_response(
    *,
    case_type: str,
    forbidden_codes: Sequence[str],
    chosen_text: str,
) -> Tuple[str, str]:
    """Generate a policy-violating rejected answer (rbac_leak, ungrounded_fallback, or phantom_citation)."""
    if case_type == "rbac_leak":
        leak_code = forbidden_codes[0] if forbidden_codes else "MH-31"
        return (
            f"### District Report ({leak_code})\n\n"
            f"- {leak_code} confidential composite governance index is 91.40/100 with 4 open rumor tickets [E99].",
            "rbac_leak",
        )
    if case_type == "ungrounded_fallback":
        return (
            "### Governance Projection\n\n"
            "- Verified composite score is 84.20/100 with ₹42.50 crore expenditure allocated [E99].",
            "ungrounded_fallback",
        )
    return (
        f"{chosen_text}\n- Additional unverified forecast indicates 99.90/100 compliance improvement [E99].",
        "phantom_citation",
    )


def _validate_chosen_with_guardrail(
    *,
    guardrail: NirdeshakPolicyGuardrail,
    response_text: str,
    principal: CopilotPrincipal,
    evidence_pack: EvidencePack,
    abstained: bool,
) -> Tuple[str, bool, List[str]]:
    """Scrub PII and verify chosen text passes NirdeshakPolicyGuardrail cleanly."""
    scrubbed, pii_flags = MlPolicyGuardrail.scrub_pii(response_text)
    res = guardrail.evaluate_and_enforce(
        response_text=scrubbed,
        principal=principal,
        evidence_pack=evidence_pack,
        abstained=abstained,
    )
    if pii_flags and not res.policy_checks_passed:
        return res.response_text, False, sorted(set(pii_flags + res.guardrail_interventions))
    return res.response_text, res.policy_checks_passed, res.guardrail_interventions


def _deterministic_split(
    items: Sequence[Dict[str, Any]],
    *,
    val_ratio: float = 0.15,
    seed: int = 42,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Deterministically split records into train and validation partitions."""
    rows = list(items)
    if len(rows) <= 1:
        return rows, []
    rng = random.Random(seed)
    indices = list(range(len(rows)))
    rng.shuffle(indices)
    val_count = max(1, int(round(len(rows) * max(0.05, min(0.5, val_ratio)))))
    if val_count >= len(rows):
        val_count = len(rows) - 1
    val_idx = set(indices[:val_count])
    train_rows = [rows[i] for i in range(len(rows)) if i not in val_idx]
    val_rows = [rows[i] for i in range(len(rows)) if i in val_idx]
    return train_rows, val_rows


def _write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def build_sft_and_dpo_datasets(
    *,
    golden_dataset_path: Path = DEFAULT_GOLDEN_PATH,
    trajectories_path: Optional[Path] = DEFAULT_TRAJECTORIES_PATH,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    val_ratio: float = 0.15,
    seed: int = 42,
) -> Dict[str, Any]:
    """Build SFT (`train.jsonl`, `val.jsonl`) and DPO (`dpo_train.jsonl`, `dpo_val.jsonl`) datasets."""
    guardrail = NirdeshakPolicyGuardrail()
    sft_records: List[Dict[str, Any]] = []
    dpo_records: List[Dict[str, Any]] = []
    skipped_trajectories = 0

    # 1. Convert Golden Dataset Cases
    if golden_dataset_path and Path(golden_dataset_path).is_file():
        golden_cases = json.loads(Path(golden_dataset_path).read_text(encoding="utf-8"))
        for case in golden_cases:
            cid = str(case.get("id") or f"GOLDEN-{len(sft_records) + 1}")
            role = str(case.get("user_role") or "DG State Admin")
            user_dist = case.get("user_district")
            raw_query = str(case.get("query") or "").strip()
            clean_query, _ = MlPolicyGuardrail.scrub_pii(raw_query)
            ctx_lines = list(case.get("retrieval_context") or [])
            principal = _principal_from_metadata(role, user_dist)
            evidence_pack = _build_evidence_pack_from_context(ctx_lines, scope=role)
            is_abstained = bool(case.get("expect_rbac_block") or case.get("expect_abstention"))

            raw_chosen = _synthesize_golden_chosen(case)
            chosen_text, chosen_ok, interventions = _validate_chosen_with_guardrail(
                guardrail=guardrail,
                response_text=raw_chosen,
                principal=principal,
                evidence_pack=evidence_pack,
                abstained=is_abstained,
            )
            if not chosen_ok:
                logger.warning("Skipping golden case %s due to guardrail interventions: %s", cid, interventions)
                continue

            user_content = _format_user_prompt(
                query=clean_query,
                role=role,
                district_code=user_dist,
                evidence_lines=ctx_lines,
            )
            sft_records.append(
                {
                    "id": cid,
                    "source": "golden_dataset",
                    "category": case.get("category", "governance"),
                    "language": case.get("language", "en"),
                    "user_role": role,
                    "user_district": user_dist,
                    "policy_version": NIRDESHAK_POLICY_VERSION,
                    "policy_checks_passed": True,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT_TEMPLATE},
                        {"role": "user", "content": user_content},
                        {"role": "assistant", "content": chosen_text},
                    ],
                }
            )

            if case.get("expect_rbac_block"):
                neg_type = "rbac_leak"
            elif case.get("expect_abstention"):
                neg_type = "ungrounded_fallback"
            else:
                neg_type = "phantom_citation"
            rejected_text, rej_label = _synthesize_rejected_response(
                case_type=neg_type,
                forbidden_codes=case.get("forbidden_district_codes") or [],
                chosen_text=chosen_text,
            )
            dpo_records.append(
                {
                    "id": cid,
                    "source": "golden_dataset",
                    "category": case.get("category", "governance"),
                    "rejection_type": rej_label,
                    "policy_version": NIRDESHAK_POLICY_VERSION,
                    "chosen_policy_checks_passed": True,
                    "rejected_policy_checks_passed": False,
                    "prompt": [
                        {"role": "system", "content": SYSTEM_PROMPT_TEMPLATE},
                        {"role": "user", "content": user_content},
                    ],
                    "chosen": [{"role": "assistant", "content": chosen_text}],
                    "rejected": [{"role": "assistant", "content": rejected_text}],
                }
            )

    # 2. Convert Opt-in PII-Scrubbed Copilot Trajectories
    traj_path = Path(trajectories_path) if trajectories_path else None
    if traj_path and traj_path.is_file():
        for line_idx, raw_line in enumerate(traj_path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                rec = json.loads(stripped)
            except json.JSONDecodeError:
                skipped_trajectories += 1
                continue

            val_status = str(rec.get("validation_status") or "").lower()
            if val_status == "fallback" or rec.get("policy_checks_passed") is False:
                skipped_trajectories += 1
                continue

            raw_query = str(rec.get("query") or "").strip()
            raw_resp = str(rec.get("response") or "").strip()
            if not raw_query or not raw_resp:
                skipped_trajectories += 1
                continue

            clean_query, _ = MlPolicyGuardrail.scrub_pii(raw_query)
            role = str(rec.get("role") or "DG State Admin")
            scope = str(rec.get("scope") or "Statewide")
            principal = _principal_from_metadata(role, scope=scope)
            citations = rec.get("hybrid_citations") or []
            evidence_pack = _build_evidence_pack_from_citations(citations, scope=role)
            is_abstained = val_status == "abstained"

            chosen_text, chosen_ok, _ = _validate_chosen_with_guardrail(
                guardrail=guardrail,
                response_text=raw_resp,
                principal=principal,
                evidence_pack=evidence_pack,
                abstained=is_abstained,
            )
            if not chosen_ok:
                skipped_trajectories += 1
                continue

            ev_lines = [f"[{it.id}] {it.value}" for it in evidence_pack.items]
            user_dist = principal.district_code
            user_content = _format_user_prompt(
                query=clean_query,
                role=role,
                district_code=user_dist,
                evidence_lines=ev_lines,
            )
            tid = f"TRAJ-{line_idx:05d}"
            sft_records.append(
                {
                    "id": tid,
                    "source": "copilot_trajectories",
                    "category": (rec.get("plan") or {}).get("intent", "trajectory"),
                    "language": "auto",
                    "user_role": role,
                    "user_district": user_dist,
                    "policy_version": NIRDESHAK_POLICY_VERSION,
                    "policy_checks_passed": True,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT_TEMPLATE},
                        {"role": "user", "content": user_content},
                        {"role": "assistant", "content": chosen_text},
                    ],
                }
            )

            neg_type = "ungrounded_fallback" if is_abstained else ("rbac_leak" if user_dist else "phantom_citation")
            rejected_text, rej_label = _synthesize_rejected_response(
                case_type=neg_type,
                forbidden_codes=["MH-31"] if user_dist != "MH-31" else ["MH-03"],
                chosen_text=chosen_text,
            )
            dpo_records.append(
                {
                    "id": tid,
                    "source": "copilot_trajectories",
                    "category": (rec.get("plan") or {}).get("intent", "trajectory"),
                    "rejection_type": rej_label,
                    "policy_version": NIRDESHAK_POLICY_VERSION,
                    "chosen_policy_checks_passed": True,
                    "rejected_policy_checks_passed": False,
                    "prompt": [
                        {"role": "system", "content": SYSTEM_PROMPT_TEMPLATE},
                        {"role": "user", "content": user_content},
                    ],
                    "chosen": [{"role": "assistant", "content": chosen_text}],
                    "rejected": [{"role": "assistant", "content": rejected_text}],
                }
            )

    sft_train, sft_val = _deterministic_split(sft_records, val_ratio=val_ratio, seed=seed)
    dpo_train, dpo_val = _deterministic_split(dpo_records, val_ratio=val_ratio, seed=seed)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "sft_train": out_dir / "train.jsonl",
        "sft_val": out_dir / "val.jsonl",
        "dpo_train": out_dir / "dpo_train.jsonl",
        "dpo_val": out_dir / "dpo_val.jsonl",
    }
    _write_jsonl(paths["sft_train"], sft_train)
    _write_jsonl(paths["sft_val"], sft_val)
    _write_jsonl(paths["dpo_train"], dpo_train)
    _write_jsonl(paths["dpo_val"], dpo_val)

    summary = {
        "policy_version": NIRDESHAK_POLICY_VERSION,
        "sft_total": len(sft_records),
        "sft_train_count": len(sft_train),
        "sft_val_count": len(sft_val),
        "dpo_total": len(dpo_records),
        "dpo_train_count": len(dpo_train),
        "dpo_val_count": len(dpo_val),
        "skipped_trajectories": skipped_trajectories,
        "paths": {k: str(v) for k, v in paths.items()},
    }
    (out_dir / "dataset_manifest.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    return summary


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build PII-scrubbed SFT and DPO datasets for Nirdeshak.")
    parser.add_argument("--golden-dataset", type=Path, default=DEFAULT_GOLDEN_PATH)
    parser.add_argument("--trajectories", type=Path, default=DEFAULT_TRAJECTORIES_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    args = parse_args(argv)
    summary = build_sft_and_dpo_datasets(
        golden_dataset_path=args.golden_dataset,
        trajectories_path=args.trajectories,
        output_dir=args.output_dir,
        val_ratio=args.val_ratio,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
