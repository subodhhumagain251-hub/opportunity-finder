from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock, Thread
import time
from typing import List, Optional, Union

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
import requests

from app.collector import collect_and_store
from app.database import (
    get_all_opportunities,
    get_opportunity_by_id,
    init_db,
    toggle_saved_opportunity,
)
from app.email_assistant import generate_application_email
from app.matcher import score_opportunity

APP_DIR = Path(__file__).resolve().parent
INDEX_HTML = APP_DIR / "static" / "index.html"

init_db()

_RATE_LIMIT_LOCK = Lock()
_RATE_LIMIT_BUCKETS: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def _seed_if_empty() -> None:
    try:
        if not get_all_opportunities():
            print("[collector] Database empty on startup - collecting jobs...")
            result = collect_and_store(limit=25)
            print(f"[collector] Startup collection done: {result}")
    except Exception as exc:
        print(f"[collector] Startup fetch failed: {exc}")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Thread(target=_seed_if_empty, daemon=True).start()
    yield


app = FastAPI(title="OpportunityFinder API", lifespan=lifespan)


def _first_non_blank(*values: Optional[str]) -> str:
    for value in values:
        if value is not None:
            cleaned = str(value).strip()
            if cleaned:
                return cleaned
    return ""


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


def _filter_opportunities(
    q: str = "",
    location: str = "",
    work_mode: str = "",
    skill: str = "",
    saved_only: bool = False,
    user_skills: str = "",
) -> list[dict]:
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

    return results


class EmailRequest(BaseModel):
    model_config = {"extra": "ignore"}

    # Legacy schema (optional for backward compatibility)
    opportunity_id: Optional[int] = Field(default=None, ge=1)
    applicant_name: Optional[str] = Field(default=None, max_length=120)
    applicant_skills: Optional[str] = Field(default=None, max_length=1500)
    applicant_background: Optional[str] = Field(default=None, max_length=15000)

    # New UI payload schema (app/static/index.html)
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
    max_words: Optional[int] = Field(default=None, max_length=None, ge=60, le=800) if False else Field(default=None, ge=60, le=800)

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
    results = _filter_opportunities(
        q=q,
        location=location,
        work_mode=work_mode,
        skill=skill,
        saved_only=saved_only,
        user_skills=user_skills,
    )
    return {"count": len(results), "opportunities": results}


@app.get("/api/jobs")
def list_jobs(
    q: str = Query(default="", max_length=120, description="Search keyword"),
    location: str = Query(default="", max_length=120, description="Location filter"),
    work_mode: str = Query(default="", max_length=40, description="Work mode filter"),
    skill: str = Query(default="", max_length=80, description="Skill filter"),
    saved_only: bool = Query(default=False, description="Only bookmarked jobs"),
    user_skills: str = Query(default="", max_length=600, description="Comma-separated user skills"),
):
    results = _filter_opportunities(
        q=q,
        location=location,
        work_mode=work_mode,
        skill=skill,
        saved_only=saved_only,
        user_skills=user_skills,
    )
    return {"count": len(results), "jobs": results, "opportunities": results}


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
def trigger_collection(
    request: Request,
    limit: int = Query(default=25, ge=1, le=25),
):
    check_rate_limit(request, scope="collect", max_requests=5, window_seconds=60)
    try:
        return collect_and_store(limit=limit)
    except (requests.RequestException, ValueError) as exc:
        print(f"[collector] External fetch failed: {exc}")
        raise HTTPException(
            status_code=502,
            detail="Could not fetch opportunities from the job source right now.",
        )


@app.post("/api/generate-email")
def create_email_draft(request: Request, req: EmailRequest):
    check_rate_limit(request, scope="email", max_requests=15, window_seconds=60)

    if req.opportunity_id is not None:
        job = get_opportunity_by_id(req.opportunity_id)
        if not job:
            raise HTTPException(status_code=404, detail="Opportunity not found")
    else:
        job_title = _first_non_blank(req.title, req.role)
        company = _first_non_blank(req.company)
        if not job_title and not company:
            raise HTTPException(
                status_code=400,
                detail="Provide opportunity_id or job title/company.",
            )
        job = {
            "title": job_title,
            "company": company,
            "location": _first_non_blank(req.location),
            "job_type": _first_non_blank(req.job_type),
            "level": _first_non_blank(req.level),
            "description": _first_non_blank(req.description),
            "requirements": req.requirements,
            "responsibilities": req.responsibilities,
            "contact_email": _first_non_blank(req.contact_email),
            "apply_url": _first_non_blank(req.apply_url),
        }

    return generate_application_email(
        job=job,
        name=_first_non_blank(req.applicant_name, req.sender_name),
        skills=_first_non_blank(req.applicant_skills),
        background=_first_non_blank(req.applicant_background, req.cv_text, req.resume),
        tone=_first_non_blank(req.tone) or "Direct and confident",
        length=_first_non_blank(req.length) or "standard",
        min_words=req.min_words,
        max_words=req.max_words,
        sender_email=_first_non_blank(req.sender_email),
        portfolio=_first_non_blank(req.portfolio),
    )