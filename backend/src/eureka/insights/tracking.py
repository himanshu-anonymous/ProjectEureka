"""Press tone in equal whole days before and after an announcement, in Indian time.

The announcement day is left out because it cannot be split fairly. A change is only ever reported as
"changed after": other events may explain it.
"""

from collections import Counter
from datetime import date, timedelta
from math import exp, lgamma
from typing import Any, Dict, List, Optional, Sequence, Tuple

from eureka.copilot.news import TONES

MIN_TONED = 5
MIN_POINTS = 10
MAX_P = 0.05
MAX_UNTAGGED = 0.2


def periods(day: date, window: int) -> Tuple[Tuple[date, date], Tuple[date, date]]:
    return (day - timedelta(days=window), day - timedelta(days=1)), (day + timedelta(days=1), day + timedelta(days=window))


def _log_choose(n: int, k: int) -> float:
    return lgamma(n + 1) - lgamma(k + 1) - lgamma(n - k + 1)


def fisher_p(before: int, before_total: int, after: int, after_total: int) -> float:
    """Two-sided Fisher exact test: the chance of a split at least this uneven if nothing had changed."""
    found, total = before + after, before_total + after_total
    every = _log_choose(total, found)
    chances = {
        count: exp(_log_choose(before_total, count) + _log_choose(after_total, found - count) - every)
        for count in range(max(0, found - after_total), min(found, before_total) + 1)
    }
    # The tolerance counts splits exactly as likely as the observed one despite rounding.
    return min(1.0, sum(chance for chance in chances.values() if chance <= chances[before] * (1 + 1e-7)))


def _stories(items: Sequence[Dict[str, Any]], start: date, end: date) -> List[Dict[str, Any]]:
    """The newest copy of each headline in a period. Items arrive newest first."""
    inside = [item for item in items if start.isoformat() <= item["date"] <= end.isoformat()]
    return list({item["title"].strip(): item for item in reversed(inside)}.values())


def _side(items: Sequence[Dict[str, Any]], start: date, end: date) -> Dict[str, Any]:
    stories = _stories(items, start, end)
    counts = Counter(item["tone"] for item in stories if item["tone"] in TONES)
    toned = sum(counts.values())
    return {
        "start": start.isoformat(), "end": end.isoformat(), "total": len(stories), "toned": toned,
        "counts": {tone: counts[tone] for tone in TONES},
        "shares": {tone: round(100 * counts[tone] / toned, 1) for tone in TONES} if toned >= MIN_TONED else None,
    }


def compare(items: Sequence[Dict[str, Any]], day: date, window: int, today: date) -> Dict[str, Any]:
    """Both sides, the change in the negative share in percentage points, and what may be said about it."""
    (before_start, before_end), (after_start, after_end) = periods(day, window)
    before, after = _side(items, before_start, before_end), _side(items, after_start, after_end)
    result = {"before": before, "after": after, "change_points": None, "status": "running", "reason": None, "days_left": None}
    if today <= after_end:
        return {**result, "days_left": (after_end - today).days + 1}
    if min(before["toned"], after["toned"]) < MIN_TONED:
        return {**result, "status": "not_enough_data", "reason": "few"}
    negative = before["counts"]["negative"], before["toned"], after["counts"]["negative"], after["toned"]
    change = 100 * (negative[2] / negative[3] - negative[0] / negative[1])
    clear = round(abs(change), 6) >= MIN_POINTS and fisher_p(*negative) < MAX_P
    status = ("worse" if change > 0 else "better") if clear else "no_clear_change"
    return {**result, "change_points": round(change, 1), "status": status}


def _mostly_untagged(area: Sequence[Dict[str, Any]], tagged: Sequence[Dict[str, Any]], start: date, end: date) -> bool:
    """A headline counts as tagged when any copy of it in the period is."""
    stories, known = _stories(area, start, end), len(_stories(tagged, start, end))
    return bool(stories) and (len(stories) - known) / len(stories) > MAX_UNTAGGED


def track(
    news: Sequence[Dict[str, Any]], tags: Dict[str, List[str]], day: date, window: int,
    district_code: Optional[str], department_code: Optional[str], today: date,
) -> Dict[str, Any]:
    """The comparison for one announcement, with the other news of the same area as a background figure."""
    area = [item for item in news if district_code is None or item["district_code"] == district_code]
    if department_code is None:
        return {**compare(area, day, window, today), "background": None}

    tagged = [item for item in area if item["source_id"] in tags]
    mine = [item for item in tagged if department_code in tags[item["source_id"]]]
    result = compare(mine, day, window, today)
    if any(_mostly_untagged(area, tagged, start, end) for start, end in periods(day, window)):
        for side in (result["before"], result["after"]):
            side["shares"] = None
        if result["status"] != "running":
            result.update(status="not_enough_data", reason="untagged", change_points=None)
        return {**result, "background": None}
    titles = {item["title"].strip() for item in mine}
    others = [item for item in tagged if item["title"].strip() not in titles]
    return {**result, "background": compare(others, day, window, today)}
