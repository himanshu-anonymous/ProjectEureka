"""Builds a department's press brief from collected news.

No language model is used. Every sentence is a fixed template, and every number in it is the length of a list of stories.
"""

import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from sqlalchemy import select

from eureka.copilot.records import IST, _today
from eureka.core.database import sync_db_context
from eureka.core.reference_data import DEPARTMENTS, DISTRICTS
from eureka.departments.store import departments_of
from eureka.models.enums import UserRole
from eureka.models.orm import DepartmentBrief

PERIODS = ("daily", "weekly")
VERSION = 1
MIN_TONED = 5
MAX_UNTAGGED_SHARE = 0.2
TOP = 5
DEPARTMENT_NAMES = {code: (name_en, name_mr) for code, name_en, name_mr, _order in DEPARTMENTS}
DISTRICT_NAMES = {code: (name_en, name_mr) for code, _division, name_en, name_mr, _former in DISTRICTS}
MONTHS_MR = ("जानेवारी", "फेब्रुवारी", "मार्च", "एप्रिल", "मे", "जून", "जुलै", "ऑगस्ट", "सप्टेंबर", "ऑक्टोबर", "नोव्हेंबर", "डिसेंबर")

Window = Tuple[date, date]


class NewsUnavailable(Exception):
    pass


def window(period: str, today: date) -> Window:
    """The last whole day, or the last whole Monday to Sunday, before today."""
    if period == "daily":
        return today - timedelta(days=1), today - timedelta(days=1)
    monday = today - timedelta(days=today.weekday())
    return monday - timedelta(days=7), monday - timedelta(days=1)


def period_before(start: date, end: date) -> Window:
    return start - (end - start) - timedelta(days=1), start - timedelta(days=1)


def day_text(day: date, language: str) -> str:
    month = MONTHS_MR[day.month - 1] if language == "mr" else day.strftime("%B")
    return f"{day.day} {month} {day.year}"


class News:
    """Statewide news and its department tags, read once for each period."""

    def __init__(self) -> None:
        self._read: Dict[Window, Tuple[List[Dict[str, Any]], Dict[str, List[str]]]] = {}

    def read(self, start: date, end: date) -> Tuple[List[Dict[str, Any]], Dict[str, List[str]]]:
        if (start, end) not in self._read:
            from eureka.copilot.news import recent_news
            from eureka.copilot.tools import CopilotPrincipal

            items = recent_news(CopilotPrincipal(username="department-briefs", role=UserRole.DG_STATE_ADMIN), start, end)
            if items is None:
                raise NewsUnavailable
            with sync_db_context() as session:
                tags = departments_of(session, [item["source_id"] for item in items])
            self._read[(start, end)] = items, tags
        return self._read[(start, end)]


def one_line(text: Optional[str]) -> str:
    """Text from a feed or a person, unable to start a new line in a brief."""
    return " ".join((text or "").split())


def _link(url: Optional[str]) -> Optional[str]:
    if len((url or "").split()) != 1:
        return None
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    return parts.geturl() if parts.scheme in ("http", "https") and parts.netloc else None


def _story(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item["source_id"], "title": one_line(item["title"]), "date": item["date"], "district_code": item["district_code"],
        "outlet": one_line(item["outlet"]) or None, "source_url": _link(item["source_url"]), "tone": item["tone"], "verified": item["verified"],
    }


def _toned(stories: List[Dict[str, Any]], tone: Optional[str] = None) -> List[Dict[str, Any]]:
    tones = (tone,) if tone else ("negative", "neutral", "positive")
    return [story for story in stories if story["tone"] in tones]


def _counts(stories: List[Dict[str, Any]], untagged: int) -> Dict[str, int]:
    return {
        "total": len(stories), **{tone: len(_toned(stories, tone)) for tone in ("negative", "neutral", "positive")},
        "verified": sum(story["verified"] for story in stories), "untagged_in_period": untagged,
    }


def _sentence(key: str, en: str, mr: str, links: Dict[str, List[Dict[str, Any]]], **derived: int) -> Dict[str, Any]:
    """A filled template. Each linked number is the length of its list of stories."""
    numbers = {**{name: len(stories) for name, stories in links.items()}, **derived}
    ids = {name: [story["id"] for story in stories] for name, stories in links.items()}
    shown = {name: abs(value) for name, value in numbers.items()}
    return {
        "key": key, "numbers": numbers, "en": en.format(**shown), "mr": mr.format(**shown), "links": ids,
        # The screen fills the template itself, so each number opens exactly its own stories.
        "template": {"en": en, "mr": mr},
    }


