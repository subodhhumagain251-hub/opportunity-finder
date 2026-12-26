# OpportunityFinder

Find opportunities that match you - don't search endlessly.

A solo hackathon project built for **ForgeHacks 2026** that pulls real job listings, cleans messy HTML, extracts structured details honestly without hallucinating missing data, ranks jobs deterministically against your skills, and drafts tailored application emails.

## Features

- **Live Job Collection:** Pulls real listings from the public Arbeitnow API (`POST /api/collect`) and prevents duplicates using a `UNIQUE` `apply_url` constraint in SQLite.
- **Clean Text Processing:** Uses `html.unescape()` and BeautifulSoup to strip raw/double-escaped HTML tags, entities, and `<script>`/`<style>` blocks.
- **Honest Structured Extraction:** Uses Groq (`openai/gpt-oss-20b`) with Pydantic validation and an offline regex fallback (`app/extractor.py`). Missing fields like rolling-basis deadlines or unlisted salaries are explicitly returned as `"Not found"` instead of guessed.
- **Deterministic Skill Matching:** Scores jobs strictly by skill overlap (`app/matcher.py`) with boundary-aware matching (so `C` does not falsely match `React` or `C++`), showing `% Match`, matched skills, and missing skills. Returns `N/A` when no structured skills are listed.
- **Profile, Bookmarks & Filters:** Client-side profile saved in `localStorage`, SQLite-backed bookmarks (`POST /api/opportunities/{id}/save`), and filtering by keyword, location, skill, work mode, and saved status.
- **Application Email Assistant:** Generates editable subject + body drafts auto-filled from your profile with one-click copy to clipboard.
- **Security Hardening:** Sliding-window per-IP rate limiting (`5/min` collect, `15/min` email), strict Pydantic input validation, security response headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`), safe upstream error handling, and `.env` excluded via `.gitignore`.

## Tech Stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic
- **Database:** SQLite (WAL mode)
- **Extraction & Cleaning:** Groq API (`openai/gpt-oss-20b`), BeautifulSoup4, `requests`, `python-dotenv`
- **Frontend:** Vanilla HTML/CSS/JavaScript (`static/index.html`)
- **Testing:** `pytest` + `httpx` (9 automated tests covering valid, missing, invalid, duplicate, bookmark, filter, rate-limit, and safe error cases)

## Run Locally

```bash
python -m venv venv
# Windows PowerShell:
.\venv\Scripts\Activate.ps1
# macOS/Linux:
# source venv/bin/activate

pip install -r requirements.txt
```

Create a `.env` file in the project root:

```env
GROQ_API_KEY=your_groq_api_key_here
```

Start the server:

```bash
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000` and click **Fetch New Jobs**.

## Run Tests

```bash
pip install pytest httpx
python -m pytest -v
```

## Deployment Note (Render)

- **Build command:** `pip install -r requirements.txt`
- **Start command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Environment variable:** Set `GROQ_API_KEY` in Render dashboard settings (optional; offline regex fallback works without it).
- Free-tier SQLite storage resets on redeploy/restart; click **Fetch New Jobs** to repopulate live listings.

## Live Demo

- Deployed URL: https://opportunity-finder-6594.onrender.com/
- Live demo note: Hosted on Render's free tier—if the server is asleep, the first load may take ~1 minute to wake up and auto-fetch 25 live jobs (refresh once if placeholder roles appear briefly).
- Demo Video: https://youtu.be/UV2kGLtqiW0
