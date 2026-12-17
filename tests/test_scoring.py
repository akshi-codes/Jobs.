from datetime import date

from conftest import load_fixture

from jobbot.filters import evaluate
from jobbot.normalize import normalize_job
from jobbot.scoring import match_skills, score_job, verdict_for

TODAY = date(2026, 12, 17)


def _scored(md5, cfg, mutate=None):
    raws = load_fixture("india_search_response.json")["jobs"] + load_fixture("remote_search_response.json")["jobs"]
    raw = next(r for r in raws if r["md5_hash"] == md5)
    if mutate:
        mutate(raw)
    job = normalize_job(raw, "q")
    return score_job(job, evaluate(job, cfg), cfg, TODAY)


def test_strong_java_match(cfg):
    s = _scored("aaa111", cfg)
    assert s.score >= 70 and s.verdict == "Strong"
    assert {"java", "spring boot", "rest", "mysql", "aws"} <= set(s.matched_skills)
    assert "Kubernetes" in s.gaps
    text = "; ".join(s.reasons)
    assert "skills: spring boot, java" in text
    assert "match: asks 1-3 yrs" in text
    assert "Bengaluru (Hybrid)" in text
    assert "posted today" in text


def test_ranking_order(cfg):
    acme = _scored("aaa111", cfg)
    stretch = _scored("ggg777", cfg)
    assert acme.score > stretch.score
    assert "stretch: asks 2.5+ yrs" in "; ".join(stretch.reasons)


def test_salary_does_not_change_score(cfg):
    with_salary = _scored("aaa111", cfg)
    without = _scored("aaa111", cfg, mutate=lambda r: r.update(salary_range=None))
    assert with_salary.score == without.score


def test_ambiguous_words_not_matched_from_description(cfg):
    job = normalize_job({"job_title": "Developer", "description": "Please rest assured. React to change quickly."}, "q")
    matched = match_skills(job, cfg.scoring.skills)
    assert "rest" not in matched and "react" not in matched


def test_javascript_does_not_count_as_java(cfg):
    job = normalize_job({"job_title": "Frontend dev", "skills": ["JavaScript"]}, "q")
    matched = match_skills(job, cfg.scoring.skills)
    assert "javascript" in matched and "java" not in matched


def test_verdicts():
    assert verdict_for(85) == "Strong"
    assert verdict_for(55) == "Good"
    assert verdict_for(20) == "Weak"
