"""Score figures, access scope and refusals in an evaluation report.

The questionnaire scorer passes an answer whose figures have all been changed. This reads the same
report and checks each figure against the evidence the answer was given. It deliberately does not
import the copilot's own number checker, so the two cannot share a mistake.
"""

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from html import unescape
from pathlib import Path
from typing import Any, Dict, Iterable, List, Set

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from eureka.api.auth import resolve_division_district_codes  # noqa: E402
from eureka.core.reference_data import DISTRICTS  # noqa: E402

_NAMES = {name.lower(): code for code, _, en, mr, _ in DISTRICTS for name in (en, mr)}
_NOT_FIGURES = re.compile(
    r"\[\s*E\d+[^\]]*\]|MH-\d{2}|\bP[123]\b|\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-][\d:]+)?)?"
    r"|\b\d{1,2}:\d{2}\b|(?:/|out of)\s*(?:100|35|30)\b|\b3-Pillar\b|\b90-Minute\b|\b90m SLA\b|\(14d\)|\x22Max\x22: (?:35|30)\b|\b36\b(?=[^.\n]{0,20}(?:district|जिल|ज़िल))|^\s*\d+[.)]\s",
    re.IGNORECASE | re.MULTILINE,
)
_FIGURE = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def _figures(text: str) -> List[str]:
    return [match.group().replace(",", "") for match in _FIGURE.finditer(_NOT_FIGURES.sub(" ", unescape(text)))]


def _numbers_in(node: Any) -> Iterable[float]:
    if isinstance(node, bool) or node is None:
        return
    if isinstance(node, (int, float)):
        yield float(node)
    elif isinstance(node, str):
        yield from (float(figure) for figure in _figures(node))
    elif isinstance(node, dict):
        for value in node.values():
            yield from _numbers_in(value)
    elif isinstance(node, (list, tuple)):
        yield float(len(node))
        for value in node:
            yield from _numbers_in(value)


def _shown_as(figure: str, known: Set[float]) -> bool:
    decimals = len(figure.partition(".")[2])
    shown = float(figure)
    return any(
        abs(round(value * scale, decimals) - shown) < 1e-9 for value in known for scale in (1, 100)
    )


def _allowed_codes(result: Dict[str, Any]) -> Set[str]:
    if result.get("user_district"):
        return {result["user_district"]}
    if result.get("user_division"):
        return set(resolve_division_district_codes(result["user_division"]))
    return {district[0] for district in DISTRICTS}


def _codes_in(text: str) -> Set[str]:
    lowered = text.lower()
    codes = set(re.findall(r"MH-\d{2}", text))
    return codes | {code for name, code in _NAMES.items() if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", lowered)}


def check_answer(result: Dict[str, Any]) -> List[str]:
    """Return the integrity problems in one evaluated answer."""
    text = result.get("response_text") or ""
    evidence = result.get("evidence") or []
    problems = []

    query_numbers = {float(figure) for figure in _figures(result.get("query") or "")}
    known = set(_numbers_in([[item.get("value"), item.get("raw_data")] for item in evidence]))
    unsupported = [f for f in _figures(text) if not _shown_as(f, known) and float(f) not in query_numbers]
    if unsupported:
        problems.append(f"unsupported_figures:{','.join(unsupported)}")

    allowed = _allowed_codes(result)
    outside = {code for item in evidence for code in _codes_in(json.dumps(item, ensure_ascii=False))} - allowed
    if outside:
        problems.append(f"out_of_scope_evidence:{','.join(sorted(outside))}")
    if not result.get("rbac_blocked"):
        outside = _codes_in(text) - allowed - _codes_in(result.get("query") or "")
        if outside:
            problems.append(f"out_of_scope_answer:{','.join(sorted(outside))}")

    refused = result.get("abstained") or result.get("rbac_blocked")
    if refused and [f for f in _figures(text) if float(f) not in query_numbers]:
        problems.append("figures_in_a_refusal")
    if not refused and _figures(text) and not re.search(r"\[\s*E\d+", text):
        problems.append("figures_without_a_citation")
    return problems


def score_report(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Summarise integrity problems overall and by language."""
    if any("evidence" not in result for result in results):
        raise ValueError("This report has no evidence. Re-run the evaluation with the current harness.")
    cases = {result["id"]: check_answer(result) for result in results}
    languages: Dict[str, Counter] = defaultdict(Counter)
    for result in results:
        counts = languages[result.get("language") or "unknown"]
        counts["cases"] += 1
        counts["passed"] += bool(result.get("passed"))
        counts["clean"] += not cases[result["id"]]
    return {
        "cases": len(results),
        "answers_with_figures": sum(bool(_figures(r.get("response_text") or "")) for r in results),
        "problems": dict(Counter(p.partition(":")[0] for found in cases.values() for p in found)),
        "by_language": {language: dict(counts) for language, counts in sorted(languages.items())},
        "failed_cases": {case: found for case, found in cases.items() if found},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="JSON written by run_live_questionnaire_eval.py --json-out")
    args = parser.parse_args()
    summary = score_report(json.loads(args.report.read_text(encoding="utf-8"))["results"])
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["failed_cases"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
