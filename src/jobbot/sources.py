"""Job sources. Both speak Hirebase's /v2/jobs/search body; they differ only in transport and billing."""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .normalize import extract_jobs

HIREBASE_PROVIDER = "hirebase"
HIREBASE_CAPABILITY = "jobs/search"
HIREBASE_URL = "https://api.hirebase.org/v2/jobs/search"
MAX_ALEXANDRIA_CALLS = 20


class SourceError(RuntimeError):
    """A failure that retrying will not fix (bad key, no credits, terms not accepted)."""


@dataclass
class SearchRequest:
    name: str
    body: dict[str, Any]


@dataclass
class SearchResult:
    name: str
    jobs: list[dict[str, Any]] = field(default_factory=list)
    title_fallback: bool = False
    credits: float | None = None
    error: str | None = None
    error_status: int | None = None


class JobSource(Protocol):
    label: str
    # Whether the source takes Hirebase's ingested_after/ingested_before (exact "new since last run").
    supports_ingested_window: bool

    def search_many(self, requests: list[SearchRequest]) -> list[SearchResult]: ...


class AlexandriaSource:
    """Hirebase through Firecrawl Alexandria: firecrawl.scrape_alexandria([{provider, capability, options}])."""

    label = "Firecrawl Alexandria (hirebase/jobs/search)"
    supports_ingested_window = False

    def __init__(self, client: Any):
        self.client = client

    @classmethod
    def from_env(cls) -> AlexandriaSource:
        from firecrawl import Firecrawl

        key = os.environ.get("FIRECRAWL_API_KEY")
        if not key:
            raise SourceError("FIRECRAWL_API_KEY is not set")
        return cls(Firecrawl(api_key=key))

    def search_many(self, requests: list[SearchRequest]) -> list[SearchResult]:
        results: list[SearchResult] = []
        for start in range(0, len(requests), MAX_ALEXANDRIA_CALLS):
            batch = requests[start : start + MAX_ALEXANDRIA_CALLS]
            calls = [
                {"provider": HIREBASE_PROVIDER, "capability": HIREBASE_CAPABILITY, "options": r.body} for r in batch
            ]
            response = self.client.scrape_alexandria(calls, request_id=str(uuid.uuid4()))
            items = list(getattr(response, "alexandria", []) or [])
            for req, item in zip(batch, items, strict=False):
                results.append(self._to_result(req.name, item))
            for req in batch[len(items) :]:
                results.append(SearchResult(name=req.name, error="no result returned for this call"))
        return results

    @staticmethod
    def _to_result(name: str, item: Any) -> SearchResult:
        error = getattr(item, "error", None)
        credits = getattr(item, "credits_cost", None)
        if error is not None:
            code = getattr(error, "code", "") or ""
            message = getattr(error, "message", "") or ""
            if code in {"THIRD_PARTY_DATA_TERMS_REQUIRED", "paid_plan_required"}:
                raise SourceError(f"Alexandria refused hirebase/jobs/search: {code}: {message}")
            return SearchResult(
                name=name,
                credits=credits,
                error=f"{code}: {message}".strip(": "),
                error_status=getattr(error, "status", None),
            )
        jobs, fallback = extract_jobs(getattr(item, "data", None))
        return SearchResult(name=name, jobs=jobs, title_fallback=fallback, credits=credits)


class HirebaseDirectSource:
    """Hirebase's own API (x-api-key). Billed by Hirebase per job returned, not in Firecrawl credits."""

    label = "Hirebase API (direct)"
    supports_ingested_window = True

    def __init__(self, http: httpx.Client, api_key: str, retries: int = 2):
        self.http = http
        self.api_key = api_key
        self.retries = retries

    @classmethod
    def from_env(cls) -> HirebaseDirectSource:
        key = os.environ.get("HIREBASE_API_KEY")
        if not key:
            raise SourceError("HIREBASE_API_KEY is not set")
        return cls(httpx.Client(timeout=60), key)

    def search_many(self, requests: list[SearchRequest]) -> list[SearchResult]:
        return [self._search(r) for r in requests]

    def _search(self, req: SearchRequest) -> SearchResult:
        headers = {"x-api-key": self.api_key, "Content-Type": "application/json"}
        for attempt in range(self.retries + 1):
            resp = self.http.post(HIREBASE_URL, json=req.body, headers=headers)
            if resp.status_code == 429 and resp.headers.get("X-Billing-Code"):
                raise SourceError(f"Hirebase billing limit: {resp.text[:300]}")
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.retries:
                time.sleep(min(float(resp.headers.get("Retry-After", 2 * (attempt + 1))), 30))
                continue
            if resp.status_code == 401:
                raise SourceError("Hirebase rejected HIREBASE_API_KEY (401)")
            if resp.status_code >= 400:
                return SearchResult(name=req.name, error=resp.text[:500], error_status=resp.status_code)
            jobs, fallback = extract_jobs(resp.json())
            return SearchResult(name=req.name, jobs=jobs, title_fallback=fallback)
        return SearchResult(name=req.name, error="retries exhausted")


def build_source(kind: str) -> JobSource:
    if kind == "alexandria":
        return AlexandriaSource.from_env()
    if kind == "hirebase":
        return HirebaseDirectSource.from_env()
    raise ValueError(f"unknown source {kind!r}")
