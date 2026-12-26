# Twiggy Genie

India AI Open, Round 2 · Simulated food ordering in six Indian cities.

**Phase 1** provides the authenticated commerce REST API, a verified PostgreSQL
catalogue and a React status page. Explore the running API at
[FastAPI docs](http://127.0.0.1:8000/docs). MCP, Genie chat, ordering UI and
agent evaluations are pending. See [TASKS.md](TASKS.md).

## Run locally

Tested with Docker Desktop (Linux containers), Python 3.14 and Node 24.
Run from the project root. On first setup only, generate an ignored local
password and signing secret. The command refuses to replace an existing
`.env`. For a Phase 0 installation, keep the existing `POSTGRES_PASSWORD`
and add `JWT_SECRET` with an independent, randomly generated value of at least
32 characters. Keep both values private and stable across restarts.

```sh
python -c "import secrets; f=open('.env','x'); print('POSTGRES_PASSWORD='+secrets.token_hex(24),file=f); print('JWT_SECRET='+secrets.token_hex(32),file=f)"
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
- The container runs `app.seed` before serving. It creates missing application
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

## Phase 1 walkthrough

Run this PowerShell example against the local Compose API. It stops at
preview. Keep the returned bearer and confirmation ID private.

```powershell
$base = 'http://127.0.0.1:8000/api'
$profile = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$auth = Invoke-RestMethod -Method Post -Uri "$base/eval/token" -ContentType application/json -Body $profile
$headers = @{Authorization = "Bearer $($auth.token)"}
Invoke-RestMethod -Uri "$base/restaurants/R001/menu" -Headers $headers
Invoke-RestMethod -Method Post -Uri "$base/cart/items" -Headers $headers -ContentType application/json -Body '{"dish_id":"D0001","quantity":1}'
$preview = Invoke-RestMethod -Method Post -Uri "$base/orders/preview" -Headers $headers -ContentType application/json -Body '{}'
$preview | Select-Object items,total,eta_minutes,requires_extra_approval,expires_at
```

### Identity and catalogue

- `POST /api/eval/token` accepts the competition profile and returns only
  `{"token":"…"}`. Each call creates a separate passwordless user and empty
  cart. Omitted budget defaults to INR 500. For regular accounts use
  `POST /api/auth/signup` with the profile, email and password (8–256
  characters), then `POST /api/auth/login` with email and password.
  Argon2id hashes passwords. The server verifies signed 24-hour JWTs and
  looks up the current profile for every authenticated request.
- Set `Authorization: Bearer <token>` on all remaining routes. Public account
  endpoints have per-process, per-peer minute limits of 120 for eval and 30
  each for signup/login. Review proxy identity and shared limits before scaling.
- `GET/PATCH /api/profile` supports diet, allergens, city, budget, address
  and paired lat/lng. Without coordinates, the city centre is used. Provide
  both coordinates to change the location or set both to null to reset it.
  Address text alone is not geocoded. A profile edit invalidates previews
  and clears spending overrides. Check the returned cart's `blocked_reason`
  and remove unsafe items or clear the cart.
- `GET /api/restaurants` and `GET /api/restaurants/{restaurant_id}/menu`
  apply profile and current order constraints. Optional query fields include
  `query`, `cuisine`, `diet`, `veg_only`, repeated `allergens`, `min_rating`
  (restaurant), `max_price`, `max_total`, `max_eta_minutes`,
  `min_spice_level`, `max_spice_level`, `limit` and `offset`.
  Search matches individual dishes before pagination. Sort by lowest ETA,
  highest rating, then ID. Closed menus show closed status and no available
  items. Delivery adds Haversine travel at 20 km/h rounded up to prep time.
  Catalogue allergen checks are a simulation, with no cross-contact guarantee.

### Cart and checkout

- `GET /api/cart`, `POST /api/cart/items` (increment), `PATCH/DELETE
  /api/cart/items/{dish_id}`, `POST /api/cart/swap` (old_dish_id, new_dish_id,
  optional quantity), `DELETE /api/cart` (reset items and request constraints).
  One restaurant, 1–100 units per dish. Updating quantity to zero removes it.
  Total equals the sum of database unit prices times quantities, without fees.
  ETA is the slowest dish's ETA.
- Search filters do not edit the cart. Persist request limits with
  `PATCH /api/cart/constraints` before adding items. Example body
  `{"max_total":300,"max_eta_minutes":30,"min_spice_level":3,"allergens":["soy"]}`.
  Omitted fields persist. Additional exclusions combine with profile allergens.
  An explicit `max_total` remains binding even with a separately acknowledged
  `{"budget_override":2500,"acknowledge_budget":true}`. Only submit an
  override after user approval. Clear it with `{"budget_override":null}`.
- `POST /api/orders/preview` returns a random ID valid for five minutes.
  Only its hash is stored. Each newer preview revokes the old one. Above
  INR 2,000, separately acknowledge the displayed amount and request another
  preview with `{"high_value_ack":true}`. The first ID cannot place an order.
  After final approval, send `{"confirmation_id":"…"}` to
  `POST /api/orders/place`. The server checks ownership, expiry, versions,
  constraints, current dish data and total under locks. It consumes the ID,
  snapshots the order and resets the cart in one transaction. An API caller's
  acknowledgement cannot independently prove human intent. Genie will enforce
  separate user turns in Phase 3.
- `GET /api/orders` and `GET /api/orders/{order_id}` use an accelerated clock.
  Status advances from PLACED to ACCEPTED, PREPARING, OUT_FOR_DELIVERY and
  DELIVERED at 8, 18, 35 and 60 seconds respectively.
  `POST /api/orders/{order_id}/cancel` accepts only the first two stages.

No public deployment or agent evaluation results are available yet.