def _sentences(
    department_code: str, period: str, stories: List[Dict[str, Any]], before: List[Dict[str, Any]], shares: Optional[Tuple[int, int]],
) -> List[Dict[str, Any]]:
    name_en, name_mr = DEPARTMENT_NAMES[department_code]
    when_en, when_mr = ("on this day", "या दिवशी") if period == "daily" else ("in this week", "या आठवड्यात")
    one = len(stories) == 1
    toned, negative = _toned(stories), _toned(stories, "negative")
    result = [_sentence(
        "total",
        f"{{total}} news {'story' if one else 'stories'} about the {name_en} {'was' if one else 'were'} published {when_en}.",
        f"{when_mr} {name_mr}ाशी संबंधित {{total}} {'बातमी प्रसिद्ध झाली' if one else 'बातम्या प्रसिद्ध झाल्या'}.",
        {"total": stories},
    ), _sentence(
        "verification", "Verification: {verified} verified, {unverified} unverified.", "पडताळणी: झालेली {verified}, न झालेली {unverified}.",
        {"verified": [s for s in stories if s["verified"]], "unverified": [s for s in stories if not s["verified"]]},
    )]
    if len(toned) < MIN_TONED:
        result.append(_sentence(
            "too_few", "There is not enough news to judge the tone. Stories with a tone reading: {toned}.",
            "बातम्यांचा सूर ठरवण्यासाठी पुरेशा बातम्या नाहीत. सूर ठरवलेल्या बातम्या: {toned}.", {"toned": toned},
        ))
    tones = {tone: _toned(stories, tone) for tone in ("negative", "neutral", "positive")}
    result.append(_sentence(
        "tone", "Tone: {negative} negative, {neutral} neutral, {positive} positive.",
        "बातम्यांचा सूर: नकारात्मक {negative}, तटस्थ {neutral}, सकारात्मक {positive}.", tones,
    ))
    if untoned := [story for story in stories if not story["tone"]]:
        result.append(_sentence("untoned", "Without a tone reading: {untoned}.", "सूर न ठरवलेल्या बातम्या: {untoned}.", {"untoned": untoned}))
    if len(toned) < MIN_TONED:
        return result

    if shares is None:
        result.append(_sentence(
            "no_comparison", "There is not enough news from the period before to compare.",
            "आधीच्या कालावधीशी तुलना करण्यासाठी पुरेशा बातम्या नाहीत.", {},
        ))
    else:
        previous_toned, previous_negative = _toned(before), _toned(before, "negative")
        points = shares[0] - shares[1]
        unit_en, unit_mr = ("percentage point", "टक्का अंक") if abs(points) == 1 else ("percentage points", "टक्के अंक")
        moved_en, moved_mr = (
            (f"Higher by {{points}} {unit_en}.", f"वाढ: {{points}} {unit_mr}.") if points > 0 else
            (f"Lower by {{points}} {unit_en}.", f"घट: {{points}} {unit_mr}.") if points < 0 else
            ("No change.", "कोणताही बदल नाही.")
        )
        derived = {"share": shares[0], "previous_share": shares[1]}
        if points:
            derived["points"] = points
        result.append(_sentence(
            "change",
            "Negative stories among those with a tone reading: {negative} of {toned} ({share}%), "
            "against {previous_negative} of {previous_toned} ({previous_share}%) in the period before. " + moved_en,
            "सूर ठरवलेल्या बातम्यांमधील नकारात्मक बातम्या: {toned} पैकी {negative} ({share}%), "
            "आधीच्या कालावधीत {previous_toned} पैकी {previous_negative} ({previous_share}%). " + moved_mr,
            {"negative": negative, "toned": toned, "previous_negative": previous_negative, "previous_toned": previous_toned},
            **derived,
        ))

    by_district = Counter(story["district_code"] for story in negative if story["district_code"]).most_common(2)
    # Only a district that clearly leads is worth pointing to.
    if by_district and by_district[0][1] >= 2 and (len(by_district) == 1 or by_district[0][1] > by_district[1][1]):
        code = by_district[0][0]
        district_en, district_mr = DISTRICT_NAMES[code]
        result.append(_sentence(
            "district", f"{{count}} of {{negative}} negative stories are from {district_en} district.",
            f"नकारात्मक {{negative}} बातम्यांपैकी {{count}} {district_mr} जिल्ह्यातील आहेत.",
            {"count": [story for story in negative if story["district_code"] == code], "negative": negative},
        ))
    return result


