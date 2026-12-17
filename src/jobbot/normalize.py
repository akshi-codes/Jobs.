"""Turn raw Hirebase job dicts (direct API or via Alexandria) into Job objects."""

from __future__ import annotations

import html
import re
from datetime import date
from typing import Any

from .models import Job, Location

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def html_to_text(value: str | None) -> str:
    if not value:
        return ""
    text = _TAG_RE.sub(" ", value)
    return _WS_RE.sub(" ", html.unescape(text)).strip()


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _date(value: Any) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def format_salary(salary: Any) -> str | None:
    if not isinstance(salary, dict):
        return None
    lo, hi = _num(salary.get("min")), _num(salary.get("max"))
    if lo is None and hi is None:
        return None
    currency = salary.get("currency") or ""
    period = salary.get("period") or ""
    period = {"year": "yearly", "hour": "hourly"}.get(period, period)
    if lo is not None and hi is not None and lo != hi:
        amount = f"{lo:,.0f}-{hi:,.0f}"
    else:
        amount = f"{(lo if lo is not None else hi):,.0f}"
    suffix = f"/{period}" if period else ""
    return f"{amount} {currency}{suffix}".strip()


def job_key(raw: dict[str, Any]) -> str:
    if raw.get("md5_hash"):
        return f"md5:{raw['md5_hash']}"
    if raw.get("_id"):
        return f"id:{raw['_id']}"
    locs = raw.get("locations") or [{}]
    first = locs[0] if isinstance(locs[0], dict) else {}
    parts = [raw.get("company_name"), raw.get("job_title"), first.get("city") or raw.get("location_raw")]
    return "x:" + "|".join(str(p or "").strip().lower() for p in parts)


def normalize_job(raw: dict[str, Any], query: str, title_fallback: bool = False) -> Job:
    yoe = raw.get("yoe_range") if isinstance(raw.get("yoe_range"), dict) else {}
    locations = [
        Location(city=loc.get("city"), region=loc.get("region"), country=loc.get("country"))
        for loc in raw.get("locations") or []
        if isinstance(loc, dict)
    ]
    description = raw.get("description_markdown") or html_to_text(raw.get("description"))
    return Job(
        key=job_key(raw),
        job_id=raw.get("_id"),
        title=(raw.get("job_title") or raw.get("job_title_raw") or "").strip(),
        company=(raw.get("company_name") or "").strip(),
        apply_link=raw.get("application_link") or raw.get("job_board_link"),
        location_type=raw.get("location_type"),
        locations=locations,
        location_raw=raw.get("location_raw"),
        description=description,
        requirements_summary=raw.get("requirements_summary") or "",
        skills=[s for s in raw.get("skills") or [] if isinstance(s, str)],
        technologies=[t for t in raw.get("technologies") or [] if isinstance(t, str)],
        yoe_min=_num(yoe.get("min")),
        yoe_max=_num(yoe.get("max")),
        experience_level=raw.get("experience_level"),
        job_type=raw.get("job_type"),
        salary=format_salary(raw.get("salary_range")),
        date_posted=_date(raw.get("date_posted")),
        recruiter_agency=bool(raw.get("recruiter_agency")),
        title_fallback=title_fallback,
        queries=[query],
    )


def extract_jobs(payload: Any) -> tuple[list[dict[str, Any]], bool]:
    """Return (raw jobs, title_fallback_used) from a Hirebase search response body."""
    if isinstance(payload, list):
        return [j for j in payload if isinstance(j, dict)], False
    if not isinstance(payload, dict):
        return [], False
    for key in ("jobs", "results", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            return [j for j in value if isinstance(j, dict)], bool(payload.get("title_fallback"))
        if isinstance(value, dict) and isinstance(value.get("jobs"), list):
            return extract_jobs(value)
    return [], False
