"""fetch -> dedupe -> filter -> score -> write -> save state."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .config import Config
from .filters import evaluate
from .models import IST, Job, ScoredJob, now_utc, today_ist
from .normalize import normalize_job
from .scoring import score_job
from .sheets import SheetStore, State
from .sources import JobSource, SearchRequest, SearchResult, SourceError

log = logging.getLogger(__name__)

INGESTION_LAG = timedelta(hours=2)
WINDOW_FIELDS = ("ingested_after", "ingested_before")


@dataclass
class RunReport:
    source: str
    dry_run: bool
    window: tuple[datetime, datetime] | None = None
    requested: int = 0
    fetched: int = 0
    unique: int = 0
    already_seen: int = 0
    kept: list[ScoredJob] = field(default_factory=list)
    rejected: list[tuple[Job, str]] = field(default_factory=list)
    credits: float = 0.0
    credits_known: bool = False
    appended: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    state_advanced: bool = False

    def summary_line(self, now: datetime) -> str:
        stamp = now.astimezone(IST).strftime("%Y-%m-%d %H:%M IST")
        credits = f"{self.credits:g} credits" if self.credits_known else "credits n/a"
        return (
            f"Run {stamp}: {self.fetched} fetched, {self.unique - self.already_seen} new, "
            f"{len(self.kept)} kept, {credits}"
        )

    def markdown(self, now: datetime) -> str:
        lines = [f"### Job bot: {self.summary_line(now)}", "", f"Source: {self.source}"]
        if self.dry_run:
            lines.append("Dry run: nothing written to the sheet, state not advanced.")
        for w in self.warnings:
            lines.append(f"- Warning: {w}")
        for e in self.errors:
            lines.append(f"- Error: {e}")
        if self.kept:
            lines += ["", "| Score | Title | Company | Location | Experience |", "| --- | --- | --- | --- | --- |"]
            for s in self.kept[:10]:
                j = s.job
                cells = [str(s.score), j.title, j.company, j.location_label(), s.evaluation.experience_fit]
                lines.append("| " + " | ".join(c.replace("|", "/") for c in cells) + " |")
        if self.rejected:
            lines += ["", f"Filtered out {len(self.rejected)}:"]
            lines += [f"- {j.title} @ {j.company}: {why}" for j, why in self.rejected[:15]]
        return "\n".join(lines)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_requests(cfg: Config, max_jobs: int, window: tuple[datetime, datetime] | None) -> list[SearchRequest]:
    remaining = max_jobs
    exclusions = [f"-{t}" for t in cfg.exclude_title_terms]
    requests = []
    for q in cfg.queries:
        if remaining <= 0:
            break
        limit = min(q.limit, remaining)
        remaining -= limit
        body: dict[str, Any] = {**cfg.shared_filters, **q.filters()}
        body["job_titles"] = list(body.get("job_titles", [])) + exclusions
        if cfg.exclude_companies:
            body["exclude_companies"] = cfg.exclude_companies
        body["days_ago"] = cfg.days_ago
        body["limit"] = limit
        body["page"] = 1
        if window:
            body["ingested_after"] = _iso(window[0])
            body["ingested_before"] = _iso(window[1])
        requests.append(SearchRequest(name=q.name, body=body))
    return requests


def _window_rejected(result: SearchResult) -> bool:
    if not result.error:
        return False
    text = result.error.lower()
    return "ingested" in text or result.error_status in (400, 422)


def fetch(source: JobSource, requests: list[SearchRequest], report: RunReport) -> list[SearchResult]:
    results = source.search_many(requests)
    retry = [
        SearchRequest(r.name, {k: v for k, v in r.body.items() if k not in WINDOW_FIELDS})
        for r, res in zip(requests, results, strict=True)
        if _window_rejected(res) and any(k in r.body for k in WINDOW_FIELDS)
    ]
    if retry:
        report.warnings.append(
            "provider rejected ingested_after/ingested_before; retried with days_ago only "
            "(already-seen jobs may be billed again)"
        )
        retried = {r.name: r for r in source.search_many(retry)}
        results = [retried.get(r.name, r) for r in results]
    return results


def run(
    cfg: Config,
    source: JobSource,
    store: SheetStore | None,
    *,
    dry_run: bool = False,
    max_jobs: int | None = None,
    now: datetime | None = None,
) -> RunReport:
    now = now or now_utc()
    today = today_ist(now)
    report = RunReport(source=source.label, dry_run=dry_run)

    if store:
        store.ensure_tabs()
        state = store.load_state()
    else:
        state = State()

    window = None
    if cfg.only_new_since_last_run:
        start = state.last_window_end or now - timedelta(days=cfg.first_run_lookback_days)
        end = now - INGESTION_LAG
        if start >= end:
            report.warnings.append("no new time window since the last run; nothing fetched")
            return report
        window = (start, end)
        report.window = window

    cap = min(max_jobs or cfg.max_jobs_per_run, cfg.max_jobs_per_run)
    requests = build_requests(cfg, cap, window)
    report.requested = sum(r.body["limit"] for r in requests)
    results = fetch(source, requests, report)

    by_key: dict[str, Job] = {}
    for res in results:
        if res.credits is not None:
            report.credits += res.credits
            report.credits_known = True
        if res.error:
            report.errors.append(f"{res.name}: {res.error}")
            continue
        for raw in res.jobs:
            report.fetched += 1
            job = normalize_job(raw, res.name, res.title_fallback)
            if job.key in by_key:
                by_key[job.key].queries.append(res.name)
            else:
                by_key[job.key] = job
    if results and len(report.errors) == len(results):
        raise SourceError("every query failed: " + "; ".join(report.errors))

    report.unique = len(by_key)
    reseen_kept: list[str] = []
    new_seen: dict[str, tuple[str, str]] = {}
    for key, job in by_key.items():
        if key in state.seen:
            report.already_seen += 1
            if state.seen[key][1] == "Y":
                reseen_kept.append(key)
            continue
        ev = evaluate(job, cfg)
        if ev.keep:
            report.kept.append(score_job(job, ev, cfg, today))
        else:
            report.rejected.append((job, ev.reject_reason))
        new_seen[key] = (today.isoformat(), "Y" if ev.keep else "N")

    report.kept.sort(key=lambda s: (-s.score, -(s.job.date_posted.toordinal() if s.job.date_posted else 0)))

    if dry_run or not store:
        return report

    report.appended = store.write_jobs(report.kept, reseen_kept, today)
    store.write_digest(report.kept, report.summary_line(now), today)

    state.seen.update(new_seen)
    if window and not report.errors:
        state.last_window_end = window[1]
        report.state_advanced = True
    elif window:
        report.warnings.append("some queries failed; the next run will retry the same time window")
    state.prune(today)
    store.save_state(state)
    return report