def build_content(
    news: News, department_code: str, period: str, start: date, end: date,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """The brief, or None with the reason it must not be drafted."""
    items, tags = news.read(start, end)
    untagged = sum(item["source_id"] not in tags for item in items)
    stories = [_story(item) for item in items if department_code in tags.get(item["source_id"], ())]
    info = {"total": len(stories), "untagged": untagged, "collected": len(items)}
    if items and untagged > MAX_UNTAGGED_SHARE * len(items):
        return None, {**info, "reason": "untagged"}
    if not stories:
        return None, {**info, "reason": "no_stories"}

    earlier, earlier_tags = news.read(*period_before(start, end))
    earlier_untagged = sum(item["source_id"] not in earlier_tags for item in earlier)
    # With no news collected, or much of it untagged, a count for the period before would be too low.
    comparable = bool(earlier) and earlier_untagged <= MAX_UNTAGGED_SHARE * len(earlier)
    before = [_story(item) for item in earlier if department_code in earlier_tags.get(item["source_id"], ())]
    toned, previous_toned = _toned(stories), _toned(before)
    shares = points = None
    if comparable and len(toned) >= MIN_TONED and len(previous_toned) >= MIN_TONED:
        # The change is between the two shares as shown, so the sentence never contradicts itself.
        shares = tuple(round(100 * len(_toned(group, "negative")) / len(_toned(group))) for group in (stories, before))
        points = shares[0] - shares[1]
    judged = len(toned) >= MIN_TONED

    def extreme(tone: str) -> List[Dict[str, Any]]:
        strength = {item["source_id"]: item["strength"] for item in items}
        return sorted(_toned(stories, tone), key=lambda s: (strength[s["id"]], s["date"]), reverse=True)[:TOP] if judged else []

    districts = Counter(story["district_code"] for story in stories if story["district_code"])
    negative_by_district = Counter(story["district_code"] for story in _toned(stories, "negative"))
    outlets = Counter(story["outlet"] for story in stories if story["outlet"])
    return {
        "version": VERSION, "department_code": department_code, "period": period, "start": start.isoformat(), "end": end.isoformat(),
        "collected_until": datetime.now(IST).isoformat(),
        "totals": _counts(stories, untagged),
        "previous": _counts(before, earlier_untagged) if comparable else None,
        "change": {"negative_share_points": points, "enough": points is not None},
        "districts": [
            {"district_code": code, "total": total, "negative": negative_by_district[code]}
            for code, total in sorted(districts.items(), key=lambda row: (-row[1], -negative_by_district[row[0]], row[0]))[:TOP]
        ],
        "worst": extreme("negative"), "best": extreme("positive"),
        "outlets": [{"name": name, "total": total} for name, total in outlets.most_common(TOP)],
        "sentences": _sentences(department_code, period, stories, before, shares),
        "stories": stories + (previous_toned if points is not None else []),
    }, info


def draft_brief(
    news: News, department_code: str, period: str, start: date, end: date, refresh: bool = True, redraft_rejected: bool = False,
) -> Dict[str, Any]:
    """Saves or refreshes a draft. An approved brief is final; a rejected one is redrafted only when an officer asks."""
    open_to = ("draft", "rejected") if redraft_rejected else ("draft",)
    where = (DepartmentBrief.department_code == department_code, DepartmentBrief.period == period, DepartmentBrief.start_date == start)
    with sync_db_context() as session:
        found = session.execute(select(DepartmentBrief.id, DepartmentBrief.status).where(*where)).first()
    if found and (found.status not in open_to or not refresh):
        return {"id": str(found.id), "reason": "reviewed" if found.status not in open_to else "exists"}
    content, info = build_content(news, department_code, period, start, end)
    if content is None:
        return {"id": None, **info}
    with sync_db_context() as session:
        brief = session.scalar(select(DepartmentBrief).where(*where).with_for_update())
        if brief is None:
            brief = DepartmentBrief(
                id=uuid.uuid4(), department_code=department_code, period=period, start_date=start, end_date=end, status="draft",
            )
            session.add(brief)
        elif brief.status not in open_to:
            return {"id": str(brief.id), "reason": "reviewed"}
        elif brief.status == "rejected":
            # The rejection itself stays in HumanReviewAction.
            brief.status, brief.reviewed_by, brief.reviewed_at, brief.review_note = "draft", None, None, None
            brief.created_at = datetime.now(IST)
        brief.content = content
        session.commit()
        return {"id": str(brief.id), "reason": None, **info}


def draft_due(today: Optional[date] = None) -> Dict[str, Any]:
    """Yesterday's briefs, last week's on a Monday, and whatever was missed the day before."""
    today = today or _today()
    due = []
    for run_day, refresh in ((today, True), (today - timedelta(days=1), False)):
        due.append(("daily", *window("daily", run_day), refresh))
        if run_day.weekday() == 0:
            due.append(("weekly", *window("weekly", run_day), refresh))
    news, drafted, skipped, failed = News(), 0, [], []
    for period, start, end, refresh in due:
        for department_code in DEPARTMENT_NAMES:
            label = {"department_code": department_code, "period": period, "start": start.isoformat()}
            try:
                outcome = draft_brief(news, department_code, period, start, end, refresh)
            except NewsUnavailable:
                return {"status": "unavailable", "drafted": drafted, "skipped": skipped, "failed": failed}
            except Exception as exc:
                failed.append({**label, "error": type(exc).__name__})
                continue
            if outcome["reason"] is None:
                drafted += 1
            elif outcome["reason"] == "untagged":
                skipped.append({**label, "reason": "untagged", "untagged": outcome["untagged"], "collected": outcome["collected"]})
    return {"status": "partial" if failed else "completed", "drafted": drafted, "skipped": skipped, "failed": failed}
