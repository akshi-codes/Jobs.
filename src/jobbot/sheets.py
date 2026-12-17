"""Google Sheet output and the hidden run-state tab.

Tabs:
  Jobs           every kept job, one row per job, appended over time. The Notes column is never written.
  Latest digest  rewritten each run: this run's new matches, best fit first.
  _state         hidden. A1:B1 = last_window_end; row 2 header; rows 3+ = every job key fetched recently.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from .models import ScoredJob

JOBS_TAB = "Jobs"
DIGEST_TAB = "Latest digest"
STATE_TAB = "_state"

JOB_COLUMNS = [
    "Key",
    "First seen",
    "Fit score",
    "Verdict",
    "Experience",
    "Title",
    "Company",
    "Location",
    "Work mode",
    "Salary",
    "Posted",
    "Reasons",
    "Skills matched",
    "Gaps",
    "Apply",
    "Query",
    "Last seen",
    "Notes",
]
LAST_SEEN_COL = JOB_COLUMNS.index("Last seen") + 1
DIGEST_COLUMNS = JOB_COLUMNS[:-1]
SEEN_RETENTION_DAYS = 30


class SetupError(RuntimeError):
    """Missing or wrong Google Sheet settings."""


def _col_letter(n: int) -> str:
    letters = ""
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def safe_cell(value: Any) -> Any:
    """Stop scraped text from being run as a formula when written with USER_ENTERED."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def hyperlink(url: str | None, label: str = "Apply") -> str:
    if not url or not url.startswith(("http://", "https://")):
        return ""
    return f'=HYPERLINK("{url.replace(chr(34), "%22")}","{label}")'


def job_row(s: ScoredJob, today: date) -> list[Any]:
    j, ev = s.job, s.evaluation
    exp = ev.experience_fit + (f" ({ev.experience_note})" if ev.experience_note else "")
    cells = [
        j.key,
        today.isoformat(),
        s.score,
        s.verdict,
        exp,
        j.title,
        j.company,
        j.location_label(),
        j.location_type or "",
        j.salary or "",
        j.date_posted.isoformat() if j.date_posted else "",
        "; ".join(s.reasons),
        ", ".join(s.matched_skills),
        ", ".join(s.gaps),
        None,
        ", ".join(j.queries),
        today.isoformat(),
        "",
    ]
    cells = [safe_cell(c) for c in cells]
    cells[JOB_COLUMNS.index("Apply")] = hyperlink(j.apply_link)
    return cells


@dataclass
class State:
    last_window_end: datetime | None = None
    seen: dict[str, tuple[str, str]] = field(default_factory=dict)  # key -> (first_seen, kept Y/N)

    def prune(self, today: date) -> None:
        cutoff = (today - timedelta(days=SEEN_RETENTION_DAYS)).isoformat()
        self.seen = {k: v for k, v in self.seen.items() if v[0] >= cutoff}


