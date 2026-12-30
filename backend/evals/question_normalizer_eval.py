"""Score which answer type and district Nirdeshak picks for messy questions, with and without the normalizer.

Tools are replaced with stand-ins, so no database is needed and only the routing is measured.

    python evals/question_normalizer_eval.py --half dev|heldout|all [--show]
"""

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

from eureka.copilot import analytical_tools, intent_router, news, public_records, records
from eureka.copilot.intent_gate import classify_nirdeshak_intent
from eureka.copilot.question_normalizer import Reading, normalize_question
from eureka.copilot.tools import CopilotPrincipal, extract_districts_from_query
from eureka.models.enums import UserRole

STATE = CopilotPrincipal(username="eval", role=UserRole.DG_STATE_ADMIN)
CASES = Path(__file__).with_name("question_normalizer_test.json")


class _Args:
    def model_dump(self, **_):
        return {}


def _trained_sorter(weights_file: Path, embeddings: Path):
    """The trained sorter, called directly because no Celery worker runs here."""
    sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
    from train_question_sorter import Embedder

    from eureka.copilot.question_sorter import SURE_ENOUGH, classify

    embed, weights = Embedder(embeddings), json.loads(weights_file.read_text(encoding="utf-8"))

    def sort(query):
        kind, sure = classify(embed([query])[0], weights)
        return kind if sure >= SURE_ENOUGH else None

    return sort


def _stand_ins(sorter):
    for name in ("tool_league_table", "tool_district_profile", "tool_active_rumors", "tool_forecast", "tool_neighbors", "tool_trend", "tool_division_rollup"):
        yield patch.object(intent_router, name, lambda *a, **k: {"error": "stand-in"})
    for name in ("compare_districts", "graph_spillover_analysis", "rebuttal_impact_audit", "scheme_grievance_matrix", "temporal_anomaly_drilldown"):
        yield patch.object(analytical_tools, name, lambda *a, **k: {})
    yield patch.object(intent_router, "sort_question", sorter)
    yield patch.object(intent_router, "_releases_answer", lambda query: False)
    yield patch.object(public_records, "public_records_for_question", lambda *a: None)
    yield patch.object(records, "add_records_when_unscored", lambda *a, **k: None)
    yield patch.object(records, "records_for_question", lambda *a, **k: (_Args(), {}))

    def share(*_):
        return _Args(), {}

    yield patch.object(news, "verified_share_for_question", share)
    yield patch.object(news, "tone_for_question", lambda *a, **k: (_Args(), {}))
    yield patch.object(news, "outside_event_for_question", lambda *a: None)


def route(query: str, normalize: bool):
    reading = normalize_question(query) if normalize else Reading(query, False)
    if reading.choices:
        return "ask", sorted(code for code in reading.choice_codes if code), reading.text
    districts = extract_districts_from_query(reading.text)
    gate = classify_nirdeshak_intent(reading.text, STATE).intent_type
    if gate in ("out_of_scope_blocked", "chitchat_greeting", "capability_help"):
        return "none", districts, reading.text
    found = intent_router.match_fast_path(reading.text, STATE)
    return (found[0] if found else "none"), districts, reading.text


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--half", choices=("dev", "heldout", "all"), default="all")
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--sorter", type=Path, help="sorter.json to use; without it the sorter is off")
    parser.add_argument("--embeddings", type=Path, default=Path("/models/embeddings"))
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    cases = {"dev": cases[::2], "heldout": cases[1::2], "all": cases}[args.half]
    patches = list(_stand_ins(_trained_sorter(args.sorter, args.embeddings) if args.sorter else lambda query: None))
    for item in patches:
        item.start()
    scores = defaultdict(lambda: [0, 0, 0])
    wrong_place, worse = {False: [], True: []}, []
    for case in cases:
        right = {}
        for normalize in (False, True):
            tool, districts, text = route(case["query"], normalize)
            expected = sorted(case["districts"])
            # An unclear spelling is right only when the officer is asked and the choices include the true ones.
            right[normalize] = tool == case["tool"] and (set(expected) <= set(districts) if tool == "ask" else sorted(districts) == expected)
            if tool != "ask" and set(districts) - set(expected):
                wrong_place[normalize].append(case["id"])
        row = scores[case["group"]]
        row[0] += 1
        row[1] += right[False]
        row[2] += right[True]
        if right[False] and not right[True]:
            worse.append(case["id"])
        if args.show and not right[True]:
            print(case["id"], case["group"], "|", case["query"], "|", text, "| got", tool, districts, "| want", case["tool"], expected)
    for item in patches:
        item.stop()
    for group, (count, before, after) in scores.items():
        print(f"{group:14} {count:3}  before {before / count:4.0%}  after {after / count:4.0%}")
    messy = [value for group, value in scores.items() if group != "clean"]
    count, before, after = (sum(column) for column in zip(*messy))
    print(f"messy total    {count:3}  before {before / count:4.0%}  after {after / count:4.0%}")
    print("wrong district chosen: before", len(wrong_place[False]), "after", wrong_place[True], "| got worse:", worse)
    normalize_question.cache_clear()
    times = []
    for case in cases:
        started = time.perf_counter()
        normalize_question(case["query"])
        times.append(1000 * (time.perf_counter() - started))
    times.sort()
    print(f"added time: median {times[len(times) // 2]:.1f} ms, slowest {times[-1]:.1f} ms")


if __name__ == "__main__":
    main()
