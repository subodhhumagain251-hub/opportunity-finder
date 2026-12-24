from collections import defaultdict, deque
from pathlib import Path
import threading
import time

import requests
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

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
BASE_DIR = Path(__file__).resolve().parent.parent
INDEX_HTML = Path(__file__).resolve().parent / "static" / "index.html"

init_db()

_rate_lock = threading.Lock()
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


def check_rate_limit(
    request: Request, scope: str, max_requests: int, window_seconds: int = 60
) -> None:
    """Simple in-memory sliding-window rate limiter per client IP and endpoint."""
    forwarded = request.headers.get("x-forwarded-for", "")
    client_ip = (
        forwarded.split(",")[0].strip()
        if forwarded
        else (request.client.host if request.client else "unknown")
    )
    key = f"{scope}:{client_ip}"
    now = time.monotonic()

    with _rate_lock:
        bucket = _rate_buckets[key]
        while bucket and now - bucket[0] >= window_seconds:
            bucket.popleft()
        if len(bucket) >= max_requests:
            retry_after = max(1, int(window_seconds - (now - bucket[0])))
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please wait a moment and try again.",
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.exception_handler(Exception)
async def safe_exception_handler(request: Request, exc: Exception):
    print(f"[server] Unhandled error on {request.url.path}: {exc}")
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error. Please try again later."},
    )


class EmailRequest(BaseModel):
    opportunity_id: int = Field(..., ge=1)
    applicant_name: str = Field(..., min_length=1, max_length=120)
    applicant_skills: str = Field(..., min_length=1, max_length=600)
    applicant_background: str = Field(..., min_length=1, max_length=1500)

    @field_validator("applicant_name", "applicant_skills", "applicant_background")
    @classmethod
    def must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank")
        return cleaned


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "OpportunityFinder"}


@app.get("/")
def serve_dashboard():
    return FileResponse(INDEX_HTML)


@app.get("/api/opportunities")
def list_opportunities(
    q: str = Query(default="", max_length=120, description="Search keyword"),
    location: str = Query(default="", max_length=120, description="Location filter"),
    work_mode: str = Query(default="", max_length=40, description="Work mode filter"),
    skill: str = Query(default="", max_length=80, description="Skill filter"),
    saved_only: bool = Query(default=False, description="Only bookmarked jobs"),
    user_skills: str = Query(
        default="", max_length=600, description="Comma-separated user skills"
    ),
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
def trigger_collection(
    request: Request, limit: int = Query(default=10, ge=1, le=25)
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
    job = get_opportunity_by_id(req.opportunity_id)
    if not job:
        raise HTTPException(status_code=404, detail="Opportunity not found")
    return generate_application_email(
        job=job,
        name=req.applicant_name,
        skills=req.applicant_skills,
        background=req.applicant_background,
    )
