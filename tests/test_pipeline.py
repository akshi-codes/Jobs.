from datetime import timedelta

import pytest
from conftest import ALEXANDRIA_JOB_SEARCH_OPTIONS, NOW, FakeFirecrawl, FakeSpreadsheet, WindowSource
from pydantic import ValidationError

from jobbot.config import Config, load_config
from jobbot.pipeline import build_requests, run
from jobbot.sheets import DIGEST_TAB, JOB_COLUMNS, JOBS_TAB, SheetStore
from jobbot.sources import AlexandriaSource, SourceError


def _setup(source_cls=AlexandriaSource, **fake_kwargs):
    fake = FakeFirecrawl(**fake_kwargs)
    sh = FakeSpreadsheet()
    return fake, sh, source_cls(fake), SheetStore(sh)


def _sent_options(fake):
    return [c["options"] for batch in fake.calls for c in batch]


def test_config_budget_fits_free_tier(cfg):
    assert sum(q.limit for q in cfg.queries) <= cfg.max_jobs_per_run == 15
    assert cfg.max_jobs_per_run * 2 * 31 <= 1000
    assert cfg.days_ago == 7


def test_config_rejects_limits_over_cap(cfg):
    data = cfg.model_dump()
    data["max_jobs_per_run"] = 5
    with pytest.raises(ValidationError, match="add up to"):
        Config.model_validate(data)


def test_requests_carry_filters_and_caps(cfg):
    reqs = build_requests(cfg, 10)
    assert [r.body["limit"] for r in reqs] == [7, 3]
    body = reqs[0].body
    assert body["days_ago"] == 7
    assert body["geo_locations"] == [{"country": "India"}]
    assert "-senior" in body["job_titles"] and "java developer" in body["job_titles"]
    assert body["yoe"] == {"min": 0, "max": 3}
    assert "sort_by" in body and body["sort_by"] != "salary"
    assert "name" not in body


def test_repo_config_only_sends_options_alexandria_accepts(cfg):
    for req in build_requests(cfg, cfg.max_jobs_per_run, posted_from=NOW.date()):
        assert set(req.body) <= ALEXANDRIA_JOB_SEARCH_OPTIONS, set(req.body) - ALEXANDRIA_JOB_SEARCH_OPTIONS


def test_window_requests_for_sources_that_support_it(cfg):
    window = (NOW - timedelta(days=1), NOW - timedelta(hours=2))
    body = build_requests(cfg, 10, window)[0].body
    assert body["ingested_after"] == "2026-12-16T04:30:00Z"
    assert body["ingested_before"] == "2026-12-17T02:30:00Z"


def test_first_run_writes_sheet_and_state(cfg):
    fake, sh, src, store = _setup()
    report = run(cfg, src, store, now=NOW)

    assert sum(c["options"]["limit"] for c in fake.calls[0]) == 15
    assert report.credits == 2 * report.fetched
    kept_titles = [s.job.title for s in report.kept]
    assert kept_titles[0] == "Java Backend Developer"
    assert set(kept_titles) == {
        "Java Backend Developer",
        "Backend Engineer",
        "Full Stack Developer",
        "Software Engineer",
    }
    scores = [s.score for s in report.kept]
    assert scores == sorted(scores, reverse=True)
    acme = report.kept[0].job
    assert sorted(acme.queries) == ["india-java-fullstack", "remote"]

    jobs_rows = [r for r in sh.tabs[JOBS_TAB].grid[1:] if any(r)]
    assert len(jobs_rows) == 4
    digest = sh.tabs[DIGEST_TAB].grid
    assert digest[0][0].startswith("Run 2026-12-17 10:00 IST")
    assert digest[2][JOB_COLUMNS.index("Title")] == "Java Backend Developer"

    state = SheetStore(sh).load_state()
    assert state.last_window_end == NOW
    assert len(state.seen) == report.unique == 8
    assert sum(1 for v in state.seen.values() if v[1] == "Y") == 4
    assert report.state_advanced
    assert not report.warnings and not report.errors

    assert len(fake.calls) == 1
    for opts in _sent_options(fake):
        assert opts["days_ago"] == 7
        assert "date_posted_from" not in opts and "ingested_after" not in opts


def test_second_run_dedupes_and_asks_only_for_jobs_posted_since_last_run(cfg):
    fake, sh, src, store = _setup()
    run(cfg, src, store, now=NOW)
    later = NOW + timedelta(days=1)
    report = run(cfg, src, SheetStore(sh), now=later)

    opts = fake.calls[1][0]["options"]
    assert opts["date_posted_from"] == "2026-12-17"
    assert "days_ago" not in opts
    assert report.already_seen == report.unique
    assert report.kept == []
    rows = [r for r in sh.tabs[JOBS_TAB].grid[1:] if any(r)]
    assert len(rows) == 4
    acme = next(r for r in rows if r[0] == "md5:aaa111")
    assert acme[JOB_COLUMNS.index("Last seen")] == "2026-12-18"
    assert sh.tabs[DIGEST_TAB].grid[2] == ["No new matching jobs this run."]


