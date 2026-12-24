import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional 

DB_PATH =Path(__file__).resolve().parent.parent /"opportunity_finder.db"

def get_connection():
    conn=sqlite3.connect(DB_PATH,timeout=15.0)
    conn.row_factory=sqlite3.Row
    return conn

def init_db():
    conn=get_connection()
    try:
        cursor=conn.cursor()
        cursor.execute("PRAGMA journal_mode = WAL;")
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS opportunities(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        company TEXT NOT NULL,
        description TEXT NOT NULL,
        qualifications TEXT DEFAULT 'Not found',
        skills TEXT DEFAULT 'Not found',
        location TEXT DEFAULT 'Not found',
        work_mode TEXT DEFAULT 'Not found',
        salary TEXT DEFAULT 'Not found',
        deadline TEXT DEFAULT 'Not found',
        apply_url TEXT NOT NULL UNIQUE,
        source TEXT NOT NULL,
        discovered_at TEXT NOT NULL,
        is_saved INTEGER DEFAULT 0
        )
        """)
        cursor.execute("PRAGMA table_info(opportunities)")
        columns = {row["name"] for row in cursor.fetchall()}
        if "is_saved" not in columns:
            cursor.execute("ALTER TABLE opportunities ADD COLUMN is_saved INTEGER DEFAULT 0 ")

        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()

    finally:
        conn.close()


def insert_opportunity(opp: dict) -> dict:
    conn = get_connection()
    try:
        cursor = conn.cursor()
        discovered_at = opp.get("discovered_at") or datetime.now(timezone.utc).isoformat()
        cursor.execute(
            """
            INSERT INTO opportunities (
                title, company, description, qualifications, skills,
                location, work_mode, salary, deadline, apply_url,
                source, discovered_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                opp["title"],
                opp["company"],
                opp["description"],
                opp.get("qualifications", "Not found"),
                opp.get("skills", "Not found"),
                opp.get("location", "Not found"),
                opp.get("work_mode", "Not found"),
                opp.get("salary", "Not found"),
                opp.get("deadline", "Not found"),
                opp["apply_url"],
                opp["source"],
                discovered_at,
            ),
        )
        conn.commit()
        return {"inserted": True, "id": cursor.lastrowid}
    except sqlite3.IntegrityError:
        conn.rollback()
        return {"inserted": False, "reason": "duplicate"}
    finally:
        conn.close()


def get_all_opportunities() -> list[dict]:
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM opportunities ORDER BY id DESC")
        rows = cursor.fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_opportunity_by_id(opp_id: int) -> Optional[dict]:
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,))
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def toggle_saved_opportunity(opp_id: int) -> Optional[dict]:
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE opportunities
            SET is_saved = CASE WHEN is_saved = 1 THEN 0 ELSE 1 END
            WHERE id = ?
            """,
            (opp_id,),
        )
        if cursor.rowcount == 0:
            return None
        conn.commit()
        cursor.execute("SELECT * FROM opportunities WHERE id = ?", (opp_id,))
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    sample = {
        "title": "Junior Python Developer",
        "company": "Test Corp",
        "description": "Build FastAPI backends.",
        "apply_url": "https://example.com/jobs/1",
        "source": "manual_test",
    }
    print("First insert:", insert_opportunity(sample))
    print("Duplicate insert:", insert_opportunity(sample))
    print("Total rows:", len(get_all_opportunities()))