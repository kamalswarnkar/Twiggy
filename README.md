# Twiggy Genie

India AI Open, Round 2 · Simulated food ordering in six Indian cities.

**Phase 0** provides a verified PostgreSQL catalogue, a FastAPI readiness
endpoint and a React status page. Ordering, accounts, `POST /api/eval/token`,
`/mcp`, Genie chat and live evaluations are pending. See [TASKS.md](TASKS.md).

## Run locally

Tested with Docker Desktop (Linux containers), Python 3.14 and Node 24.
Run from the project root. On first setup only, generate an ignored local
password. The command refuses to replace an existing `.env`. If you already
have one, ensure it sets `POSTGRES_PASSWORD`. Keep this value stable for the
life of the database volume.

```sh
python -c "import secrets; print('POSTGRES_PASSWORD='+secrets.token_hex(24), file=open('.env','x'))"
docker compose up -d --build
docker compose logs api
curl http://127.0.0.1:8000/healthz
npm ci --prefix frontend
npm run dev --prefix frontend
```

Wait for Uvicorn startup before checking health. Open the printed Vite URL
(normally http://localhost:5173). Vite proxies `/healthz` to the API.
The page reports catalogue readiness only. Stop Vite with Ctrl+C and run
`docker compose down` to stop the API and database while keeping data.

## Backend development and checks

With the Compose database running, create the virtual environment in the
project root. PowerShell commands follow. On Unix use `source .venv/bin/activate`
in place of the PowerShell activation command.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
python -m pip check
npm run build --prefix frontend
cd backend
python -m app.dataset
python -m pytest -q
```

The tests create and remove isolated schemas on the local Compose database
at 127.0.0.1:55432. To run the API directly, stop the API container with
`docker compose stop api`, then from `backend/` run
`python -m app.seed` followed by `python -m uvicorn app.main:app --reload`.
The local password comes from the root `.env`. A configured `DATABASE_URL`
overrides local settings for direct API and seed commands. Use only a
dedicated PostgreSQL database. Hosted deployments should inject a TLS-enabled
URL and `PORT` at runtime. Compose deliberately uses its own local database.

## What the checks establish

- `app.dataset` reads all six cities, 120 restaurants, 3,000 dishes and 40
  intents directly from `dataset/`. It checks IDs, types, ranges, all 25
  dish references per restaurant and complete CSV parity. JSON is canonical.
  The source contains 430 spice values of zero, preserved as supplied.
- The container runs `app.seed` before serving. It creates missing catalogue
  tables, inserts missing IDs and compares every stored field with JSON in
  one transaction. Any conflict rolls back. This is initial schema setup.
  Future schema changes require migrations. Raw descriptions include hostile
  text and must stay out of model-facing payloads.
- `GET /healthz` checks database connectivity and both counts. It returns
  HTTP 200 with `{"status":"ok"}` when ready or a generic 503 otherwise.
  Full field checks happen at seed time.
- Optional live check from `backend/` with a server-side `LLM_API_KEY` or
  `OPENROUTER_API_KEY` set locally: `python -m scripts.check_provider`.
  This sends a synthetic prompt to a configurable OpenRouter `:free` model
  and checks one tool call. Free routes can rate-limit. No LLM key is
  needed to start the foundation. Never place keys in frontend variables.

No public deployment or agent evaluation results are available yet.
