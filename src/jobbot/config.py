from __future__ import annotations

from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ExperienceConfig(BaseModel):
    max_years: float = 2
    stretch_below_years: float = 3
    reject_levels: list[str] = Field(default_factory=lambda: ["Senior", "Principal / Staff / Lead", "Executive"])


class LocationConfig(BaseModel):
    country: str = "India"
    preferred_cities: list[str] = Field(default_factory=list)
    allow_remote_worldwide: bool = True


class QueryConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    limit: int = Field(ge=1, le=100)
    job_titles: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)

    def filters(self) -> dict[str, Any]:
        """Hirebase body fields for this query (everything except name/limit)."""
        body = self.model_dump(exclude={"name", "limit"}, exclude_none=True)
        return {k: v for k, v in body.items() if v not in ([], {}, "")}


class ScoringConfig(BaseModel):
    skills: dict[str, float] = Field(default_factory=dict)
    skill_points_for_full_marks: float = 30
    strong_title_terms: list[str] = Field(default_factory=list)


class Config(BaseModel):
    source: Literal["alexandria", "hirebase"] = "alexandria"
    timezone: str = "Asia/Kolkata"
    max_jobs_per_run: int = Field(default=15, ge=1)
    days_ago: int = Field(default=7, ge=1)
    only_new_since_last_run: bool = True
    first_run_lookback_days: int = 7
    experience: ExperienceConfig = Field(default_factory=ExperienceConfig)
    locations: LocationConfig = Field(default_factory=LocationConfig)
    exclude_title_terms: list[str] = Field(default_factory=list)
    exclude_companies: list[str] = Field(default_factory=list)
    shared_filters: dict[str, Any] = Field(default_factory=dict)
    queries: list[QueryConfig]
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @model_validator(mode="after")
    def _check_budget(self) -> Config:
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone {self.timezone!r}; use an IANA name like Asia/Kolkata") from exc
        total = sum(q.limit for q in self.queries)
        if total > self.max_jobs_per_run:
            raise ValueError(f"query limits add up to {total}, more than max_jobs_per_run={self.max_jobs_per_run}")
        names = [q.name for q in self.queries]
        if len(names) != len(set(names)):
            raise ValueError("query names must be unique")
        return self


def load_config(path: str | Path = "config.yaml") -> Config:
    with open(path, encoding="utf-8") as fh:
        return Config.model_validate(yaml.safe_load(fh))
