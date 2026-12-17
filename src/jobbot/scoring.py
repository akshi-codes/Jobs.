"""Rule-based fit score (0-100) with human-readable reasons. Salary is never used for ranking."""

from __future__ import annotations

import re
from datetime import date

from .config import Config
from .models import Evaluation, Job, ScoredJob

SKILL_MAX = 50
TITLE_MAX = 20
EXPERIENCE_POINTS = {"Match": 15, "Unknown": 10, "Stretch": 6}
LOCATION_POINTS = {
    "preferred_city": 10,
    "in_country": 8,
    "remote_in_country": 9,
    "remote_worldwide": 8,
    "remote_unclear": 4,
}

# Words that are too ambiguous to count from free-text descriptions.
_DESCRIPTION_PATTERNS = {
    "rest": r"\brest(?:ful)?\s*(?:api|apis|services?)\b|\brestful\b",
    "react": r"\breact(?:\.js|js)?\b(?!\s+(?:to|quickly|fast))",
    "spring": r"\bspring\b(?!\s+(?:boot|security))",
}


def _contains_term(text: str, term: str) -> bool:
    pattern = _DESCRIPTION_PATTERNS.get(term) or rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
    return re.search(pattern, text) is not None


def match_skills(job: Job, weights: dict[str, float]) -> list[str]:
    listed = " | ".join(s.lower() for s in job.skills + job.technologies)
    free_text = " ".join([job.title, job.requirements_summary, job.description]).lower()
    matched = []
    for term in weights:
        t = term.lower()
        if _contains_term(listed, t) or _contains_term(free_text, t):
            matched.append(term)
    return matched


def find_gaps(job: Job, weights: dict[str, float], limit: int = 4) -> list[str]:
    known = [k.lower() for k in weights]
    gaps: list[str] = []
    for item in job.skills + job.technologies:
        low = item.lower().strip()
        if not low or len(low) > 40:
            continue
        if any(k in low or low in k for k in known):
            continue
        if item not in gaps:
            gaps.append(item)
        if len(gaps) >= limit:
            break
    return gaps


def _title_points(job: Job, cfg: Config) -> tuple[int, str]:
    title = job.title.lower()
    strong = next((t for t in cfg.scoring.strong_title_terms if t in title), None)
    if strong:
        return TITLE_MAX, f"title fits ({strong})"
    if any(w in title for w in ("software", "developer", "engineer")):
        return 14, "generic engineering title"
    return 8, "title is a loose fit"


def _freshness_points(posted: date | None, today: date) -> tuple[int, str]:
    if posted is None:
        return 1, "posting date unknown"
    age = (today - posted).days
    if age <= 1:
        return 5, "posted today" if age <= 0 else "posted yesterday"
    if age <= 3:
        return 3, f"posted {age} days ago"
    return 1, f"posted {age} days ago"


def verdict_for(score: int) -> str:
    if score >= 70:
        return "Strong"
    if score >= 50:
        return "Good"
    return "Weak"


def score_job(job: Job, ev: Evaluation, cfg: Config, today: date) -> ScoredJob:
    weights = cfg.scoring.skills
    matched = match_skills(job, weights)
    skill_sum = sum(weights[m] for m in matched)
    skill_pts = round(min(1.0, skill_sum / cfg.scoring.skill_points_for_full_marks) * SKILL_MAX)

    title_pts, title_note = _title_points(job, cfg)
    exp_pts = EXPERIENCE_POINTS.get(ev.experience_fit, 6)
    loc_pts = LOCATION_POINTS.get(ev.location_points_key, 4)
    fresh_pts, fresh_note = _freshness_points(job.date_posted, today)

    score = max(0, min(100, skill_pts + title_pts + exp_pts + loc_pts + fresh_pts))
    gaps = find_gaps(job, weights)

    top = sorted(matched, key=lambda m: -weights[m])[:4]
    reasons = [
        f"skills: {', '.join(top)}" if top else "few resume skills mentioned",
        f"{ev.experience_fit.lower()}: {ev.experience_note}" if ev.experience_note else ev.experience_fit.lower(),
        ev.location_note,
        title_note,
        fresh_note,
    ]
    if gaps:
        reasons.append(f"gaps: {', '.join(gaps)}")
    if job.title_fallback:
        reasons.append("close match (Hirebase broadened the title search)")

    return ScoredJob(
        job=job,
        evaluation=ev,
        score=score,
        verdict=verdict_for(score),
        reasons=[r for r in reasons if r],
        matched_skills=matched,
        gaps=gaps,
    )
