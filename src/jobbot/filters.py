"""Decide whether a job fits: experience (match / stretch / reject) and location (India or open remote)."""

from __future__ import annotations

import re

from .config import Config
from .models import Evaluation, Job

_YOE_RE = re.compile(
    r"(?<![\d.])(\d{1,2})(?:\.\d)?\s*(?:\+|plus)?\s*(?:(?:-|–|to)\s*(\d{1,2})(?:\.\d)?\s*\+?\s*)?"
    r"(?:years?|yrs?)\b(?P<tail>.{0,40})",
    re.IGNORECASE,
)

_REMOTE_RESTRICTED_RE = re.compile(
    r"\b(?:us|u\.s\.|usa|united states|canada|uk|eu|europe|latam|emea)[- ]?(?:only|based)\b"
    r"|\bauthori[sz]ed to work in the (?:us|u\.s\.|united states|uk|eu)\b"
    r"|\bmust (?:be|reside|live) (?:located |based )?in (?:the )?(?!india)(?:us|u\.s\.|usa|united states|canada|uk"
    r"|europe|eu|germany|australia)\b"
    r"|\b(?:est|pst|cst|cet) (?:time ?zone|hours)\b"
    r"|\bwithin the (?:us|united states|uk|eu)\b",
    re.IGNORECASE,
)

LEVEL_TO_FIT = {
    "Entry-Level": "Match",
    "Junior / Associate": "Match",
    "Mid-Level": "Stretch",
}


def yoe_from_text(text: str) -> float | None:
    """Minimum years asked for in free text, e.g. '2-4 years of experience' -> 2. None if not stated."""
    for m in _YOE_RE.finditer(text or ""):
        tail = m.group("tail").lower()
        if "experience" in tail or "exp" in tail or " of " in tail[:5]:
            return float(m.group(1))
    return None


def _title_excluded(title: str, terms: list[str]) -> str | None:
    lowered = f" {re.sub(r'[^a-z0-9]+', ' ', title.lower())} "
    for term in terms:
        if f" {term.lower()} " in lowered:
            return term
    return None


def _fmt_years(lo: float | None, hi: float | None) -> str:
    def f(x: float) -> str:
        return f"{x:g}"

    if lo is None:
        return ""
    if hi is not None and hi != lo:
        return f"{f(lo)}-{f(hi)} yrs"
    return f"{f(lo)}+ yrs"


def check_experience(job: Job, cfg: Config) -> tuple[str | None, str]:
    """Returns (fit or None to reject, note)."""
    exp = cfg.experience
    if job.experience_level in exp.reject_levels:
        return None, f"level {job.experience_level}"

    lo, hi, source = job.yoe_min, job.yoe_max, "listed"
    if lo is None:
        lo = yoe_from_text(" ".join([job.requirements_summary, job.description]))
        hi, source = None, "from description"

    if lo is not None:
        note = f"asks {_fmt_years(lo, hi)}" + (" (from description)" if source != "listed" else "")
        if lo <= exp.max_years:
            return "Match", note
        if lo < exp.stretch_below_years:
            return "Stretch", note
        return None, note

    fit = LEVEL_TO_FIT.get(job.experience_level or "")
    if fit:
        return fit, f"YOE not stated, level {job.experience_level}"
    return "Unknown", "YOE not stated"


def check_location(job: Job, cfg: Config) -> tuple[str | None, str]:
    """Returns (location key or None to reject, note)."""
    loc_cfg = cfg.locations
    country = loc_cfg.country.lower()
    preferred = [c.lower() for c in loc_cfg.preferred_cities]
    raw = (job.location_raw or "").lower()

    in_country = any((loc.country or "").lower() == country for loc in job.locations) or country in raw
    preferred_hit = next(
        (
            loc.city
            for loc in job.locations
            if (loc.country or "").lower() == country and (loc.city or "").lower() in preferred
        ),
        None,
    ) or next((c.title() for c in preferred if c in raw), None)

    is_remote = (job.location_type or "").lower() == "remote"

    if is_remote:
        if in_country:
            return "remote_india", f"Remote ({loc_cfg.country})"
        if not loc_cfg.allow_remote_worldwide:
            return None, "remote outside India"
        text = " ".join([job.location_raw or "", job.requirements_summary, job.description])
        if _REMOTE_RESTRICTED_RE.search(text):
            return None, "remote, restricted to another country"
        countries = sorted({loc.country for loc in job.locations if loc.country})
        if countries:
            return "remote_unclear", f"Remote, listed for {', '.join(countries[:3])} (check eligibility)"
        return "remote_worldwide", "Remote (worldwide)"

    if not in_country:
        return None, "not in India and not remote"
    mode = job.location_type or "On-site"
    if preferred_hit:
        return "preferred_city", f"{preferred_hit} ({mode})"
    return "india", f"India ({mode})"


def evaluate(job: Job, cfg: Config) -> Evaluation:
    term = _title_excluded(job.title, cfg.exclude_title_terms)
    if term:
        return Evaluation(keep=False, reject_reason=f"title has '{term}'")
    if job.company and job.company.lower() in {c.lower() for c in cfg.exclude_companies}:
        return Evaluation(keep=False, reject_reason="excluded company")
    if job.recruiter_agency:
        return Evaluation(keep=False, reject_reason="recruiting agency")
    if job.job_type and job.job_type not in ("Full Time",):
        return Evaluation(keep=False, reject_reason=f"job type {job.job_type}")

    fit, exp_note = check_experience(job, cfg)
    if fit is None:
        return Evaluation(keep=False, experience_note=exp_note, reject_reason=f"experience: {exp_note}")

    loc_key, loc_note = check_location(job, cfg)
    if loc_key is None:
        return Evaluation(keep=False, location_note=loc_note, reject_reason=f"location: {loc_note}")

    return Evaluation(
        keep=True,
        experience_fit=fit,
        experience_note=exp_note,
        location_note=loc_note,
        location_points_key=loc_key,
    )
