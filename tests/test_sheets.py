import json
from datetime import UTC, date, datetime

import gspread
import pytest
from conftest import FakeSpreadsheet, load_fixture

from jobbot.filters import evaluate
from jobbot.normalize import normalize_job
from jobbot.scoring import score_job
from jobbot.sheets import (
    DIGEST_TAB,
    JOB_COLUMNS,
    JOBS_TAB,
    STATE_TAB,
    SetupError,
    SheetStore,
    State,
    hyperlink,
    safe_cell,
)

TODAY = date(2026, 12, 17)


def _scored(cfg, md5="aaa111", **overrides):
    raw = next(j for j in load_fixture("india_search_response.json")["jobs"] if j["md5_hash"] == md5)
    raw = {**raw, **overrides}
    job = normalize_job(raw, "india-java-fullstack")
    return score_job(job, evaluate(job, cfg), cfg, TODAY)


def test_ensure_tabs_creates_header_and_hidden_state():
    sh = FakeSpreadsheet()
    store = SheetStore(sh)
    store.ensure_tabs()
    assert sh.tabs[JOBS_TAB].row_values(1) == JOB_COLUMNS
    assert sh.tabs[JOBS_TAB].frozen == 1
    assert sh.tabs[STATE_TAB].hidden is True
    assert sh.tabs[DIGEST_TAB].hidden is False


def test_state_round_trip_and_prune():
    sh = FakeSpreadsheet()
    store = SheetStore(sh)
    end = datetime(2026, 12, 17, 2, 30, tzinfo=UTC)
    state = State(last_window_end=end, seen={"md5:a": ("2026-12-17", "Y"), "md5:old": ("2026-10-01", "N")})
    state.prune(TODAY)
    store.save_state(state)
    loaded = SheetStore(sh).load_state()
    assert loaded.last_window_end == end
    assert loaded.seen == {"md5:a": ("2026-12-17", "Y")}


def test_write_jobs_appends_then_only_touches_last_seen(cfg):
    sh = FakeSpreadsheet()
    store = SheetStore(sh)
    store.ensure_tabs()
    s = _scored(cfg)
    assert store.write_jobs([s], [], TODAY) == 1
    ws = sh.tabs[JOBS_TAB]
    row = ws.grid[1]
    assert row[0] == "md5:aaa111"
    assert row[JOB_COLUMNS.index("Title")] == "Java Backend Developer"
    assert row[JOB_COLUMNS.index("Salary")] == "1,200,000-1,800,000 INR/yearly"
    assert row[JOB_COLUMNS.index("Apply")].startswith('=HYPERLINK("https://jobs.example.com/acme/123"')

    notes_col = JOB_COLUMNS.index("Notes")
    ws.grid[1][notes_col] = "applied?"
    later = date(2026, 12, 19)
    assert SheetStore(sh).write_jobs([], ["md5:aaa111"], later) == 0
    assert len([r for r in ws.grid if any(r)]) == 2
    assert ws.grid[1][JOB_COLUMNS.index("Last seen")] == "2026-12-19"
    assert ws.grid[1][JOB_COLUMNS.index("First seen")] == "2026-12-17"
    assert ws.grid[1][notes_col] == "applied?"


def test_digest_is_rewritten(cfg):
    sh = FakeSpreadsheet()
    store = SheetStore(sh)
    store.ensure_tabs()
    store.write_digest([_scored(cfg)], "Run summary 1", TODAY)
    store.write_digest([], "Run summary 2", TODAY)
    grid = sh.tabs[DIGEST_TAB].grid
    assert grid[0] == ["Run summary 2"]
    assert grid[2] == ["No new matching jobs this run."]
    assert len(grid) == 3


def test_from_env_explains_missing_settings(monkeypatch):
    for var in ("GOOGLE_SHEET_ID", "GOOGLE_SERVICE_ACCOUNT_JSON", "GOOGLE_SERVICE_ACCOUNT_FILE"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(SetupError, match="GOOGLE_SHEET_ID"):
        SheetStore.from_env()
    monkeypatch.setenv("GOOGLE_SHEET_ID", "sheet123")
    with pytest.raises(SetupError, match="GOOGLE_SERVICE_ACCOUNT_JSON"):
        SheetStore.from_env()
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", "{not json")
    with pytest.raises(SetupError, match="could not read"):
        SheetStore.from_env()


def test_from_env_hints_to_share_sheet(monkeypatch):
    class Client:
        def open_by_key(self, key):
            raise gspread.SpreadsheetNotFound("not found")

    monkeypatch.setattr(gspread, "service_account_from_dict", lambda info: Client())
    monkeypatch.setenv("GOOGLE_SHEET_ID", "sheet123")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", json.dumps({"client_email": "bot@proj.iam.gserviceaccount.com"}))
    with pytest.raises(SetupError, match="Share the sheet .* bot@proj.iam.gserviceaccount.com"):
        SheetStore.from_env()


def test_scraped_text_cannot_become_a_formula(cfg):
    s = _scored(cfg, job_title='=IMPORTXML("http://evil")')
    sh = FakeSpreadsheet()
    store = SheetStore(sh)
    store.ensure_tabs()
    store.write_jobs([s], [], TODAY)
    assert sh.tabs[JOBS_TAB].grid[1][JOB_COLUMNS.index("Title")].startswith("'=")
    assert safe_cell("-5") == "'-5" and safe_cell(5) == 5
    assert hyperlink("javascript:alert(1)") == ""
    assert hyperlink('https://x.com/a"b') == '=HYPERLINK("https://x.com/a%22b","Apply")'
