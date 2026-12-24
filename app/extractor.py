import json
import os
import re
from dotenv import load_dotenv
from groq import Groq
from pydantic import BaseModel, Field

load_dotenv()

GROQ_MODEL = "openai/gpt-oss-20b"

COMMON_SKILLS = [
    "Python", "FastAPI", "Django", "Flask", "SQL", "SQLite", "PostgreSQL",
    "JavaScript", "TypeScript", "React", "Node.js", "HTML", "CSS",
    "Docker", "Git", "AWS", "Linux", "REST API", "Machine Learning",
]


class ExtractedOpportunity(BaseModel):
    qualifications: str = Field(default="Not found")
    skills: str = Field(default="Not found")
    salary: str = Field(default="Not found")
    deadline: str = Field(default="Not found")
    work_mode: str = Field(default="Not found")


def extract_with_fallback(description: str) -> dict:
    """Fast, offline regex + keyword extractor. Never invents data."""
    text = description or ""
    lower = text.lower()

    found_skills = [
        s for s in COMMON_SKILLS if re.search(rf"\b{re.escape(s.lower())}\b", lower)
    ]
    skills = ", ".join(found_skills) if found_skills else "Not found"

    eur, gbp, dash = "\u20ac", "\u00a3", "\u2013"
    salary_pattern = (
        rf"((?:{eur}|\$|{gbp}|EUR|USD|GBP)\s?\d[\d,\.]*"
        rf"(?:\s?[-{dash}]\s?(?:{eur}|\$|{gbp}|EUR|USD|GBP)?\s?\d[\d,\.]*)?"
        r"(?:\s?(?:k|K|per year|/year|/month|annually))?)"
    )
    salary_match = re.search(salary_pattern, text)
    salary = salary_match.group(1).strip() if salary_match else "Not found"

    deadline_match = re.search(
        r"(?:apply\s+by|application\s+deadline|deadline|closing\s+date|closes\s+on)\s*[:\-]?\s*"
        r"([A-Za-z]{3,9}\s+\d{1,2}(?:,?\s+\d{4})?|\d{1,2}\s+[A-Za-z]{3,9}(?:,?\s+\d{4})?|\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}[./]\d{2,4})",
        text,
        re.IGNORECASE,
    )
    deadline = deadline_match.group(1).strip() if deadline_match else "Not found"

    if "remote" in lower and "hybrid" in lower:
        work_mode = "Hybrid/Remote"
    elif "remote" in lower:
        work_mode = "Remote"
    elif "hybrid" in lower:
        work_mode = "Hybrid"
    elif any(term in lower for term in ("on_site", "on-site", "on site", "onsite")):
        work_mode = "Onsite"
    else:
        work_mode = "Not found"

    return ExtractedOpportunity(
        qualifications="Not found",
        skills=skills,
        salary=salary,
        deadline=deadline,
        work_mode=work_mode,
    ).model_dump()


def extract_opportunity_details(description: str) -> dict:
    """Use Groq AI to extract structured fields, falling back to regex on any error."""
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key or not description or description.strip() == "Not found":
        return extract_with_fallback(description)
    try:
        client = Groq(api_key=api_key)
        prompt = (
            "Extract the following fields from the job description below as a JSON object "
            "with exact keys: qualifications, skills, salary, deadline, work_mode.\n"
            "Rules:\n"
            "- All values MUST be plain strings.\n"
            "- If a field is NOT explicitly mentioned in the text, return \"Not found\". Never guess.\n"
            "- Keep skills as a short comma-separated string.\n"
            "- Keep qualifications to 1 concise sentence.\n\n"
            f"Job description:\n{description[:3000]}"
        )

        response = client.chat.completions.create(
            model=GROQ_MODEL,
            messages=[
                {"role": "system", "content": "You are a strict JSON information extractor."},
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0,
        )

        raw_json = json.loads(response.choices[0].message.content)
        validated = ExtractedOpportunity(**raw_json)
        return validated.model_dump()

    except Exception as e:
        print(f"[extractor] Groq failed ({e}); using fallback.")
        return extract_with_fallback(description)


if __name__ == "__main__":
    sample_desc = (
        "We are hiring a Junior Python Developer (Remote). "
        "Requirements: BSc in Computer Science or 1+ year experience with FastAPI, SQL, and Docker. "
        "Compensation: \u20ac45,000 - \u20ac55,000 per year. Apply by March 31, 2026."
    )
    print("Fallback:", extract_with_fallback(sample_desc))
    print("AI Extract:", extract_opportunity_details(sample_desc))
