# Freedium Intelligence MVP

React dashboard and FastAPI service for news metadata, Chinese summaries, and
WeCom group bot alerts. Open the dashboard at `/?view=intelligence`.

## Local setup

1. In `intelligence-backend`, copy `.env.example` to `.env` and install
   `requirements.txt` in a Python 3.12 virtual environment.
2. Start `python -m uvicorn app.main:app` on port 8000. Startup creates the
   SQLite tables and populates seven labeled fixtures when `DEMO_MODE=true`.
3. In `website`, run `npm ci` and `npm start`. Open
   `http://localhost:3000/?view=intelligence`. In development, the dashboard
   requests the API at `http://127.0.0.1:8000`. In production, route `/api/intelligence/*` to
   FastAPI on the same origin, or set `REACT_APP_INTELLIGENCE_API` before
   building and list the front-end origin in `CORS_ORIGINS` on the API.

## Feeds and alerts

The seven sources are Medium, The New York Times, The Washington Post, Bloomberg,
Reuters, The Economist, and Financial Times. Demo items are fictional and have
no article links. They never trigger automatic alerts. To collect live metadata,
set `DEMO_MODE=false` and configure only official or explicitly authorized RSS
or Feed URLs under `RSS_*`. The adapter reads feed metadata and links to the
publisher. Follow each publisher's terms for storage, AI processing and alerts.

Set `WECHAT_WEBHOOK` to the WeCom group robot webhook and set a separate
`INTELLIGENCE_ADMIN_TOKEN`. Start `python -m app.worker` after the API is ready.
Enter the admin token in the dashboard to send a labeled test message. The token
also authenticates `POST /api/intelligence/collect`. The worker checks the
persistent delivery queue every five seconds. It schedules two automatic
retries, after 5 and 30 seconds. The dashboard shows test delivery status and
supports a manual retry after the automatic attempts are exhausted. A network
failure after webhook acceptance can cause a duplicate message.

`OPENAI_API_KEY` optionally enables Chinese headline translation and a short
summary based on the headline. Demo records use fixed Chinese text.

## MCP

Set a distinct `MCP_BEARER_TOKEN` and start `python -m app.mcp_server`. The
server requires a token to start. Connect a Streamable HTTP client to
`http://127.0.0.1:8001/mcp` with `Authorization: Bearer <MCP_BEARER_TOKEN>`
on every request. Use HTTPS for any remote connection. The MCP and API services
read the same database. Keep both access tokens out of the React build.

## Docker and tests

With the backend `.env` in place, run
`docker compose -f docker-compose.intelligence.yml up --build -d`.
The API, worker and MCP services share the SQLite volume. Build the website
separately.

From `website` run `npm ci` and `npm run build`. Leave
`REACT_APP_INTELLIGENCE_API` unset for the browser test. From
`intelligence-backend`, install `requirements.txt`, `pytest`, and
`playwright`, run `python -m playwright install chromium`, then run
`python -m pytest -q`. Set `BROWSER_CHANNEL=msedge` to use an installed Edge
browser. The tests use local HTTP services, temporary SQLite databases, and
mock RSS and WeCom endpoints.
