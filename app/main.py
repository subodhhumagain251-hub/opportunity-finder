from collections import defaultdict, deque
from pathlib import Path
from threading import Lock
import time
from typing import List, Optional, Union

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.collector import collect_and_store
from app.database import (
    get_all_opportunities,
    get_opportunity_by_id,
    init_db,
    toggle_saved_opportunity,
)
from app.email_assistant import generate_application_email
from app.matcher import score_opportunity

app = FastAPI(title="OpportunityFinder API")
APP_DIR = Path(__file__).resolve().parent
INDEX_HTML = APP_DIR / "static" / "index.html"

init_db()

_RATE_LIMIT_LOCK = Lock()
_RATE_LIMIT_BUCKETS = defaultdict(deque)


def check_rate_limit(
    request: Request,
    scope: str,
    max_requests: int = 15,
    window_seconds: int = 60,
) -> None:
    client_ip = request.client.host if request.client else "unknown"
    key = (scope, client_ip)
    now = time.monotonic()
    cutoff = now - window_seconds

    with _RATE_LIMIT_LOCK:
        bucket = _RATE_LIMIT_BUCKETS[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= max_requests:
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please wait a moment and try again.",
            )
        bucket.append(now)


class EmailRequest(BaseModel):
    model_config = {"extra": "ignore"}

    opportunity_id: Optional[int] = Field(default=None, ge=1)
    applicant_name: Optional[str] = Field(default=None, max_length=120)
    applicant_skills: Optional[str] = Field(default=None, max_length=1500)
    applicant_background: Optional[str] = Field(default=None, max_length=15000)

    company: Optional[str] = Field(default=None, max_length=200)
    role: Optional[str] = Field(default=None, max_length=200)
    title: Optional[str] = Field(default=None, max_length=200)
    location: Optional[str] = Field(default=None, max_length=200)
    job_type: Optional[str] = Field(default=None, max_length=100)
    level: Optional[str] = Field(default=None, max_length=100)
    description: Optional[str] = Field(default=None, max_length=8000)
    requirements: Optional[Union[List[str], str]] = None
    responsibilities: Optional[Union[List[str], str]] = None
    contact_email: Optional[str] = Field(default=None, max_length=200)
    apply_url: Optional[str] = Field(default=None, max_length=500)

    tone: Optional[str] = Field(default="Direct and confident", max_length=120)
    length: Optional[str] = Field(default="standard", max_length=40)
    min_words: Optional[int] = Field(default=None, ge=40, le=600)
    max_words: Optional[int] = Field(default=None, ge=60, le=800)

    cv_text: Optional[str] = Field(default=None, max_length=15000)
    resume: Optional[str] = Field(default=None, max_length=15000)
    sender_name: Optional[str] = Field(default=None, max_length=120)
    sender_email: Optional[str] = Field(default=None, max_length=200)
    portfolio: Optional[str] = Field(default=None, max_length=300)


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "OpportunityFinder"}


@app.get("/")
def serve_dashboard():
    if not INDEX_HTML.is_file():
        raise HTTPException(
            status_code=500,
            detail=f"Frontend file not found at {INDEX_HTML}",
        )
    return FileResponse(INDEX_HTML)


@app.get("/api/opportunities")
def list_opportunities(
    q: str = Query(default="", max_length=120, description="Search keyword"),
    location: str = Query(default="", max_length=120, description="Location filter"),
    work_mode: str = Query(default="", max_length=40, description="Work mode filter"),
    skill: str = Query(default="", max_length=80, description="Skill filter"),
    saved_only: bool = Query(default=False, description="Only bookmarked jobs"),
    user_skills: str = Query(default="", max_length=600, description="Comma-separated user skills"),
):
    opportunities = get_all_opportunities()
    results = []

    q_term = q.strip().lower()
    loc_term = location.strip().lower()
    mode_parts = [p.strip() for p in work_mode.strip().lower().split("/") if p.strip()]
    skill_term = skill.strip().lower()

    for opp in opportunities:
        if saved_only and not opp.get("is_saved"):
            continue
        if q_term and not (
            q_term in (opp.get("title") or "").lower()
            or q_term in (opp.get("company") or "").lower()
            or q_term in (opp.get("skills") or "").lower()
            or q_term in (opp.get("location") or "").lower()
            or q_term in (opp.get("description") or "").lower()
        ):
            continue
        if loc_term and loc_term not in (opp.get("location") or "").lower():
            continue
        if mode_parts:
            opp_mode = (opp.get("work_mode") or "").lower()
            if not any(part in opp_mode for part in mode_parts):
                continue
        if skill_term and not (
            skill_term in (opp.get("skills") or "").lower()
            or skill_term in (opp.get("description") or "").lower()
        ):
            continue

        match_info = score_opportunity(opp, user_skills)
        results.append({**opp, "is_saved": bool(opp.get("is_saved")), **match_info})

    if user_skills.strip():
        results.sort(
            key=lambda item: (
                item["match_score"] is None,
                -(item["match_score"] or 0),
                -item["id"],
            )
        )

    return {"count": len(results), "opportunities": results}


@app.get("/api/opportunities/{opp_id}")
def get_opportunity(opp_id: int):
    job = get_opportunity_by_id(opp_id)
    if not job:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return {**job, "is_saved": bool(job.get("is_saved"))}


@app.post("/api/opportunities/{opp_id}/save")
def toggle_bookmark(opp_id: int):
    updated = toggle_saved_opportunity(opp_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return {"id": updated["id"], "is_saved": bool(updated["is_saved"])}


@app.post("/api/collect")
def trigger_collection(limit: int = Query(default=10, ge=1, le=25)):
    return collect_and_store(limit=limit)


@app.post("/api/generate-email")
def create_email_draft(request: Request, req: EmailRequest):
    check_rate_limit(request, scope="email", max_requests=15, window_seconds=60)

    if req.opportunity_id is not None:
        job = get_opportunity_by_id(req.opportunity_id)
        if not job:
            raise HTTPException(status_code=404, detail="Opportunity not found")
    else:
        job_title = (req.title or req.role or "").strip()
        company = (req.company or "").strip()
        if not job_title and not company:
            raise HTTPException(
                status_code=400,
                detail="Provide opportunity_id or job title/company.",
            )
        job = {
            "title": job_title,
            "company": company,
            "location": (req.location or "").strip(),
            "job_type": (req.job_type or "").strip(),
            "level": (req.level or "").strip(),
            "description": (req.description or "").strip(),
            "requirements": req.requirements,
            "responsibilities": req.responsibilities,
            "contact_email": (req.contact_email or "").strip(),
            "apply_url": (req.apply_url or "").strip(),
        }

    return generate_application_email(
        job=job,
        name=(req.applicant_name or req.sender_name or "").strip(),
        skills=(req.applicant_skills or "").strip(),
        background=(req.applicant_background or req.cv_text or req.resume or "").strip(),
        tone=(req.tone or "Direct and confident").strip(),
        length=(req.length or "standard").strip(),
        min_words=req.min_words,
        max_words=req.max_words,
        sender_email=(req.sender_email or "").strip(),
        portfolio=(req.portfolio or "").strip(),
    )