class SheetStore:
    def __init__(self, spreadsheet: Any):
        self.sh = spreadsheet
        self._tabs: dict[str, Any] = {}

    @classmethod
    def from_env(cls) -> SheetStore:
        import gspread

        sheet_id = os.environ.get("GOOGLE_SHEET_ID")
        if not sheet_id:
            raise SetupError("GOOGLE_SHEET_ID is not set")
        raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
        try:
            info = json.loads(raw) if raw else json.loads(Path(path).read_text()) if path else None
        except (ValueError, OSError) as exc:
            raise SetupError(f"could not read the service account JSON: {exc}") from exc
        if not info:
            raise SetupError("Set GOOGLE_SERVICE_ACCOUNT_JSON (or GOOGLE_SERVICE_ACCOUNT_FILE locally)")
        gc = gspread.service_account_from_dict(info)
        try:
            return cls(gc.open_by_key(sheet_id))
        except (gspread.SpreadsheetNotFound, gspread.exceptions.APIError) as exc:
            raise SetupError(
                f"cannot open sheet {sheet_id}: {exc}. Share the sheet (Editor) with "
                f"{info.get('client_email', 'the service account email')} and check that the Sheets API is enabled."
            ) from exc

    def _tab(self, title: str, cols: int, header: list[str] | None = None, hidden: bool = False) -> Any:
        if title in self._tabs:
            return self._tabs[title]
        try:
            ws = self.sh.worksheet(title)
        except Exception as exc:  # gspread.WorksheetNotFound
            if type(exc).__name__ != "WorksheetNotFound":
                raise
            ws = self.sh.add_worksheet(title=title, rows=200, cols=cols)
            if header:
                ws.update(values=[header], range_name="A1")
                ws.freeze(rows=1)
            if hidden:
                ws.hide()
        self._tabs[title] = ws
        return ws

    def ensure_tabs(self) -> None:
        jobs = self._tab(JOBS_TAB, len(JOB_COLUMNS), JOB_COLUMNS)
        if not jobs.row_values(1):
            jobs.update(values=[JOB_COLUMNS], range_name="A1")
            jobs.freeze(rows=1)
        self._tab(DIGEST_TAB, len(DIGEST_COLUMNS))
        self._tab(STATE_TAB, 3, hidden=True)

    def load_state(self) -> State:
        rows = self._tab(STATE_TAB, 3, hidden=True).get_all_values()
        state = State()
        if rows and rows[0] and rows[0][0] == "last_window_end" and len(rows[0]) > 1 and rows[0][1]:
            try:
                parsed = datetime.fromisoformat(rows[0][1])
                state.last_window_end = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
            except ValueError:
                state.last_window_end = None
        for row in rows[2:]:
            if row and row[0]:
                first_seen = row[1] if len(row) > 1 else ""
                kept = row[2] if len(row) > 2 else ""
                state.seen[row[0]] = (first_seen, kept)
        return state

    def save_state(self, state: State) -> None:
        ws = self._tab(STATE_TAB, 3, hidden=True)
        end = state.last_window_end.isoformat() if state.last_window_end else ""
        values = [["last_window_end", end, ""], ["key", "first_seen", "kept"]]
        values += [[k, v[0], v[1]] for k, v in sorted(state.seen.items(), key=lambda kv: kv[1][0])]
        ws.clear()
        ws.update(values=values, range_name="A1", value_input_option="RAW")

    def write_jobs(self, new: list[ScoredJob], reseen_keys: list[str], today: date) -> int:
        """Append new jobs; for jobs already in the tab only refresh Last seen. Returns rows appended."""
        ws = self._tab(JOBS_TAB, len(JOB_COLUMNS), JOB_COLUMNS)
        rows_by_key = {k: i + 1 for i, k in enumerate(ws.col_values(1)) if k}
        to_append = [job_row(s, today) for s in new if s.job.key not in rows_by_key]
        updates = [
            {"range": f"{_col_letter(LAST_SEEN_COL)}{rows_by_key[k]}", "values": [[today.isoformat()]]}
            for k in dict.fromkeys(reseen_keys + [s.job.key for s in new])
            if k in rows_by_key
        ]
        if to_append:
            ws.append_rows(to_append, value_input_option="USER_ENTERED", table_range="A1")
        if updates:
            ws.batch_update(updates, value_input_option="RAW")
        return len(to_append)

    def write_digest(self, scored: list[ScoredJob], summary: str, today: date) -> None:
        ws = self._tab(DIGEST_TAB, len(DIGEST_COLUMNS))
        rows = [job_row(s, today)[: len(DIGEST_COLUMNS)] for s in scored]
        values: list[list[Any]] = [[summary], DIGEST_COLUMNS, *rows]
        if not rows:
            values.append(["No new matching jobs this run."])
        ws.clear()
        ws.update(values=values, range_name="A1", value_input_option="USER_ENTERED")
