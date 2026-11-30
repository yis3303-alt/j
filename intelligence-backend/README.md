# Freedium Intelligence MVP

Independent news metadata backend for the Freedium reader.

## Provider and licensing policy
Seven adapters are present: Medium, NYT, Washington Post, Bloomberg, Reuters, The Economist and Financial Times. Each adapter reads only an explicitly configured RSS or licensed feed URL. No paywall bypass, mirror scraping, browser-cookie reuse or full-text redistribution is implemented. Unconfigured providers report `manual_or_authorized_feed_required`. Respect each publisher's license for storage, AI processing and alert delivery.

## Local setup
```bash
cd intelligence-backend
cp .env.example .env
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```
Visit `/health` and `/api/intelligence/status`. Run `python -m app.worker` and `python -m app.mcp_server` separately.

## Docker
From repository root: `cp intelligence-backend/.env.example intelligence-backend/.env && docker compose -f docker-compose.intelligence.yml up --build -d`.

SQLite is for local MVP only. Production should use PostgreSQL, HTTPS, authentication, backups, secrets management and network restrictions. Never expose MCP publicly without authentication.
