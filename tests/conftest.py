from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import gspread
import pytest
from firecrawl.v2.types import AlexandriaScrapeData

from jobbot.config import load_config
from jobbot.sources import AlexandriaSource

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 17, 4, 30, tzinfo=UTC)  # 10:00 IST


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


@pytest.fixture
def cfg():
    return load_config(ROOT / "config.yaml")


# Options Alexandria's hirebase/jobs/search accepted on 2026-12-17, copied from its invalid_option error.
ALEXANDRIA_JOB_SEARCH_OPTIONS = frozenset(
    "job_titles, keywords, company_keywords, company_name, company_domain, company_slug, location_types, "
    "geo_locations, geofilter_params, experience, experience_levels, yoe, job_types, job_category, company_sizes, "
    "funding_types, industry, sub_industry, salary, currency, days_ago, date_posted_from, date_posted_to, "
    "technology_slugs, visa, hide_recruiting_agencies, sort_by, page, limit".split(", ")
)


class FakeFirecrawl:
    """Stands in for firecrawl.Firecrawl.scrape_alexandria; returns recorded Hirebase responses.

    Like the real service, it refuses options outside ALEXANDRIA_JOB_SEARCH_OPTIONS (unless strict=False).
    """

    def __init__(self, error_for: set[str] | None = None, strict: bool = True, extra_rejected: frozenset = frozenset()):
        self.calls: list[list[dict[str, Any]]] = []
        self.error_for = error_for or set()
        self.strict = strict
        self.extra_rejected = extra_rejected

    def _response_for(self, options: dict[str, Any]) -> dict[str, Any]:
        bad = [
            k for k in options if (self.strict and k not in ALEXANDRIA_JOB_SEARCH_OPTIONS) or k in self.extra_rejected
        ]
        if bad:
            valid = ", ".join(sorted(ALEXANDRIA_JOB_SEARCH_OPTIONS))
            return {
                "provider": "hirebase",
                "capability": "jobs/search",
                "error": {
                    "code": "invalid_option",
                    "message": f"jobs/search does not take {bad[0]}. Valid options: {valid}.",
                    "status": 400,
                },
            }
        if "Remote" in (options.get("location_types") or []):
            body = load_fixture("remote_search_response.json")
        else:
            body = load_fixture("india_search_response.json")
        if "python developer" in options.get("job_titles", []) and options.get("geo_locations"):
            body = {"jobs": [], "total_count": 0}
        if any(t in self.error_for for t in options.get("job_titles", [])):
            return {"error": {"code": "UPSTREAM_ERROR", "message": "boom", "status": 502}}
        body["jobs"] = body["jobs"][: options.get("limit", 10)]
        return {
            "provider": "hirebase",
            "capability": "jobs/search",
            "creditsCost": 2 * len(body["jobs"]),
            "data": body,
        }

    def scrape_alexandria(self, calls, *, request_id=None, timeout=None, integration=None):
        self.calls.append(calls)
        items = [self._response_for(c["options"]) for c in calls]
        return AlexandriaScrapeData(
            alexandria=items,
            creditsCost=sum(i.get("creditsCost", 0) for i in items),
            request_id=request_id,
        )


class WindowSource(AlexandriaSource):
    """A source that, like direct Hirebase, takes ingested_after/ingested_before."""

    label = "fake source with ingested window"
    supports_ingested_window = True


class FakeWorksheet:
    def __init__(self, title: str):
        self.title = title
        self.grid: list[list[Any]] = []
        self.hidden = False
        self.frozen = 0

    def _ensure(self, row: int, col: int) -> None:
        while len(self.grid) < row:
            self.grid.append([])
        r = self.grid[row - 1]
        while len(r) < col:
            r.append("")

    def _set(self, row: int, col: int, value: Any) -> None:
        self._ensure(row, col)
        self.grid[row - 1][col - 1] = value

    @staticmethod
    def _parse(a1: str) -> tuple[int, int]:
        letters = "".join(c for c in a1 if c.isalpha())
        digits = "".join(c for c in a1 if c.isdigit())
        col = 0
        for ch in letters:
            col = col * 26 + ord(ch.upper()) - 64
        return int(digits), col

    def update(self, values=None, range_name=None, value_input_option=None):
        row, col = self._parse(range_name or "A1")
        for i, line in enumerate(values):
            for j, v in enumerate(line):
                self._set(row + i, col + j, v)

    def append_rows(self, values, value_input_option=None, table_range=None):
        last = max((i + 1 for i, r in enumerate(self.grid) if any(c != "" for c in r)), default=0)
        for i, line in enumerate(values):
            for j, v in enumerate(line):
                self._set(last + 1 + i, j + 1, v)

    def batch_update(self, data, value_input_option=None):
        for item in data:
            self.update(item["values"], item["range"])

    def col_values(self, col: int) -> list[Any]:
        out = [r[col - 1] if len(r) >= col else "" for r in self.grid]
        while out and out[-1] == "":
            out.pop()
        return out

    def row_values(self, row: int) -> list[Any]:
        if row > len(self.grid):
            return []
        r = list(self.grid[row - 1])
        while r and r[-1] == "":
            r.pop()
        return r

    def get_all_values(self) -> list[list[Any]]:
        return [[str(c) for c in r] for r in self.grid]

    def clear(self) -> None:
        self.grid = []

    def hide(self) -> None:
        self.hidden = True

    def freeze(self, rows=None, cols=None) -> None:
        self.frozen = rows or 0


class FakeSpreadsheet:
    title = "Job search"

    def __init__(self):
        self.tabs: dict[str, FakeWorksheet] = {}

    def worksheet(self, title: str) -> FakeWorksheet:
        if title not in self.tabs:
            raise gspread.WorksheetNotFound(title)
        return self.tabs[title]

    def add_worksheet(self, title: str, rows: int, cols: int) -> FakeWorksheet:
        ws = FakeWorksheet(title)
        self.tabs[title] = ws
        return ws
