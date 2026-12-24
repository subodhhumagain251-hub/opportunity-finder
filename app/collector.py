import html
import requests
from bs4 import BeautifulSoup
from app.database import init_db, insert_opportunity
from app.extractor import extract_opportunity_details

ARBEITNOW_URL = "https://www.arbeitnow.com/api/job-board-api"


def clean_html(raw_html: str) -> str:
    """Convert raw HTML job description into clean plain text."""
    if not raw_html:
        return "Not found"
    unescaped = html.unescape(raw_html)
    soup = BeautifulSoup(unescaped, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    cleaned = " ".join(soup.get_text(separator=" ").split())
    return cleaned or "Not found"


def clean_field(value: str) -> str:
    """Clean short text fields like title, company, or location."""
    if not value:
        return "Not found"
    cleaned = clean_html(str(value))
    return cleaned if cleaned != "Not found" else "Not found"


def select_diverse_jobs(raw_jobs: list[dict], limit: int) -> list[dict]:
    """Pick up to 1 job per company first, then fill remaining slots if needed."""
    if limit <= 0:
        return []

    selected = []
    selected_indices = set()
    seen_companies = set()

    # Pass 1: maximize company diversity
    for idx, job in enumerate(raw_jobs):
        if not job.get("url"):
            continue
        company = (job.get("company_name") or "").strip().lower()
        if company and company in seen_companies:
            continue
        if company:
            seen_companies.add(company)
        selected.append(job)
        selected_indices.add(idx)
        if len(selected) >= limit:
            return selected

    # Pass 2: if fewer than `limit` unique companies exist, fill remaining slots
    for idx, job in enumerate(raw_jobs):
        if idx in selected_indices or not job.get("url"):
            continue
        selected.append(job)
        if len(selected) >= limit:
            break

    return selected


def fetch_arbeitnow_jobs(limit: int = 10) -> list[dict]:
    """Fetch jobs from Arbeitnow's free public API and map them to our schema."""
    headers = {"User-Agent": "OpportunityFinder/1.0 (Hackathon Project)"}
    response = requests.get(ARBEITNOW_URL, headers=headers, timeout=15)
    response.raise_for_status()

    all_raw_jobs = response.json().get("data", [])
    raw_jobs = select_diverse_jobs(all_raw_jobs, limit)
    cleaned_jobs = []

    for job in raw_jobs:
        apply_url = job.get("url")
        if not apply_url:
            continue

        description = clean_html(job.get("description", ""))
        extracted = extract_opportunity_details(description)

        api_skills = ", ".join(job.get("tags") or [])
        skills = (
            extracted["skills"]
            if extracted["skills"] != "Not found"
            else (api_skills or "Not found")
        )

        cleaned_job = {
            "title": job.get("title") or "Not found",
            "company": job.get("company_name") or "Not found",
            "description": description,
            "qualifications": extracted["qualifications"],
            "skills": skills,
            "location": job.get("location") or "Not found",
            "work_mode": (
                extracted["work_mode"]
                if extracted["work_mode"] != "Not found"
                else ("Remote" if job.get("remote") else "Onsite/Hybrid")
            ),
            "salary": extracted["salary"],
            "deadline": extracted["deadline"],
            "apply_url": apply_url,
            "source": "Arbeitnow",
        }
        cleaned_jobs.append(cleaned_job)

    return cleaned_jobs


def collect_and_store(limit: int = 10) -> dict:
    """Fetch jobs and insert them into SQLite, tracking inserted vs duplicate counts."""
    jobs = fetch_arbeitnow_jobs(limit=limit)
    inserted_count = 0
    duplicate_count = 0

    for job in jobs:
        result = insert_opportunity(job)
        if result["inserted"]:
            inserted_count += 1
        else:
            duplicate_count += 1
    return {
        "fetched": len(jobs),
        "inserted": inserted_count,
        "duplicate": duplicate_count,
    }


if __name__ == "__main__":
    init_db()
    print("First run:", collect_and_store(limit=5))
    print("Second run (should be duplicates):", collect_and_store(limit=5))
