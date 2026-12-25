import json
import os
import re
from pathlib import Path
from typing import Any, List, Optional

from dotenv import load_dotenv
from groq import Groq
from pydantic import BaseModel, Field

ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=ENV_PATH)
load_dotenv()

GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")

LENGTH_PRESETS = {
    "concise": (70, 140, "85-125"),
    "standard": (120, 240, "145-210"),
    "detailed": (190, 340, "220-300"),
}


class EmailDraft(BaseModel):
    subject: str = Field(default="Application for Role")
    body: str = Field(default="")


def _clean_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, (list, tuple)):
        joined = ", ".join(str(v).strip() for v in value if v is not None and str(v).strip())
        return joined or default
    text = str(value).strip()
    return text or default


def _word_count(text: str) -> int:
    return len((text or "").split())


def _as_skills(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if v is not None and str(v).strip()]
    return [part.strip() for part in str(value).replace("\n", ",").split(",") if part.strip()]


def _as_lines(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        items = [str(v).strip() for v in value if v is not None and str(v).strip()]
    else:
        items = [line.strip() for line in str(value).splitlines() if line.strip()]
    cleaned = []
    for item in items:
        text = re.sub(r"^[-*•]\s*", "", item).strip()
        if text:
            cleaned.append(text)
    return cleaned


def _truncate_words(text: str, max_chars: int = 240) -> str:
    collapsed = " ".join((text or "").split())
    if len(collapsed) <= max_chars:
        return collapsed
    cut = collapsed[: max_chars - 3]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:-") + "..."


def _normalize_body(body: str) -> str:
    text = str(body or "").replace("\r\n", "\n").replace("\r", "\n")
    if "\n" not in text and "\\n" in text:
        text = text.replace("\\n", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _resolve_length(
    length: Optional[str],
    min_words: Optional[int],
    max_words: Optional[int],
):
    key = (length or "standard").strip().lower()
    default_min, default_max, label = LENGTH_PRESETS.get(key, LENGTH_PRESETS["standard"])

    low = max(30, int(min_words)) if min_words is not None else default_min
    high = max(60, int(max_words)) if max_words is not None else default_max

    if low > high:
        low, high = default_min, default_max
    if min_words is not None or max_words is not None:
        label = f"{low}-{high}"
    return key, low, high, label


def _parse_draft(content: str) -> EmailDraft:
    cleaned = (content or "").strip()
    if not cleaned:
        raise ValueError("Empty response from Groq")
    try:
        raw = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
        if not match:
            raise
        raw = json.loads(match.group(1).strip())
    if not isinstance(raw, dict):
        raise ValueError("Expected JSON object from Groq")

    draft = EmailDraft(
        subject=_clean_text(raw.get("subject"), "Application for Role"),
        body=_normalize_body(raw.get("body") or ""),
    )
    if not draft.body:
        raise ValueError("Generated email body was empty")
    return draft


def fallback_email(
    job: dict,
    name: str,
    skills: str = "",
    background: str = "",
    *,
    length: str = "standard",
    sender_email: str = "",
    portfolio: str = "",
) -> dict:
    title = _clean_text(job.get("title") or job.get("role"), "the open position")
    company = _clean_text(job.get("company"), "your team")
    location = _clean_text(job.get("location"))
    req_skills = _as_skills(job.get("requirements") or job.get("skills"))
    responsibilities = _as_lines(job.get("responsibilities"))

    raw_name = _clean_text(name)
    clean_name = "" if raw_name.lower() == "applicant" else raw_name
    clean_skills = _clean_text(skills)
    clean_bg = _truncate_words(_clean_text(background), max_chars=240)

    key = (length or "standard").strip().lower()
    subject = f"Application for {title} - {clean_name}" if clean_name else f"Application for {title}"

    loc_phrase = f" in {location}" if location else ""
    opener = f"I am writing to express my interest in the {title} role at {company}{loc_phrase}."
    if clean_bg:
        opener = (
            f"{opener} The scope of this position aligns well with my background, "
            f"and I wanted to share a brief snapshot: {clean_bg}"
        )
    else:
        opener = (
            f"{opener} The scope and direction of this role align closely with the kind of "
            "practical, impact-driven work I am targeting next."
        )

    focus_skills = ", ".join(req_skills[:3]) if req_skills else "the core priorities listed in the posting"
    if clean_skills:
        alignment = (
            f"My relevant skills include {clean_skills}, which map directly to what your team "
            f"is looking for across {focus_skills}. I focus on clear communication, dependable "
            "execution, and turning open-ended technical or operational problems into measurable outcomes."
        )
    else:
        alignment = (
            f"In particular, the emphasis on {focus_skills} stood out immediately. "
            "I care deeply about clear communication, thoughtful execution, and turning "
            "open-ended problems into reliable, well-documented results that help teammates move faster."
        )

    first_resp = responsibilities[0].rstrip(".") if responsibilities else ""
    if first_resp:
        if len(first_resp) >= 2 and first_resp[0].isupper() and first_resp[1].islower():
            first_resp = first_resp[0].lower() + first_resp[1:]
        resp_clause = f"contributing to priorities such as: {first_resp}"
    else:
        resp_clause = "supporting the team's day-to-day execution and delivery goals"

    depth = (
        f"What stood out most about {company} is the opportunity to pair hands-on problem solving "
        f"with steady follow-through while {resp_clause}. Whether ramping up on existing workflows, "
        "documenting decisions clearly for teammates, or refining details based on direct feedback, "
        "I aim to make progress predictable, measurable, and straightforward to review. If helpful, "
        "I would gladly walk through concrete examples of how I approach similar work and discuss "
        "what success looks like during the first 90 days."
    )

    if key == "concise":
        cta = (
            f"My focus on clear execution and {focus_skills} makes me excited to learn more. "
            "Would you be open to a brief 15-minute chat next week to discuss how I could contribute? "
            "I am happy to share my resume and relevant work samples right away."
        )
        paragraphs = [f"Dear {company} Hiring Team,", opener, cta]
    elif key == "detailed":
        cta = (
            "Would you be open to a quick 15-minute conversation next week, or could you point "
            "me toward the right hiring manager for the team? Thank you very much for your time "
            "and consideration. I have my resume ready and can follow up with relevant samples "
            "whenever convenient."
        )
        paragraphs = [f"Dear {company} Hiring Team,", opener, alignment, depth, cta]
    else:
        cta = (
            "Would you be open to a brief 15-minute conversation next week to discuss what "
            "your team is prioritizing right now and how I could best contribute? Thank you for "
            "your time and consideration. I have my resume ready and would be glad to follow up "
            "with relevant work samples right away."
        )
        paragraphs = [f"Dear {company} Hiring Team,", opener, alignment, cta]

    sign_lines = ["Best regards,", clean_name or "Applicant"]
    clean_email = _clean_text(sender_email)
    clean_portfolio = _clean_text(portfolio)
    if clean_email:
        sign_lines.append(clean_email)
    if clean_portfolio:
        sign_lines.append(clean_portfolio)
    paragraphs.append("\n".join(sign_lines))

    return EmailDraft(subject=subject, body="\n\n".join(paragraphs)).model_dump()


def generate_application_email(
    job: dict,
    name: str,
    skills: str = "",
    background: str = "",
    *,
    tone: str = "Direct and confident",
    length: str = "standard",
    min_words: Optional[int] = None,
    max_words: Optional[int] = None,
    sender_email: str = "",
    portfolio: str = "",
) -> dict:
    length_key, low, high, target_label = _resolve_length(length, min_words, max_words)

    raw_name = _clean_text(name)
    raw_skills = _clean_text(skills)
    raw_background = _clean_text(background)
    clean_email = _clean_text(sender_email)
    clean_portfolio = _clean_text(portfolio)

    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        return fallback_email(
            job,
            raw_name,
            raw_skills,
            raw_background,
            length=length_key,
            sender_email=clean_email,
            portfolio=clean_portfolio,
        )

    title = _clean_text(job.get("title") or job.get("role"), "Not specified")
    company = _clean_text(job.get("company"), "Not specified")
    location = _clean_text(job.get("location"), "Not specified")
    job_type = _clean_text(job.get("job_type") or job.get("type"), "Not specified")
    level = _clean_text(job.get("level"), "Not specified")
    description = _clean_text(job.get("description"), "Not provided")[:2000]
    job_skills = ", ".join(_as_skills(job.get("requirements") or job.get("skills"))) or "Not specified"
    resp_items = _as_lines(job.get("responsibilities"))[:6]
    responsibilities = "\n".join(f"- {r}" for r in resp_items) or "Not specified"
    cv_excerpt = raw_background[:4000] or "Not provided"
    prompt_name = raw_name or "Applicant"
    prompt_skills = raw_skills or "See applicant background"

    prompt = (
        "Write a polished job application outreach email as a JSON object with exact keys: subject, body.\n\n"
        "Strict rules:\n"
        f"- Tone: {_clean_text(tone, 'Direct and confident')}.\n"
        f"- Body length: strictly {target_label} words (hard floor: {low} words, hard ceiling: {high} words). Count carefully.\n"
        "- Include a greeting, role-specific hook, concrete alignment from the provided background/skills, a clear call to action, and a clean sign-off.\n"
        "- Separate paragraphs in `body` with blank lines (\\n\\n).\n"
        "- Only mention skills, tools, and experience explicitly provided below. Never invent experience, metrics, or employers.\n\n"
        f"Job Title: {title}\n"
        f"Company: {company}\n"
        f"Location: {location} | Type: {job_type} | Level: {level}\n"
        f"Role Description: {description}\n"
        f"Required Skills: {job_skills}\n"
        f"Responsibilities:\n{responsibilities}\n\n"
        f"Applicant Name: {prompt_name}\n"
        f"Applicant Email: {clean_email or 'Not provided'}\n"
        f"Portfolio/LinkedIn: {clean_portfolio or 'Not provided'}\n"
        f"Applicant Skills: {prompt_skills}\n"
        f"Applicant Background / CV:\n{cv_excerpt}"
    )

    try:
        client = Groq(api_key=api_key)
        messages = [
            {
                "role": "system",
                "content": "You are a sharp career outreach assistant. Return valid JSON only with keys 'subject' and 'body'.",
            },
            {"role": "user", "content": prompt},
        ]

        last_draft: Optional[EmailDraft] = None
        for attempt in range(2):
            response = client.chat.completions.create(
                model=GROQ_MODEL,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0.4,
                max_tokens=1600,
            )
            if not response.choices:
                raise ValueError("Groq returned no choices")

            choice = response.choices[0]
            finish_reason = getattr(choice, "finish_reason", None)
            content = choice.message.content or ""
            last_draft = _parse_draft(content)
            wc = _word_count(last_draft.body)

            if finish_reason != "length" and low <= wc <= high:
                return last_draft.model_dump()

            if attempt == 0:
                if finish_reason == "length":
                    reason = "was truncated before finishing"
                elif wc < low:
                    reason = f"was {wc} words, shorter than the minimum of {low} words"
                else:
                    reason = f"was {wc} words, longer than the maximum of {high} words"

                messages.append({"role": "assistant", "content": content})
                messages.append({
                    "role": "user",
                    "content": (
                        f"Your previous draft body {reason}. "
                        f"Rewrite the complete email so `body` is between {target_label} words "
                        f"(at least {low} words and at most {high} words), ends cleanly with a "
                        "complete sign-off, and invents zero new facts. Return valid JSON only."
                    ),
                })

        if last_draft is not None and _word_count(last_draft.body) >= low:
            return last_draft.model_dump()

        final_wc = _word_count(last_draft.body) if last_draft is not None else 0
        print(f"[EmailAssistant] Draft still short ({final_wc} < {low}); using fallback.")
        return fallback_email(
            job,
            raw_name,
            raw_skills,
            raw_background,
            length=length_key,
            sender_email=clean_email,
            portfolio=clean_portfolio,
        )
    except Exception as e:
        print(f"[EmailAssistant] Groq failed ({e}); using fallback.")
        return fallback_email(
            job,
            raw_name,
            raw_skills,
            raw_background,
            length=length_key,
            sender_email=clean_email,
            portfolio=clean_portfolio,
        )