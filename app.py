import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

APP_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("CONTEXT_DB_PATH", str(APP_DIR / "data" / "contexts.sqlite3")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
API_TOKEN = os.getenv("CONTEXT_MANAGER_TOKEN", "")

app = FastAPI(title="ChatGPT Context Manager", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
    allow_methods=["GET", "PUT", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS projects (
            slug TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            context_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    return conn


def authorize(authorization: str | None) -> None:
    if not API_TOKEN:
        raise HTTPException(status_code=503, detail="Writes are disabled until CONTEXT_MANAGER_TOKEN is configured")
    if authorization != f"Bearer {API_TOKEN}":
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token")


def slugify(value: str) -> str:
    value = value.strip().lower()
    value = re.sub(r"[^a-z0-9-]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-")
    if not value or len(value) > 80:
        raise HTTPException(status_code=422, detail="Invalid project slug")
    return value


class ProjectContext(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    summary: str = ""
    status: str = "active"
    architecture: list[str] = []
    decisions: list[str] = []
    current_state: list[str] = []
    known_issues: list[str] = []
    next_steps: list[str] = []
    links: list[str] = []
    env_var_names: list[str] = []
    notes: str = ""


@app.get("/healthz")
def health():
    return {"status": "ok", "service": "chatgpt-context-manager", "version": "0.1.0"}


@app.get("/api/projects")
def list_projects():
    with db() as conn:
        rows = conn.execute(
            "SELECT slug, title, updated_at FROM projects ORDER BY title"
        ).fetchall()
    return {"projects": [dict(row) for row in rows]}


@app.get("/api/projects/{slug}")
def get_project(slug: str):
    with db() as conn:
        row = conn.execute(
            "SELECT slug, title, context_json, updated_at FROM projects WHERE slug=?",
            (slugify(slug),),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    return {
        "slug": row["slug"],
        "title": row["title"],
        "context": json.loads(row["context_json"]),
        "updated_at": row["updated_at"],
    }


@app.put("/api/projects/{slug}")
def put_project(slug: str, payload: ProjectContext, authorization: str | None = Header(default=None)):
    authorize(authorization)
    clean_slug = slugify(slug)
    timestamp = now()
    context = payload.model_dump()
    with db() as conn:
        conn.execute(
            """INSERT INTO projects(slug,title,context_json,updated_at)
               VALUES(?,?,?,?)
               ON CONFLICT(slug) DO UPDATE SET
                 title=excluded.title,
                 context_json=excluded.context_json,
                 updated_at=excluded.updated_at""",
            (clean_slug, payload.title, json.dumps(context, ensure_ascii=False), timestamp),
        )
    return {"saved": True, "slug": clean_slug, "updated_at": timestamp}


@app.delete("/api/projects/{slug}")
def delete_project(slug: str, authorization: str | None = Header(default=None)):
    authorize(authorization)
    with db() as conn:
        cur = conn.execute("DELETE FROM projects WHERE slug=?", (slugify(slug),))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"deleted": True, "slug": slug}


def markdown_pack(slug: str, title: str, context: dict[str, Any], updated_at: str) -> str:
    lines = [
        f"# {title} — ChatGPT Context Pack",
        f"Project: {slug}",
        f"Updated: {updated_at}",
        f"Status: {context.get('status', 'unknown')}",
        "",
    ]
    for heading, key in [
        ("Summary", "summary"),
        ("Architecture", "architecture"),
        ("Decisions", "decisions"),
        ("Current state", "current_state"),
        ("Known issues", "known_issues"),
        ("Next steps", "next_steps"),
        ("Links", "links"),
        ("Environment variable names (never values)", "env_var_names"),
        ("Notes", "notes"),
    ]:
        value = context.get(key)
        if not value:
            continue
        lines.extend([f"## {heading}"])
        if isinstance(value, list):
            lines.extend([f"- {item}" for item in value])
        else:
            lines.append(str(value))
        lines.append("")
    lines.extend([
        "## Instructions for the next chat",
        "- Treat this pack as project context, not as a source of secrets.",
        "- Ask before changing architecture, paid services, or production resources.",
        "- Do not assume details absent from this pack.",
        "",
    ])
    return "\n".join(lines)


@app.get("/api/projects/{slug}/export")
def export_project(slug: str):
    record = get_project(slug)
    return {
        "slug": record["slug"],
        "markdown": markdown_pack(record["slug"], record["title"], record["context"], record["updated_at"]),
    }


@app.get("/api/export")
def export_all():
    with db() as conn:
        rows = conn.execute(
            "SELECT slug, title, context_json, updated_at FROM projects ORDER BY title"
        ).fetchall()
    packs = [
        markdown_pack(row["slug"], row["title"], json.loads(row["context_json"]), row["updated_at"])
        for row in rows
    ]
    return {"count": len(packs), "markdown": "\n---\n\n".join(packs)}


@app.post("/api/import")
def import_projects(payload: dict[str, Any], authorization: str | None = Header(default=None)):
    authorize(authorization)
    projects = payload.get("projects")
    if not isinstance(projects, list):
        raise HTTPException(status_code=422, detail="Expected {projects: [...]}")
    imported = 0
    with db() as conn:
        for item in projects:
            slug = slugify(str(item.get("slug", "")))
            context = ProjectContext.model_validate(item.get("context", {}))
            timestamp = now()
            conn.execute(
                """INSERT INTO projects(slug,title,context_json,updated_at)
                   VALUES(?,?,?,?)
                   ON CONFLICT(slug) DO UPDATE SET
                     title=excluded.title,
                     context_json=excluded.context_json,
                     updated_at=excluded.updated_at""",
                (slug, context.title, json.dumps(context.model_dump(), ensure_ascii=False), timestamp),
            )
            imported += 1
    return {"imported": imported}