def test_posted_from_never_goes_back_more_than_days_ago(cfg):
    fake, sh, src, store = _setup()
    run(cfg, src, store, now=NOW)
    run(cfg, src, SheetStore(sh), now=NOW + timedelta(days=30))
    assert fake.calls[1][0]["options"]["date_posted_from"] == "2027-01-09"


def test_rejected_option_is_dropped_and_retried(cfg):
    fake, sh, src, store = _setup(extra_rejected=frozenset({"hide_recruiting_agencies"}))
    report = run(cfg, src, store, now=NOW)
    assert len(fake.calls) == 2
    assert all("hide_recruiting_agencies" not in o for o in fake.calls[1] for o in [o["options"]])
    assert report.kept and not report.errors
    assert any("does not accept hide_recruiting_agencies" in w for w in report.warnings)


def test_old_include_yoe_config_still_runs(cfg):
    cfg.shared_filters["include_yoe"] = "true"
    fake, sh, src, store = _setup()
    report = run(cfg, src, store, max_jobs=3, now=NOW)
    assert not report.errors and report.fetched == 3
    assert "include_yoe" not in fake.calls[-1][0]["options"]
    assert any("include_yoe" in w for w in report.warnings)


def test_unrelated_errors_are_not_retried(cfg):
    fake, sh, src, store = _setup(error_for={"python developer"})
    run(cfg, src, store, now=NOW)
    assert len(fake.calls) == 1


def test_partial_failure_does_not_advance_window(cfg):
    fake, sh, src, store = _setup(error_for={"python developer"})
    report = run(cfg, src, store, now=NOW)
    assert report.errors and not report.state_advanced
    assert SheetStore(sh).load_state().last_window_end is None
    assert report.kept


def test_all_queries_failing_raises(cfg):
    _, _, src, store = _setup(error_for={"software engineer"})
    with pytest.raises(SourceError, match="every query failed"):
        run(cfg, src, store, now=NOW)


def test_dry_run_writes_nothing(cfg):
    _, sh, src, store = _setup()
    report = run(cfg, src, store, dry_run=True, now=NOW)
    assert report.kept
    assert [r for r in sh.tabs[JOBS_TAB].grid[1:] if any(r)] == []
    assert SheetStore(sh).load_state().last_window_end is None


def test_max_jobs_override_lowers_cap(cfg):
    fake, _, src, store = _setup()
    run(cfg, src, store, max_jobs=5, now=NOW)
    assert [c["options"]["limit"] for c in fake.calls[0]] == [5]


def test_window_source_first_and_second_run(cfg):
    fake, sh, src, store = _setup(source_cls=WindowSource, strict=False)
    run(cfg, src, store, now=NOW)
    assert fake.calls[0][0]["options"]["ingested_after"] == "2026-12-10T04:30:00Z"
    assert SheetStore(sh).load_state().last_window_end == NOW - timedelta(hours=2)
    run(cfg, src, SheetStore(sh), now=NOW + timedelta(minutes=30))
    opts = fake.calls[1][0]["options"]
    assert opts["ingested_after"] == "2026-12-17T02:30:00Z"
    assert opts["ingested_before"] == "2026-12-17T03:00:00Z"
    assert "date_posted_from" not in opts


def test_window_source_clock_going_backwards_fetches_nothing(cfg):
    fake, sh, src, store = _setup(source_cls=WindowSource, strict=False)
    run(cfg, src, store, now=NOW)
    report = run(cfg, src, SheetStore(sh), now=NOW - timedelta(hours=1))
    assert len(fake.calls) == 1
    assert report.warnings


def test_repo_config_loads():
    from conftest import ROOT

    assert load_config(ROOT / "config.yaml").source == "alexandria"


def test_timezone_drives_dates_and_summary(cfg):
    cfg.timezone = "America/New_York"
    _, sh, src, store = _setup()
    run(cfg, src, store, max_jobs=3, now=NOW)
    assert sh.tabs[DIGEST_TAB].grid[0][0].startswith("Run 2026-12-16 23:30 EST")
    first_seen = sh.tabs[JOBS_TAB].grid[1][JOB_COLUMNS.index("First seen")]
    assert first_seen == "2026-12-16"


def test_unknown_timezone_is_rejected(cfg):
    data = cfg.model_dump()
    data["timezone"] = "Mars/Olympus"
    with pytest.raises(ValidationError, match="unknown timezone"):
        Config.model_validate(data)
