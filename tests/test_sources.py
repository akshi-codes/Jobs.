import json

import httpx
import pytest
from conftest import FakeFirecrawl, load_fixture
from firecrawl.v2.types import AlexandriaScrapeData

from jobbot.sources import (
    HIREBASE_URL,
    AlexandriaSource,
    HirebaseDirectSource,
    SearchRequest,
    SourceError,
)


def test_alexandria_sends_hirebase_call_and_reads_jobs():
    fake = FakeFirecrawl()
    src = AlexandriaSource(fake)
    body = {"job_titles": ["java developer"], "geo_locations": [{"country": "India"}], "limit": 3}
    [res] = src.search_many([SearchRequest("india", body)])
    [[call]] = fake.calls
    assert call == {"provider": "hirebase", "capability": "jobs/search", "options": body}
    assert len(res.jobs) == 3 and res.credits == 6 and res.error is None


def test_alexandria_batches_up_to_20_calls():
    fake = FakeFirecrawl()
    reqs = [SearchRequest(f"q{i}", {"job_titles": ["dev"], "limit": 1}) for i in range(25)]
    results = AlexandriaSource(fake).search_many(reqs)
    assert [len(c) for c in fake.calls] == [20, 5]
    assert [r.name for r in results] == [f"q{i}" for i in range(25)]


def test_alexandria_terms_error_is_fatal():
    class TermsClient:
        def scrape_alexandria(self, calls, **kw):
            return AlexandriaScrapeData(
                alexandria=[{"error": {"code": "THIRD_PARTY_DATA_TERMS_REQUIRED", "message": "accept terms"}}]
            )

    with pytest.raises(SourceError, match="THIRD_PARTY_DATA_TERMS_REQUIRED"):
        AlexandriaSource(TermsClient()).search_many([SearchRequest("q", {})])


def test_alexandria_item_error_is_reported():
    fake = FakeFirecrawl()
    [res] = AlexandriaSource(fake).search_many([SearchRequest("q", {"include_yoe": "true"})])
    assert res.error_status == 400 and res.jobs == []
    assert res.error.startswith("invalid_option: jobs/search does not take include_yoe.")


def _direct(handler):
    return HirebaseDirectSource(httpx.Client(transport=httpx.MockTransport(handler)), "hb_test", retries=1)


def test_direct_hirebase_posts_body_with_key():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers["x-api-key"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=load_fixture("remote_search_response.json"))

    [res] = _direct(handler).search_many([SearchRequest("remote", {"location_types": ["Remote"], "limit": 4})])
    assert seen == {"url": HIREBASE_URL, "key": "hb_test", "body": {"location_types": ["Remote"], "limit": 4}}
    assert len(res.jobs) == 4 and res.credits is None


def test_direct_hirebase_422_is_reported_not_raised():
    [res] = _direct(lambda r: httpx.Response(422, text="unknown field")).search_many([SearchRequest("q", {})])
    assert res.error_status == 422


def test_direct_hirebase_billing_429_is_fatal():
    def handler(request):
        return httpx.Response(429, headers={"X-Billing-Code": "insufficient_balance"}, text="top up")

    with pytest.raises(SourceError, match="billing"):
        _direct(handler).search_many([SearchRequest("q", {})])


def test_direct_hirebase_retries_5xx(monkeypatch):
    monkeypatch.setattr("jobbot.sources.time.sleep", lambda s: None)
    responses = iter([httpx.Response(503), httpx.Response(200, json={"jobs": []})])
    [res] = _direct(lambda r: next(responses)).search_many([SearchRequest("q", {})])
    assert res.error is None and res.jobs == []
