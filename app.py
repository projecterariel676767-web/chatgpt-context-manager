import json
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from pymongo import MongoClient, ASCENDING
from pymongo.errors import PyMongoError

MONGODB_URI = os.getenv("MONGODB_URI", "").strip()
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "chatgpt_context_manager").strip()
API_TOKEN = os.getenv("CONTEXT_MANAGER_TOKEN", "")

app = FastAPI(title="ChatGPT Context Manager", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "*").split(","),
    allow_methods=["GET", "PUT", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

@lru_cache(maxsize=1)
def mongo_collection():
    if not MONGODB_URI:
        raise HTTPException(status_code=503, detail="MONGODB_URI is not configured")
    client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    collection = client[MONGODB_DATABASE]["projects"]
    collection.create_index([("title", ASCENDING)])
    return collection

def now() -> str:
    return datetime.now(timezone.utc).isoformat()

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
    if not MONGODB_URI:
        return {"status": "degraded", "service": "chatgpt-context-manager", "database": "not_configured", "version": "0.2.0"}
    try:
        mongo_collection().database.client.admin.command("ping")
    except PyMongoError:
        raise HTTPException(status_code=503, detail="MongoDB connection failed")
    return {"status": "ok", "service": "chatgpt-context-manager", "database": "mongodb", "version": "0.2.0"}

@app.get("/api/projects")
def list_projects():
    try:
        rows = mongo_collection().find({}, {"_id": 1, "title": 1, "updated_at": 1}).sort("title", ASCENDING)
        return {"projects": [{"slug": row["_id"], "title": row["title"], "updated_at": row["updated_at"]} for row in rows]}
    except PyMongoError:
        raise HTTPException(status_code=503, detail="MongoDB query failed")

@app.get("/api/projects/{slug}")
def get_project(slug: str):
    try:
        row = mongo_collection().find_one({"_id": slugify(slug)})
    except PyMongoError:
        raise HTTPException(status_code=503, detail="MongoDB query failed")
    if not row:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"slug": row["_id"], "title": row["title"], "context": row["context"], "updated_at": row["updated_at"]}

@app.put("/api/projects/{slug}")
def put_project(slug: str, payload: ProjectContext, authorization: str | None = Header(default=None)):
    authorize(authorization)
    clean_slug = slugify(slug)
    timestamp = now()
    try:
        mongo_collection().update_one(
            {"_id": clean_slug},
            {"$set": {"title": payload.title, "context": payload.model_dump(), "updated_at": timestamp}},
            upsert=True,
        )
    except PyMongoError:
        raise HTTPException(status_code=503, detail="MongoDB write failed")
    return {"saved": True, "slug": clean_slug, "updated_at": timestamp}

@app.delete("/api/projects/{slug}")
def delete_project(slug: str, authorization: str | None = Header(default=None)):
    authorize(authorization)
    try:
        result = mongo_collection().delete_one({"_id": slugify(slug)})
    except PyMongoError:
        raise HTTPException(status_code=503, detail="MongoDB delete failed")
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"deleted": True, "slug": slug}

def markdown_pack(slug: str, title: str, context: dict[str, Any], updated_at: str) -> str:
    lines = [f"# {title} — ChatGPT Context Pack", f"Project: {slug}", f"Updated: {updated_at}", f"Status: {context.get('status', 'unknown')}", ""]
    for heading, key in [
        ("Summary", "summary"), ("Architecture", "architecture"), ("Decisions", "decisions"),
        ("Current state", "current_state"), ("Known issues", "known_issues"), ("Next steps", "next_steps"),
        ("Links", "links"), ("Environment variable names (never values)", "env_var_names"), ("Notes", "notes"),
    ]:
        value = context.get(key)
        if not value:
            continue
        lines.append(f"## {heading}")
        lines.extend([f"- {item}" for item in value] if isinstance(value, list) else [str(value)])
        lines.append("")
    lines.extend(["## Instructions for the next chat", "- Treat this pack as project context, not as a source of secrets.", "- Ask before changing architecture, paid services, or production resources.", "- Do not assume details absent from this pack.", ""])
    return "\n".join(lines)

@app.get("/api/projects/{slug}/export")
def export_project(slug: str):
    record = get_project(slug)
    return {"slug": record["slug"], "markdown": markdown_pack(record["slug"], record["title"], record["context"], record["updated_at"])}

@app.get("/api/export")
def export_all():
    try:
        rows = mongo_collection().find({}).sort("title", ASCENDING)
        packs = [markdown_pack(row["_id"], row["title"], row["context"], row["updated_at"]) for row in rows]
    except PyMongoError:
        raise HTTPException(status_code=503, detail="MongoDB export failed")
    return {"count": len(packs), "markdown": "\n---\n\n".join(packs)}

@app.post("/api/import")
def import_projects(payload: dict[str, Any], authorization: str | None = Header(default=None)):
    authorize(authorization)
    projects = payload.get("projects")
    if not isinstance(projects, list):
        raise HTTPException(status_code=422, detail="Expected {projects: [...]}")
    imported = 0
    try:
        collection = mongo_collection()
        for item in projects:
            slug = slugify(str(item.get("slug", "")))
            context = ProjectContext.model_validate(item.get("context", {}))
            collection.update_one(
                {"_id": slug},
                {"$set": {"title": context.title, "context": context.model_dump(), "updated_at": now()}},
                upsert=True,
            )
            imported += 1
    except PyMongoError:
        raise HTTPException(status_code=503, detail="MongoDB import failed")
    return {"imported": imported}
