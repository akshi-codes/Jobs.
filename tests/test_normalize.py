from conftest import load_fixture

from jobbot.normalize import extract_jobs, format_salary, html_to_text, job_key, normalize_job


def test_normalize_fixture_job():
    raw = load_fixture("india_search_response.json")["jobs"][0]
    job = normalize_job(raw, "india-java-fullstack")
    assert job.key == "md5:aaa111"
    assert job.title == "Java Backend Developer"
    assert job.company == "Acme Payments"
    assert job.yoe_min == 1 and job.yoe_max == 3
    assert job.salary == "1,200,000-1,800,000 INR/yearly"
    assert "<" not in job.description and "REST APIs" in job.description
    assert job.location_label() == "Bengaluru, Karnataka, India"
    assert str(job.date_posted) == "2026-12-17"
    assert job.queries == ["india-java-fullstack"]


def test_missing_salary_and_yoe():
    raw = load_fixture("india_search_response.json")["jobs"][2]
    job = normalize_job(raw, "q")
    assert job.salary is None
    assert job.yoe_min is None


def test_job_key_fallbacks():
    assert job_key({"_id": "x1"}) == "id:x1"
    key = job_key({"company_name": "Acme", "job_title": "Dev", "locations": [{"city": "Pune"}]})
    assert key == "x:acme|dev|pune"


def test_format_salary_variants():
    assert format_salary({"min": 50, "max": 50, "currency": "USD", "period": "hour"}) == "50 USD/hourly"
    assert format_salary({"min": None, "max": None}) is None
    assert format_salary(None) is None


def test_extract_jobs_shapes():
    body = load_fixture("remote_search_response.json")
    jobs, fallback = extract_jobs(body)
    assert len(jobs) == 4 and fallback is False
    assert extract_jobs({"data": body})[0] == jobs
    assert extract_jobs(body["jobs"])[0] == jobs
    assert extract_jobs({"jobs": [], "title_fallback": {"job_titles": ["dev"]}}) == ([], True)
    assert extract_jobs(None) == ([], False)


def test_html_to_text():
    assert html_to_text("<p>A &amp; B</p>\n<ul><li>C</li></ul>") == "A & B C"
