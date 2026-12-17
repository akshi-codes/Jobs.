"""fetch -> dedupe -> filter -> score -> write -> save state."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from .config import Config
from .filters import evaluate
from .models import Job, ScoredJob, local_today, now_utc
from .normalize import normalize_job
from .scoring import score_job
from .sheets import SheetStore, State
from .sources import JobSource, SearchRequest, SearchResult, SourceError

log = logging.getLogger(__name__)

INGESTION_LAG = timedelta(hours=2)


@dataclass
class RunReport:
    source: str
    dry_run: bool
    tz: tzinfo = UTC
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
        stamp = now.astimezone(self.tz).strftime("%Y-%m-%d %H:%M %Z")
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


def build_requests(
    cfg: Config,
    max_jobs: int,
    window: tuple[datetime, datetime] | None = None,
    posted_from: date | None = None,
) -> list[SearchRequest]:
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
        if posted_from:
            body["date_posted_from"] = posted_from.isoformat()
        else:
            body["days_ago"] = cfg.days_ago
        body["limit"] = limit
        body["page"] = 1
        if window:
            body["ingested_after"] = _iso(window[0])
            body["ingested_before"] = _iso(window[1])
        requests.append(SearchRequest(name=q.name, body=body))
    return requests


_REJECTED_OPTION_RE = re.compile(
    r"(?:does not take|unknown (?:option|field|parameter)s?:?|extra (?:inputs?|fields?) (?:are )?not permitted:?)"
    r"\s*['\"`]?([a-z_]+)",
    re.IGNORECASE,
)
MAX_OPTION_RETRIES = 3


def rejected_option(result: SearchResult, body: dict[str, Any]) -> str | None:
    """The request field the provider refused, if the error names one we sent."""
    if not result.error:
        return None
    m = _REJECTED_OPTION_RE.search(result.error)
    return m.group(1) if m and m.group(1) in body else None


def fetch(source: JobSource, requests: list[SearchRequest], report: RunReport) -> list[SearchResult]:
    """Run the searches; if the provider refuses an option, drop it and retry (a few times at most)."""
    results = source.search_many(requests)
    by_name = {r.name: r for r in requests}
    dropped: list[str] = []
    for _ in range(MAX_OPTION_RETRIES):
        retry = []
        for res in results:
            req = by_name[res.name]
            bad = rejected_option(res, req.body)
            if bad:
                req = SearchRequest(req.name, {k: v for k, v in req.body.items() if k != bad})
                by_name[req.name] = req
                retry.append(req)
                if bad not in dropped:
                    dropped.append(bad)
        if not retry:
            break
        retried = {r.name: r for r in source.search_many(retry)}
        results = [retried.get(r.name, r) for r in results]
    if dropped:
        report.warnings.append(
            f"provider does not accept {', '.join(dropped)}; dropped it and retried. "
            "Remove it from config.yaml to avoid the extra call."
        )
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
    today = local_today(cfg.tz, now)
    report = RunReport(source=source.label, dry_run=dry_run, tz=cfg.tz)

    if store:
        store.ensure_tabs()
        state = store.load_state()
    else:
        state = State()

    window = None
    posted_from = None
    if cfg.only_new_since_last_run and source.supports_ingested_window:
        start = state.last_window_end or now - timedelta(days=cfg.first_run_lookback_days)
        end = now - INGESTION_LAG
        if start >= end:
            report.warnings.append("no new time window since the last run; nothing fetched")
            return report
        window = (start, end)
        report.window = window
    elif cfg.only_new_since_last_run and state.last_window_end:
        # Day-level "posted since the last run", never older than days_ago.
        last_run_day = state.last_window_end.astimezone(cfg.tz).date()
        posted_from = max(last_run_day, today - timedelta(days=cfg.days_ago))

    cap = min(max_jobs or cfg.max_jobs_per_run, cfg.max_jobs_per_run)
    requests = build_requests(cfg, cap, window, posted_from)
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
    if not report.errors:
        state.last_window_end = window[1] if window else now
        report.state_advanced = True
    else:
        report.warnings.append("some queries failed; the next run will retry the same time window")
    state.prune(today)
    store.save_state(state)
    return report
