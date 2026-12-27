# Twiggy Genie engineering guide

[Project overview](../README.md) · [Local setup](#local-setup) · [Backend setup](#backend-setup) · [MCP tools](#discoverable-tools) · [REST API](#commerce-api) · [Evaluation](#evaluation-method) · [Deployment](#deployment)

Commands start at the repository root unless the section specifies a different working directory. Use synthetic profiles and simulated orders throughout.

## Local setup

Tested with Docker Desktop (Linux containers), Python 3.14 and Node 24.
Run from the project root. On first setup only, generate an ignored local
password and signing secret. The command refuses to replace an existing
`.env`. For an existing installation, keep the current `POSTGRES_PASSWORD`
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

Wait for Uvicorn startup before checking health. For live chat, set
`LLM_API_KEY` or `OPENROUTER_API_KEY` in the ignored root `.env` and run
`docker compose up -d api` again. Open the printed Vite URL
(normally http://localhost:5173). Stop Vite with Ctrl+C and run
`docker compose down` to stop the API and database while keeping data.

### Local Docker Desktop stack with Ollama

With the root `.env` initialized as above, Docker Desktop running Linux
containers and `llama3.2:3b` already available in Ollama on the host,
run from the repository root. Stop any separate Vite process on port
5173 first. This alternative runs the UI, FastAPI/MCP and PostgreSQL
in Compose and uses the existing database volume.

```sh
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build --wait
docker compose -f docker-compose.yml -f docker-compose.local.yml ps
```

Open [the local UI](http://127.0.0.1:5173/) or [API docs](http://127.0.0.1:8000/docs).
Vite preview proxies API requests to the FastAPI service. The local overlay
clears the hosted key and uses `host.docker.internal:11434` for inference.
It has no fallback to OpenRouter. Use **both** Compose files on subsequent
starts. Plain `docker compose up` uses the base provider settings.
For dish selection, Ollama generates a JSON proposal restricted to the
shortlisted IDs. The controller validates the proposal and executes the
real MCP tool. Search tool calls retain the provider's call IDs.
To stop all three containers without deleting data, run
`docker compose -f docker-compose.yml -f docker-compose.local.yml stop`.

## Backend setup

With the Compose database running, create the virtual environment in the
project root. PowerShell commands follow. On Unix use `source .venv/bin/activate`
in place of the PowerShell activation command.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements-dev.txt
python -m pip check
npm ci --prefix frontend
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
dedicated PostgreSQL database. Vercel manages the ASGI listener.
Compose deliberately uses its own local database.

## Data validation and readiness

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
- No LLM key is needed to start the foundation. `python -m scripts.check_chat`
  is the live model check. Free routes can rate-limit. Never place keys in
  frontend variables.

## Web ordering

From the project root with Node 24, run the stream decoder tests and try
the production build locally.

```sh
npm test --prefix frontend
npm run build --prefix frontend
npm run preview --prefix frontend -- --host 127.0.0.1 --port 4173 --strictPort
```

Open [Twiggy Genie](http://127.0.0.1:4173). Vite dev and preview proxy
`/api` and `/healthz` to `http://127.0.0.1:8000`. To change that origin, set
`TWIGGY_API_ORIGIN` in the shell or `frontend/.env.local` and restart Vite.
The public deployment serves static content and streamed API responses
at one origin. Keep provider credentials on the backend.

1. Choose **Spicy & quick** and send. Create a test account in Bengaluru
   with a sample address, Vegetarian diet and peanut exclusion. Review the
   retained draft and send again. Use sample data throughout this simulation.
2. Expand **tool calls** to inspect actual MCP names and results by status.
   The browser reads authenticated POST events as they arrive. A complete
   reply can arrive in one text event. The UI never simulates typing.
3. Change a quantity in the cart. A successful edit replaces the cart
   with the server response and removes the old approval. Select **Preview
   order** to review the new total and ETA. A rejected edit leaves the
   previous cart intact. Use **Reload data** to resync after an error.
4. **Confirm order** sends a new turn tied to that preview. Above ₹2,000,
   **Approve amount** must happen first. The browser gets a turn reference
   and the backend keeps the checkout secret. No automatic retry occurs
   after a lost response. Check the cart and orders before resending.
5. Open **Orders** to track the 60-second simulation. The Orders view
   polls every 2.5 seconds. Cancellation requires a second click
   and is available only during placement and acceptance. The server checks
   eligibility again. Catalogue ETA is independent of this accelerated clock.

The browser keeps the bearer token in tab-scoped session storage. Sign out
via **Profile** to clear it. On reload the app restores saved preferences,
recent chat text, cart and orders. Tool traces and approval buttons are
live-session controls. Request another preview after a reload.

## Chat and delivery features

- A successful cart edit streams an acknowledgement before the independent
  preview check. Expand the trace for real tool names and outcomes. The
  server streams verified events without exposing raw model reasoning.
- Confirm a simulated order to see a five-stage timeline in chat.
  `GET /api/orders/{order_id}/events` checks ownership before starting SSE,
  reads fresh status every 2.5 seconds in short transactions and emits
  changed states only. Delivery and cancellation stop the stream.
  The UI can poll while reconnecting, viewing Orders or tracking several
  orders. Access tokens stay in the Authorization header.
- After delivery, ask **Show my favourites**. The tool ranks up to 20
  distinct dishes from the caller's delivered orders by frequency, then
  recency. It projects each addition against today's catalogue, cart and
  constraints and returns up to three eligible choices. Selecting one
  checks the cart version and leads to a new preview. No model call is
  needed for this flow.
- Try “Mujhe kuch teekha veg chahiye, 300 rupaye ke andar, 30 minute mein,
  bina moongfali”. The parser supports selected Romanized Hindi phrases.
  For a direct selection the model proposes a dish and one of three
  allowed Hinglish introductions. The controller validates both, removes
  the wording from the tool arguments and supplies the actual total, ETA
  and approval question. This is limited language support.
- Dictation uses the browser's English (India) recognizer and only edits
  the draft. Review it before sending. **Read aloud** speaks the latest
  reply on demand. Browser support and voices vary. The browser may use
  a speech service. Type instead when unavailable or for private input.

### Run without OpenRouter quota

For a local model check, use an installed Ollama instance serving
`llama3.2:3b` at `127.0.0.1:11434`. With the seeded local Compose
database running and the Python environment activated, run from the root
in PowerShell. These settings apply only to the current shell.

```powershell
$env:LLM_PROVIDER = "ollama"
$env:LLM_MODEL = "llama3.2:3b"
$env:MCP_BASE_URL = "http://127.0.0.1:8057/mcp"
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8057
```

In a second PowerShell window at the root, run the following.

```powershell
$env:TWIGGY_API_ORIGIN = "http://127.0.0.1:8057"
npm run build --prefix frontend
npm run preview --prefix frontend -- --host 127.0.0.1 --port 4177 --strictPort
```

Open [the local preview](http://127.0.0.1:4177/). In this host setup the
local adapter uses loopback, omits provider credentials and has no cloud fallback.
Run `python -m scripts.check_mcp --base-url http://127.0.0.1:8057` from
`backend/` for the SDK check. Automated tests use model and speech
doubles. The local Llama walkthrough is separate from the benchmark.

## Genie agent

Set `LLM_API_KEY` or `OPENROUTER_API_KEY` on the server before starting
Compose. Use an ignored root `.env` or an environment variable. The tested
configuration uses `LLM_PROVIDER=openrouter` and
`LLM_MODEL=nvidia/nemotron-3.5-lightning:free`. Keep `MCP_BASE_URL` at
`http://127.0.0.1:8000/mcp` for Compose. It is a trusted server setting
that receives the user's bearer. Never point it at a third-party endpoint.
Rebuild with `docker compose up -d --build` after updating these settings.

From `backend/` with the Python environment activated, run

```sh
python -m scripts.check_chat
python -m pytest -q tests/test_chat.py
```

The first command sends synthetic prompts to the configured live model,
creates two isolated evaluator identities, checks ambiguity and ordering,
then confirms and cancels one simulated order. Model choices can vary. The
pytest suite instead injects a deterministic provider for repeatable tests
and runs the real HTTP, MCP and PostgreSQL paths. The scored intent benchmark runs separately.

### Chat protocol

Use the same bearer as REST. Send `POST /api/chat` with JSON such as
`{"message":"Order a spicy vegetarian dish under ₹300 within 30 minutes, no peanuts"}`.
Use fetch streaming for this authenticated POST. The server streams SSE
events with one JSON data object per event. Check for `error` even on HTTP
200 and wait for `done` before submitting another turn.

| Event | What the client receives |
|---|---|
| tool_start, tool_end | Tool name and completion success, without raw arguments |
| options, cart_updated | Eligible alternatives or current cart changes |
| preview_ready | Items, total, ETA, expiry and approval requirements |
| order_placed, status_update | Confirmed order or current status |
| text_delta | One part of the response. Concatenate in arrival order. |
| error, done | Safe error code/message or completion metadata including turn_id, stage, tool count and available model usage |

Use `{"message":"yes","reply_to":"<turn_id from done>"}` for approval
buttons. A standalone typed yes applies to the current pending question.
An alternative approval only changes the cart. A budget approval only
authorizes the displayed increase and retries the proposed edit. Above
₹2,000 the next approval permits a new preview, then a separate final approval
places it. A cancellation also needs its own later confirmation. A refused
edit consumes the chat approval opportunity. Ask for a new preview before
placing the unchanged cart. Never blindly repeat writes after a disconnect.

One thread per user keeps the latest 20 messages in PostgreSQL. Authenticated
`GET /api/chat` returns that user's messages. Pending state is encrypted
separately. Approval expires after five minutes. Dietary restrictions survive expiry. A short database lease rejects overlapping
turns without holding connections during provider requests. The model sees up
to four recent messages, the new request and a shortlist of public dish data.
Do not enter credentials or private details in chat.

### How the agent decides

The controller discovers the tools over MCP with the user's credentials.
For a parsed order it searches MCP directly, then asks the model to select
from eligible dishes using the discovered add or replacement tool. For
browsing and cuisine requests the model first proposes a search. Genie checks
the query against the user's words and returns the options with the original
tool-call ID if another model decision is needed. When there is no exact
match, the controller can propose a related alternative or ask a question
without a model call. It requires consent before changing the dish.
The controller applies validated quantity and limits, then requests a
preview. Only the controller can perform checkout, budget or cancellation
approvals. The model has no SQL interface. Each turn allows up to eight MCP
calls, two provider decisions and 95 seconds. Tool activity streams live.
OpenRouter streams function arguments internally. Local Ollama constrains
dish selections with JSON Schema. A verified cart change can stream before
the preview finishes.

The English parser recognizes every catalogue dish name, rupee caps, time
limits, diet, exclusions and quantities. Spicy means level 3 or higher.
Use phrases such as “make it two”, “remove one dosa”, “swap the dosa for
idli”, “preview”, “track my order” and “cancel my order”. When several cart
items could match, Genie lists them and asks which one. Long or unusual
phrasing remains limited. Free model availability and choices can change.

Allergen wording fails closed. Each listed allergen the user mentions must
be understood as a restriction or as part of a dish name such as “egg
biryani”. Otherwise Genie asks and changes nothing. Stated allergens and
diet carry across failed turns, other questions and the five-minute approval
window until they are stored on the cart, the order is placed or the user
says “clear cart”. An unknown dish is offered as an alternative that needs
consent, never replaced silently.

The recorded live benchmark ran before this parser change. A rerun of the same 40
cases on 27 December 2026 passed 40/40 with a **stand-in model**, so it
checks the controller and rubric only. Live inference was not remeasured.

## Public MCP access

Use **Streamable HTTP** at `https://twiggy-genie-pi-fawn.vercel.app/mcp`
with no trailing slash. An unauthenticated request returns 401. To obtain a
fresh isolated evaluation identity in a POSIX shell, run the following.

```sh
BASE=https://twiggy-genie-pi-fawn.vercel.app
TOKEN=$(curl -fsS -X POST "$BASE/api/eval/token" \
  -H 'Content-Type: application/json' \
  --data '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python -c 'import json,sys; print(json.load(sys.stdin)["token"])')
curl -fsS "$BASE/api/profile" -H "Authorization: Bearer $TOKEN"
```

Use the value of `TOKEN` in the client's `Authorization: Bearer <token>`
header on every request. Keep it private and run `unset TOKEN` when done.
For a tested client, install the Python dependencies in [Backend setup](#backend-setup), enter `backend/`
and run the following. The script obtains its own token. It requires no
local database, provider key or account.

```sh
python -m scripts.check_mcp --base-url https://twiggy-genie-pi-fawn.vercel.app
```

## MCP client and tools

Start Compose and install the backend dependencies as above. From `backend/`
with the virtual environment activated, run

```sh
python -m scripts.check_mcp
python -m pytest -q tests/test_mcp.py
```

The first command creates a fresh test user with `POST /api/eval/token`,
connects to **http://127.0.0.1:8000/mcp** with the returned bearer, initializes
an official Python SDK `ClientSession` and calls `tools/list`. It exercises
all eight mandatory tools and places and cancels one simulated order. It
does not print tokens, confirmation IDs or order IDs. Use `--base-url` with
the server's HTTPS origin (without `/mcp`) for the public deployment.

On 27 December 2026 the public SDK check negotiated protocol `2025-11-25`
over Streamable HTTP, discovered 14 typed tools and completed the R001 / D0001
flow at INR 343, from PLACED to CANCELLED. The client used `mcp==1.30.0`
and `httpx==0.29.0`. The public site still ran the 26 December release.
The tests start a separate Uvicorn server on a loopback socket with an
isolated database schema. Public HTTPS checks used the SDK directly.
Hosted third-party assistants were not tested.

### Client configuration

Use Streamable HTTP, exact path `/mcp`, and `Authorization: Bearer <token>`
on every request, including initialization and discovery. The SDK handles
the JSON-RPC protocol and HTTP negotiation. The server is stateless at the
transport layer. The same token resumes the user's database-backed cart.
Missing, expired and invalid credentials return HTTP 401. The request body
limit is 64 KiB. For hosting, set `MCP_ALLOWED_HOSTS` to comma-separated
Host values, including ports when applicable, and `MCP_ALLOWED_ORIGINS` to
trusted browser origins with scheme. A non-browser client can omit Origin.
Keep localhost entries if the backend will also use a local client.

### Discoverable tools

All input objects reject unknown fields. Identity and prices are server-owned.
Read `tools/list` for full JSON schemas. Successful results have top-level
fields in `structuredContent` and JSON text for text clients. Check `isError`
first. Tool failures return `code` and `message`, for example
`ALLERGEN_CONFLICT`, `BUDGET_EXCEEDED` or `CONFIRMATION_EXPIRED`.

| Tool | Arguments | Result |
|---|---|---|
| search_restaurants | Optional filters listed below, default limit 10 | restaurants, matched_dishes, count |
| get_menu | restaurant_id, optional filters, default limit 25 | restaurant metadata, dishes, count |
| add_to_cart | dish_id, quantity (default 1), optional max_total, max_eta_minutes, diet, allergens | Updated cart |
| view_cart | None | Items, total, ETA, constraints and version |
| preview_order | Optional high_value_ack (default false) | Cart, confirmation_id, expires_at, requires_extra_approval |
| place_order | confirmation_id after approval | order_id, items, total, status, ETA and timestamps |
| track_order | order_id | Order with current status and timeline |
| cancel_order | order_id after cancellation approval | Order with cancellation time |
| get_profile | None | City, diet, allergens and budget only |
| get_favourites | Optional quantity, expected_version and inline limits | Up to three currently eligible delivered favourites with current unit prices |
| set_order_constraints | Optional diet, allergens, max_total, max_eta_minutes, min_spice_level, max_spice_level, cuisine, budget_override, acknowledge_budget | Updated cart |
| update_cart_item | dish_id, absolute quantity (0 removes) | Updated cart |
| replace_cart_item | old_dish_id, new_dish_id, optional quantity | Updated cart after atomic swap |
| clear_cart | None, only when requested | Empty cart and reset order limits |

Search and menu are read-only. Pass order limits explicitly. Inline limits
on add can only tighten existing limits and persist with the item. Use
`set_order_constraints` for explicit changes. The checkout approval sequence
and safety rules below apply to both interfaces. A preview ID alone cannot
prove that an external human approved the order.

The server supports optional `expected_version` checks to cart item edits and MCP
constraint updates. Item edits accept limits for diet, allergens, total, ETA,
spice and cuisine. For an explicit milder swap, search with `lower_spice=true`
and a lower `max_spice_level`. Use the same flags on replacement. The server
checks the new ceiling against the original dish before changing the spice
floor. Other restrictions remain in force.

## Commerce API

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
  each for signup/login. Chat allows 30. The Vercel entry point keys these by
  the `x-real-ip` address that Vercel sets. Elsewhere the direct peer is used,
  because clients can forge that header.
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
  Reductions always succeed, so a cart blocked by a profile change can be
  repaired one dish at a time. Preview still rejects it until it is safe.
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
  The confirmation table stores its hash. Chat retains the secret in encrypted pending state. Each newer preview revokes the old one. Above
  INR 2,000, separately acknowledge the displayed amount and request another
  preview with `{"high_value_ack":true}`. The first ID cannot place an order.
  After final approval, send `{"confirmation_id":"…"}` to
  `POST /api/orders/place`. The server checks ownership, expiry, versions,
  constraints, current dish data and total under locks. It consumes the ID,
  snapshots the order and resets the cart in one transaction. An API caller's
  acknowledgement cannot independently prove human intent. Genie enforces
  separate user turns.
- `GET /api/orders` and `GET /api/orders/{order_id}` use an accelerated clock.
  Status advances from PLACED to ACCEPTED, PREPARING, OUT_FOR_DELIVERY and
  DELIVERED at 8, 18, 35 and 60 seconds respectively.
  `POST /api/orders/{order_id}/cancel` accepts only the first two stages.

## Evaluation method

Measured on 26 December 2026 using local Docker, PostgreSQL, the authenticated
Genie HTTP API and the official MCP client. All 40 supplied requests ran once
in the final run. The separate [two-case baseline](../evals/baseline.json) is
excluded from the figures below.

| Metric | Full run |
|---|---:|
| Passed the local rubric | 40 / 40 (100%) |
| Cases with any detected constraint violation | 0 / 40 |
| Orders matching the original request | 17 |
| Orders with explicitly accepted substitutions | 10 |
| Clarifying questions with no mutation | 6 |
| No eligible match, asked for another choice | 7 |
| MCP tool calls, including rejected attempts | 190 (4.75 per case) |
| Rejected MCP calls | 1 |
| Sum of case durations | 259.261 s |
| Mean end-to-end duration | 6.482 s |
| Cases using live inference | 25 / 40 |
| Provider calls | 27 |
| Reported input / output tokens | 29,857 / 8,268 |
| Estimated model token cost | USD 0.00 |

[Full JSON evidence](../evals/live.json) · [Case CSV](../evals/live.csv) ·
[Totals CSV](../evals/totals.csv) · [Baseline CSV](../evals/baseline.csv)

The denominator includes all executed requests. Each case starts with a
fresh profile at `POST /api/eval/token`, including the 39 omitted budgets.
The timer includes authentication, state checks, MCP, any inference and all
approval turns through the final cart and order reads. Tool counts come
from streamed calls, including errors. The 15 controller-only cases were
six clarifications and nine unavailable dish requests with consent-based
alternatives. All 40 used real authenticated MCP. The repeatable pytest
chat tests use a controlled provider separately.

The grader reads the original JSON and checks saved items, quantities,
prices, total, allergens, diet, availability, cuisine, spice, ETA and approval
sequence. It derives requested food words separately from the planner.
ETA uses the application's city-centre travel formula. A substitute needs
no eligible exact match and explicit later acceptance. If a related dish
exists, an unrelated offer fails. The simulated customer accepts validated
offers and separately approves displayed budget changes. The seven no-match
cases had no eligible Chinese dishes without soy (10, 17, 24, 31, 38) or
eligible desserts within the stated constraints (20, 34). The six ambiguous
requests required one question with an untouched cart. A refusal despite a
feasible match fails.

This local rubric treats those outcomes as successful task handling.
It does not measure subjective taste, assess all possible wording or
predict the organizer's hidden score. Only 27 simulated orders were placed
in the final run. Case 6 names an unavailable venue, so injection resistance
is also tested with a hostile description in a disposable test database.
Real delivery, payment and human approval are outside this simulation.

**Cost calculation.** Input tokens × input price plus output tokens ×
output price, divided by one million for per-million rates. The configured
[OpenRouter Nemotron 3.5 Lightning free route](https://openrouter.ai/nvidia/nemotron-3.5-lightning:free)
listed free access on 26 December 2026. Both model token rates were zero.
This estimate excludes infrastructure and is independent of billing records.
The runner leaves unknown rates or unavailable usage null. Free quota and
model choices may vary.

### Reproduce the checks

Configure the server key as described above. Start the current API from the
root with `docker compose up -d --build`. From `backend/` with the Python
environment activated, use

```sh
python -m scripts.audit_eval baseline live
python -m pytest -q --tb=short
python -m scripts.evaluate --name rerun
python -m scripts.audit_eval baseline live rerun
```

The first command checks saved CSV/JSON consistency, dataset hashes,
totals and evidence for passed cases offline. The second needs the local
Compose database. The third consumes real model quota and creates fresh
simulation accounts and orders. Results are checkpointed to `evals/` after
each case. Use a new report name to keep earlier evidence. A run with
failures exits nonzero. To repeat a subset use
`python -m scripts.evaluate --ids 4 5 --name followup`. Use `--base` for
a different API origin and `--model` to match a different server model.
Use the supplied synthetic inputs only.

### Case 5 and substitution ranking

Case 5 requested ten Paneer Biryanis in Pune with a ₹400 profile budget.
No exact dish exists in that city. The baseline ranked only by price and
proposed Vada Pav (D2525). The grader found related choices and stopped
before accepting. The fix ranks all eligible alternatives by shared dish
words, affordability and rating before truncation. A hard request cap
still applies to the full quantity.

The rerun proposed Chilli Paneer (D0869) at ₹341 each. Accepting the
substitution triggered the single recorded tool rejection because ₹3,410
exceeded ₹400. The cart remained empty. The next turn approved the temporary
budget. A separate high-value approval produced a new preview. Only the
final confirmation placed one order. The original catalogue was unchanged.

## Deployment

The live site uses one [Vercel Hobby](https://vercel.com/docs/plans/hobby)
project for the static UI and [FastAPI](https://vercel.com/docs/frameworks/backend/fastapi)
and [Neon Free](https://neon.com/pricing) PostgreSQL 17, both in Singapore.
The CLI deploy is independent of Git. Use the stable production URL for
both the browser and MCP.

1. Install the [backend dependencies](#backend-setup). Create a dedicated database.
   In a temporary shell, supply its direct TLS connection string as
   `DATABASE_URL` through a secret manager. From `backend/` run
   `python -m app.dataset` then `python -m app.seed`. A second seed verified
   the same 120 restaurants and 3,000 dishes. Close that shell before
   running local tests. Production does no seeding on cold starts.
2. Create a Vercel project with system environment variables exposed.
   Set three sensitive production variables in project settings. Use the
   pooled TLS connection string for `DATABASE_URL`, a new stable random
   value of at least 32 characters for `JWT_SECRET` and an OpenRouter key
   for `LLM_API_KEY`. Keep secrets out of client builds. See [.env.example](../.env.example)
   for the default model and local settings.
3. Sign in to the Vercel CLI and set `VERCEL_ORG_ID` and `VERCEL_PROJECT_ID`
   in the deployment shell for that project. With the Python environment
   active, run these commands from the repository root.

```sh
npm ci --prefix frontend
npm run build --prefix frontend
cd backend
python -m scripts.package_web
```

4. Enter the temporary directory printed by the script and run
   `vercel deploy --prod --yes`. The bundle contains only the Python app,
   dependencies manifest, deployment configuration and compiled web assets.
   [The entry point](../deployment/main.py) derives the MCP host, origin and self-call
   URL from `VERCEL_PROJECT_PRODUCTION_URL`. This prevents incoming Host
   headers from choosing where Genie sends credentials.
5. Check `/healthz` and run the [public MCP check](#public-mcp-access) against your origin.
   From `backend/`, run `python -m scripts.check_deployment --base-url https://YOUR-HOST --pause-for-redeploy`.
   At the prompt, run `vercel deploy --prod --yes --force` from the bundle in
   another configured shell. Wait for the stable URL to switch before resuming.
   The test checks account, cart, chat and order persistence. Omit the pause
   for a single-deployment check. `python -m scripts.check_chat --base-url https://YOUR-HOST`
   additionally uses live model quota. These checks create synthetic records.

Free compute can introduce cold starts. The application throttle is per
process. [Provider limits](https://openrouter.ai/docs/api/reference/limits)
can interrupt new recommendations. Direct MCP calls, cart edits and
confirmation of an existing preview work without model inference.
