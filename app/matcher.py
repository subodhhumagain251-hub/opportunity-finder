import re

PLACEHOLDER_VALUES = {"not found", "not specified", "none", "n/a", ""}


def parse_skills(raw: str) -> list[str]:
    """Split comma/semicolon/newline/pipe-separated skills and deduplicate cleanly."""
    if not raw:
        return []
    parts = re.split(r"[,;\n|]+", str(raw))
    seen = set()
    skills = []
    for part in parts:
        cleaned = " ".join(part.split()).strip()
        key = cleaned.lower()
        if not cleaned or key in PLACEHOLDER_VALUES or key in seen:
            continue
        seen.add(key)
        skills.append(cleaned)
    return skills


def _skill_matches(user_skill: str, job_skill: str) -> bool:
    """Case-insensitive boundary-aware match supporting C++, C#, Node.js, etc."""
    u = user_skill.lower()
    j = job_skill.lower()
    if u == j:
        return True
    pattern = rf"(?<![a-z0-9+#]){re.escape(u)}(?![a-z0-9+#])"
    return re.search(pattern, j) is not None


def score_opportunity(opp: dict, user_skills_raw: str) -> dict:
    """Compute a transparent, deterministic skill match score for one opportunity."""
    job_skills = parse_skills(opp.get("skills", ""))
    user_skills = parse_skills(user_skills_raw)

    if not job_skills:
        return {
            "match_score": None,
            "matched_skills": [],
            "missing_skills": [],
            "match_explanation": "No structured skills listed - score unavailable.",
        }

    if not user_skills:
        return {
            "match_score": None,
            "matched_skills": [],
            "missing_skills": job_skills,
            "match_explanation": "Add your skills above to calculate match score.",
        }

    matched = []
    missing = []
    for job_skill in job_skills:
        if any(_skill_matches(u, job_skill) for u in user_skills):
            matched.append(job_skill)
        else:
            missing.append(job_skill)

    score = round((len(matched) / len(job_skills)) * 100)
    return {
        "match_score": score,
        "matched_skills": matched,
        "missing_skills": missing,
        "match_explanation": f"Matched {len(matched)} of {len(job_skills)} listed skill(s).",
    }
