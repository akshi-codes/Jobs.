import pytest
from conftest import load_fixture

from jobbot.filters import evaluate, restricted_elsewhere, yoe_from_text
from jobbot.normalize import normalize_job


def _jobs(name):
    return {j["md5_hash"]: normalize_job(j, "q") for j in load_fixture(name)["jobs"]}


@pytest.fixture
def jobs():
    return {**_jobs("india_search_response.json"), **_jobs("remote_search_response.json")}


@pytest.mark.parametrize(
    "md5, keep, fit, reason_part",
    [
        ("aaa111", True, "Match", None),
        ("bbb222", False, None, "title has 'senior'"),
        ("ccc333", True, "Match", None),
        ("fff666", False, None, "experience: asks 3-5 yrs"),
        ("ggg777", True, "Stretch", None),
        ("ddd444", False, None, "restricted to another country"),
        ("eee555", True, "Match", None),
        ("hhh888", False, None, "not in India and not remote"),
    ],
)
def test_fixture_jobs(jobs, cfg, md5, keep, fit, reason_part):
    ev = evaluate(jobs[md5], cfg)
    assert ev.keep is keep, ev.reject_reason
    if keep:
        assert ev.experience_fit == fit
    else:
        assert reason_part in ev.reject_reason


def test_location_keys(jobs, cfg):
    assert evaluate(jobs["aaa111"], cfg).location_points_key == "preferred_city"
    assert evaluate(jobs["ccc333"], cfg).location_note == "Hyderabad (In-Person)"
    assert evaluate(jobs["ggg777"], cfg).location_points_key == "in_country"
    assert evaluate(jobs["eee555"], cfg).location_points_key == "remote_worldwide"


def test_remote_with_foreign_country_but_no_restriction_is_flagged(jobs, cfg):
    job = jobs["ddd444"]
    job.description = "Remote role, async team."
    ev = evaluate(job, cfg)
    assert ev.keep and ev.location_points_key == "remote_unclear"
    assert "check eligibility" in ev.location_note


def test_remote_listing_india_is_kept(jobs, cfg):
    job = jobs["ddd444"]
    job.locations[0].country = "India"
    assert evaluate(job, cfg).location_points_key == "remote_in_country"


def test_unknown_yoe_uses_level(jobs, cfg):
    job = jobs["ccc333"]
    job.description = "Nice team."
    job.experience_level = "Mid-Level"
    ev = evaluate(job, cfg)
    assert ev.experience_fit == "Stretch"
    job.experience_level = None
    assert evaluate(job, cfg).experience_fit == "Unknown"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("We need 2-4 years of experience in Java", 2),
        ("Minimum 3+ years experience", 3),
        ("1 to 2 yrs of exp", 1),
        ("Founded 10 years ago, we build software", None),
        ("No experience mentioned", None),
    ],
)
def test_yoe_from_text(text, expected):
    assert yoe_from_text(text) == expected


def test_non_full_time_and_agency_rejected(jobs, cfg):
    job = jobs["aaa111"]
    job.job_type = "Contract / Temporary"
    assert "job type" in evaluate(job, cfg).reject_reason
    job.job_type = "Full Time"
    job.recruiter_agency = True
    assert evaluate(job, cfg).reject_reason == "recruiting agency"


def test_other_country_users_get_their_own_labels(jobs, cfg):
    cfg.locations.country = "Germany"
    cfg.locations.preferred_cities = ["Berlin"]
    berlin = jobs["hhh888"]
    ev = evaluate(berlin, cfg)
    assert ev.keep and ev.location_points_key == "preferred_city" and ev.location_note == "Berlin (In-Person)"
    assert evaluate(jobs["aaa111"], cfg).reject_reason == "location: not in Germany and not remote"


@pytest.mark.parametrize(
    "text, country, restricted",
    [
        ("Remote (US only).", "India", True),
        ("Remote (US only).", "United States", False),
        ("Must be authorized to work in the United States.", "United States", False),
        ("You must reside in Germany.", "Germany", False),
        ("You must reside in Germany.", "India", True),
        ("Must be based in India.", "India", False),
        ("Must be based in India.", "Canada", True),
        ("Work EST hours.", "India", True),
        ("Async team across time zones; we trust you.", "India", False),
    ],
)
def test_remote_restrictions_respect_your_country(text, country, restricted):
    assert restricted_elsewhere(text, country) is restricted
