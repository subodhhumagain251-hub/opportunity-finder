import pytest
import requests
from fastapi.testclient import TestClient

from app import database, main as main_module
from app.collector import clean_html
from app.extractor import extract_with_fallback
from app.matcher import score_opportunity


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Run every test against an isolated temporary SQLite database."""
    test_db = tmp_path / "test_opportunity_finder.db"
    monkeypatch.setattr(database, "DB_PATH", test_db)
    database.init_db()
    with main_module._rate_lock:
        main_module._rate_buckets.clear()
    return TestClient(main_module.app)


def sample_job(**overrides):
    base = {
        "title": "Junior Python Developer",
        "company": "Acme Labs",
        "description": "Build FastAPI services with SQL and Docker.",
        "qualifications": "BSc in CS or equivalent",
        "skills": "Python, FastAPI, SQL",
        "location": "Berlin",
        "work_mode": "Remote",
        "salary": "Not found",
        "deadline": "Not found",
        "apply_url": "https://example.com/jobs/python-1",
        "source": "Arbeitnow",
    }
    base.update(overrides)
    return base


def test_health_and_security_headers(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"


def test_clean_html_strips_tags_entities_and_scripts():
    assert clean_html("") == "Not found"
    raw = "<p>Hello&nbsp;<b>World</b></p><script>alert(1)</script>"
    assert clean_html(raw) == "Hello World"
    double_escaped = "&lt;p&gt;Nested &amp;amp; clean&lt;/p&gt;"
    assert clean_html(double_escaped) == "Nested & clean"


def test_extract_with_fallback_valid_and_missing():
    desc = (
        "Junior Python Developer (Remote). "
        "Stack: FastAPI, SQL, Docker. "
        "Compensation: \u20ac45,000 - \u20ac55,000 per year. "
        "Apply by March 31, 2026."
    )
    res = extract_with_fallback(desc)
    assert res["skills"] == "Python, FastAPI, SQL, Docker"
    assert res["salary"] == "\u20ac45,000 - \u20ac55,000 per year"
    assert res["deadline"] == "March 31, 2026"
    assert res["work_mode"] == "Remote"
    assert res["qualifications"] == "Not found"

    empty = extract_with_fallback("")
    assert empty["skills"] == "Not found"
    assert empty["salary"] == "Not found"
    assert empty["deadline"] == "Not found"
    assert empty["work_mode"] == "Not found"


def test_score_opportunity_boundaries_and_missing():
    # C must not falsely match React or C++
    res = score_opportunity({"skills": "React, C++, Python"}, "C, Python")
    assert res["match_score"] == 33
    assert res["matched_skills"] == ["Python"]
    assert res["missing_skills"] == ["React", "C++"]

    # Missing job skills -> None (no fake score)
    no_job_skills = score_opportunity({"skills": "Not found"}, "Python")
    assert no_job_skills["match_score"] is None

    # Missing user skills -> None
    no_user_skills = score_opportunity({"skills": "Python, SQL"}, "")
    assert no_user_skills["match_score"] is None
    assert no_user_skills["missing_skills"] == ["Python", "SQL"]


def test_db_duplicate_prevention(client):
    first = database.insert_opportunity(sample_job())
    second = database.insert_opportunity(sample_job())
    assert first["inserted"] is True
    assert second["inserted"] is False
    assert second["reason"] == "duplicate"
    assert len(database.get_all_opportunities()) == 1


def test_filters_ranking_and_bookmarks(client):
    j1 = database.insert_opportunity(sample_job())["id"]
    j2 = database.insert_opportunity(
        sample_job(
            title="Frontend Engineer",
            company="UI Studio",
            skills="TypeScript, React",
            location="Munich",
            work_mode="Onsite/Hybrid",
            apply_url="https://example.com/jobs/fe-2",
        )
    )["id"]

    # Bookmark job 1 and filter saved_only
    save_res = client.post(f"/api/opportunities/{j1}/save")
    assert save_res.status_code == 200
    assert save_res.json()["is_saved"] is True

    saved = client.get("/api/opportunities?saved_only=true").json()
    assert saved["count"] == 1
    assert saved["opportunities"][0]["id"] == j1

    # Filter by work mode & location
    remote = client.get("/api/opportunities?work_mode=remote&location=berlin").json()
    assert remote["count"] == 1
    assert remote["opportunities"][0]["id"] == j1

    # Ranked by deterministic match score
    ranked = client.get("/api/opportunities?user_skills=Python,SQL").json()
    assert ranked["opportunities"][0]["id"] == j1
    assert ranked["opportunities"][0]["match_score"] == 67
    assert ranked["opportunities"][1]["id"] == j2
    assert ranked["opportunities"][1]["match_score"] == 0


def test_invalid_inputs_and_404s(client):
    assert client.get("/api/opportunities/999").status_code == 404
    assert client.post("/api/opportunities/999/save").status_code == 404
    assert client.post("/api/collect?limit=100").status_code == 422

    blank_email = client.post(
        "/api/generate-email",
        json={
            "opportunity_id": 1,
            "applicant_name": "   ",
            "applicant_skills": "Python",
            "applicant_background": "CS student",
        },
    )
    assert blank_email.status_code == 422

    missing_job_email = client.post(
        "/api/generate-email",
        json={
            "opportunity_id": 999,
            "applicant_name": "Alex",
            "applicant_skills": "Python",
            "applicant_background": "CS student",
        },
    )
    assert missing_job_email.status_code == 404


def test_generate_email_contract(client, monkeypatch):
    job_id = database.insert_opportunity(sample_job())["id"]
    monkeypatch.setattr(
        main_module,
        "generate_application_email",
        lambda job, name, skills, background: {
            "subject": f"Application for {job['title']}",
            "body": f"Hi, I am {name} ({skills}).",
        },
    )
    res = client.post(
        "/api/generate-email",
        json={
            "opportunity_id": job_id,
            "applicant_name": "  Alex  ",
            "applicant_skills": " Python ",
            "applicant_background": " CS student ",
        },
    )
    assert res.status_code == 200
    assert res.json()["subject"] == "Application for Junior Python Developer"
    assert "Alex" in res.json()["body"]


def test_collect_rate_limit_and_safe_upstream_error(client, monkeypatch):
    monkeypatch.setattr(
        main_module,
        "collect_and_store",
        lambda limit=10: {"fetched": 1, "inserted": 1, "duplicate": 0},
    )
    for _ in range(5):
        assert client.post("/api/collect?limit=1").status_code == 200
    limited = client.post("/api/collect?limit=1")
    assert limited.status_code == 429
    assert "retry-after" in limited.headers

    # Reset limiter and verify upstream errors never leak internal messages
    with main_module._rate_lock:
        main_module._rate_buckets.clear()

    def boom(limit=10):
        raise requests.RequestException("internal-secret-token")

    monkeypatch.setattr(main_module, "collect_and_store", boom)
    err = client.post("/api/collect?limit=1")
    assert err.status_code == 502
    assert "internal-secret-token" not in err.text
