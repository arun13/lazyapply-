import sqlite3
import json
from datetime import datetime
from pathlib import Path
from rich.console import Console
from rich.table import Table

console = Console()
DB_PATH = Path(__file__).parent / "applications.db"


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT NOT NULL,
            job_title TEXT NOT NULL,
            job_url TEXT,
            location TEXT,
            applied_at TEXT,
            status TEXT DEFAULT 'applied',
            platform TEXT,
            notes TEXT,
            resume_path TEXT,
            job_description TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()


def log_application(
    company: str,
    job_title: str,
    job_url: str = None,
    location: str = None,
    platform: str = "linkedin",
    notes: str = None,
    resume_path: str = None,
    job_description: str = None,
) -> int:
    init_db()
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.execute(
        """INSERT INTO applications
           (company, job_title, job_url, location, applied_at, platform, notes, resume_path, job_description)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (company, job_title, job_url, location,
         datetime.now().isoformat(), platform, notes, resume_path,
         job_description[:500] if job_description else None),
    )
    conn.commit()
    app_id = cursor.lastrowid
    conn.close()
    console.print(f"[green]Logged application #{app_id}: {job_title} at {company}[/green]")
    return app_id


def update_status(app_id: int, status: str, notes: str = None):
    init_db()
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "UPDATE applications SET status=?, notes=? WHERE id=?",
        (status, notes, app_id)
    )
    conn.commit()
    conn.close()


def show_applications(limit: int = 20):
    init_db()
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT id, company, job_title, status, platform, applied_at FROM applications ORDER BY created_at DESC LIMIT ?",
        (limit,)
    ).fetchall()
    conn.close()

    table = Table(title="Job Applications", show_lines=True)
    table.add_column("#", style="dim")
    table.add_column("Company", style="bold")
    table.add_column("Role")
    table.add_column("Status", style="cyan")
    table.add_column("Platform")
    table.add_column("Applied")

    status_colors = {"applied": "green", "rejected": "red", "interview": "yellow", "offer": "bold green"}
    for row in rows:
        app_id, company, title, status, platform, applied_at = row
        color = status_colors.get(status, "white")
        date = applied_at[:10] if applied_at else "-"
        table.add_row(str(app_id), company, title, f"[{color}]{status}[/{color}]", platform or "-", date)

    console.print(table)
    console.print(f"Total: {len(rows)} applications shown")
