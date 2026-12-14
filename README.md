# ChatGPT Context Manager

A small API for keeping compact, separate project context records and exporting Markdown Context Packs for new ChatGPT conversations.

## Important limitation

This service does **not** intercept ChatGPT's internal requests and does not reduce tokens used by the ChatGPT website/app. It helps reduce repeated explanations by maintaining concise project snapshots that can be supplied to a new chat.

The first version uses SQLite. On Render Free, the filesystem is ephemeral: data can be lost on restart, redeploy, or instance replacement. Do not use this deployment as the only copy of important context until durable storage is configured.

## Run locally

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:CONTEXT_MANAGER_TOKEN = "set-a-long-random-secret"
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
``

Open `http://127.0.0.1:8000/docs` for interactive API documentation.

## Render

- Runtime: Python
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn app:app --host 0.0.0.0 --port $PORT`
- Health check path: `/healthz`
- Set `CONTEXT_MANAGER_TOKEN` as a secret environment variable.
- Configure durable storage before treating hosted SQLite as persistent.

## API

- `GET /healthz` — health check
- `GET /api/projects` — list project summaries
- `GET /api/projects/{slug}` — read a project context
- `PUT /api/projects/{slug}` — create or replace a project context (Bearer token)
- `DELETE /api/projects/{slug}` — delete a project (Bearer token)
- `GET /api/projects/{slug}/export` — export one Markdown Context Pack
- `GET /api/export` — export all projects as Markdown
- `POST /api/import` — import a JSON object containing a `projects` array (Bearer token)

Project context fields: `title`, `summary`, `status`, `architecture`, `decisions`, `current_state`, `known_issues`, `next_steps`, `links`, `env_var_names`, `notes`.

Never store API keys, passwords, access tokens, or other secrets in project context.
