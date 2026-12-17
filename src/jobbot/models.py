from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


@dataclass
class Location:
    city: str | None = None
    region: str | None = None
    country: str | None = None

    def label(self) -> str:
        return ", ".join(p for p in (self.city, self.region, self.country) if p)


@dataclass
class Job:
    key: str
    job_id: str | None
    title: str
    company: str
    apply_link: str | None
    location_type: str | None
    locations: list[Location]
    location_raw: str | None
    description: str
    requirements_summary: str
    skills: list[str]
    technologies: list[str]
    yoe_min: float | None
    yoe_max: float | None
    experience_level: str | None
    job_type: str | None
    salary: str | None
    date_posted: date | None
    recruiter_agency: bool = False
    title_fallback: bool = False
    queries: list[str] = field(default_factory=list)

    def location_label(self) -> str:
        labels = [loc.label() for loc in self.locations if loc.label()]
        if labels:
            unique = list(dict.fromkeys(labels))
            more = f" (+{len(unique) - 3} more)" if len(unique) > 3 else ""
            return "; ".join(unique[:3]) + more
        return self.location_raw or ""


@dataclass
class Evaluation:
    keep: bool
    experience_fit: str = ""  # Match / Stretch / Unknown
    experience_note: str = ""
    location_note: str = ""
    location_points_key: str = ""  # preferred_city / india / remote_india / remote_worldwide / remote_unclear
    reject_reason: str = ""


@dataclass
class ScoredJob:
    job: Job
    evaluation: Evaluation
    score: int
    verdict: str
    reasons: list[str]
    matched_skills: list[str]
    gaps: list[str]


def now_utc() -> datetime:
    return datetime.now(UTC)


def today_ist(now: datetime | None = None) -> date:
    return (now or now_utc()).astimezone(IST).date()
