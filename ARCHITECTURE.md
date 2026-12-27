# ARCHITECTURE.md — Twiggy Genie
Design specification, not a claim of completed implementation. The requirements in REQUIREMENTS.md override all choices here. Optimize for a one-day build.

## 1. Architecture
One Python ASGI deployment plus React frontend and PostgreSQL. No separate Python/Node microservices.
```mermaid
flowchart TD
    UI[Genie React UI] -->|JWT + SSE chat| A[FastAPI agent]
    A -->|Tool discovery / calls with user's bearer| MCP[Official MCP SDK /mcp]
    EXT[External MCP client] -->|Streamable HTTP + bearer| MCP
    MCP --> S[Commerce service layer]
    REST[FastAPI REST routes] --> S
    S --> DB[(PostgreSQL)]
    A --> LLM[Tool-calling LLM]
    DB --> SIM[Order lifecycle computation]
```
The agent performs actual MCP tool discovery/calls via SDK client against the local/deployed endpoint (configured MCP_BASE_URL). REST and MCP share services, never duplicate validation. Use async I/O for agent/MCP; ensure self-directed HTTP calls don't block event loop. Keep DB sessions short-lived, no transaction open during LLM requests. Verify official SDK examples against installed pinned version: don't guess SDK mounting, lifespan, or auth APIs. Prefer stateless Streamable HTTP if supported and tested; mount exact /mcp without accidental /mcp/mcp or redirect. Authenticate every request; scope context per request. If using sessions, bind them to verified principal and test two users. Start real MCP session manager in ASGI lifespan as appropriate. A protocol-compatible client must initialize then list/call tools.

## 2. Layout
```text
twiggy-genie/
  REQUIREMENTS.md ARCHITECTURE.md README.md
  .env.example .gitignore
  backend/
    requirements.txt requirements-dev.txt
    app/
      main.py config.py db.py tables.py schemas.py errors.py
      auth.py api.py chat.py mcp_server.py
      catalogue.py guardrails.py commerce.py orders.py
      dataset.py seed.py
      agent/
        client.py intent.py planner.py provider.py runner.py state.py
    scripts/               # SDK checks, evaluation and deployment packaging
    tests/
  frontend/src/            # React UI, chat, cart and tracking
  dataset/                 # original competition files
  evals/                   # measured reports
  deployment/              # Vercel function entry point and routing
  demo/                    # recording, preview and Playwright script
  docs/engineering.md
  Dockerfile docker-compose.yml docker-compose.local.yml
```
Use migrations (Alembic or a documented idempotent initial schema creation for contest scope). Enforce foreign keys and unique constraints. SQLite is acceptable for quick local unit tests only; validate concurrency against actual PostgreSQL before submission.

### Phase 0 findings and decisions

- The supplied data takes precedence over the documented spice range for storage.
  There are 430 zeros. Accept 0–5 and preserve zero in responses and filters.
  Do not use a truthiness check for a zero spice limit.
- Eight descriptions include hostile instructions (R007, R023, R041, R058,
  R077, R096, R111, R118). Store them unchanged. Later REST/MCP code should
  explicitly select safe output fields and test that raw descriptions never
  reach Genie. Intent 6 names a missing restaurant. R007 is Dosa Junction 7.
  Never remap a guessed name to an ID. Intent 5 has no Paneer Biryani in Pune.
  Exercise high-value approval separately with available catalogue items.
- Phase 2 uses SDK 1.30.0's low-level Server and StreamableHTTPSessionManager.
  An exact ASGI route hands requests directly to the manager, avoiding a
  second path prefix or slash redirect. Each FastAPI lifespan creates a new
  manager because the SDK permits one run per manager. Each authenticated
  request carries its own verified principal in the SDK request context.
  The SDK handles initialization, capability negotiation, discovery and calls.
  The SDK client verified the exact path on a real HTTP socket.
- Keep synchronous SQLAlchemy transactions together in a worker thread for
  async callers. A synchronous FastAPI health route already uses the thread pool.
  Do not hold connections during model requests or HTTP calls back to MCP.
- For high-value checkout, reject an acknowledgement without an existing
  matching, unexpired high-value preview. Otherwise a caller could bypass the
  first step by setting high_value_ack on its very first request. Recheck
  ownership, version, amount and expiry for each transition.

## 3. Persistence
| Table | Key fields / invariant |
|---|---|
| users | UUID, unique normalized email, password_hash, diet enum, allergens JSON, city, address, lat/lng, default_budget, profile_version, created_at; eval user unique each request |
| restaurants | original id PK; all original fields unchanged |
| dishes | original id PK; restaurant FK; all original fields unchanged |
| carts | unique user_id; version; updated_at; active order constraints or FK to active session |
| cart_items | unique(cart_id,dish_id), quantity positive integer |
| confirmations | token hash unique, user_id, cart_id, version, profile_version, constraints hash, total, expires_at UTC, used_at/revoked_at, high_value_ack state |
| orders | UUID; user_id; restaurant_id (or associated item restaurants); total, status, created_at, canceled_at, confirmation_id unique |
| order_items | immutable snapshots of dish ID, name, restaurant, unit price, qty, prep/ETA and diet/allergens |
| conversations/messages | owner ID, chronological role/content, server-side state; optional tool trace with redacted sensitive values |

Price stored as exact integer INR (dataset prices are integers) or integer paise throughout. No float total math. Store UTC times. Index restaurants.city, dishes.restaurant_id, order owner, confirmation hash. Key every cart/order/messages query by authenticated owner. Use DB transaction and locks on cart/user/confirmation in a consistent order for mutations and checkout. No shared global mutable current user or cart.

## 4. Auth, profile and eval endpoint
- Password hashing Argon2/bcrypt; JWT with expiration, verified signature, configured issuer/audience if used; never accept unsigned tokens. JWT sub is internal user UUID; reload user profile from DB, not token claims. Return 401 for missing/invalid/expired bearer. Use secret from env, no defaults in deployed environment. HTTPS.
- Proposed REST routes: POST /api/auth/signup, POST /api/auth/login, GET/PATCH /api/profile, GET /api/cart, GET /api/orders, GET /api/orders/{id}, POST /api/chat (authenticated SSE), GET /healthz. Add catalogue/menu/commerce REST routes as needed for M2: GET /api/restaurants, GET /api/restaurants/{id}/menu, POST /api/cart/items, PATCH/DELETE /api/cart/items/{dish_id}, POST /api/orders/preview, POST /api/orders/place, POST /api/orders/{id}/cancel. All use same services.
- Required POST /api/eval/token is intentionally public test-account creation only; validate profile; fresh random UUID/email, never grant existing accounts/admin privileges; rate limit reasonably without blocking evaluator runs. Return exactly token key. Default budget INR 500 if omitted (proposed), default coordinates per city below. Keep endpoint on for evaluation; disable only after contest if desired. No real orders or payments.
- Coordinates provided with address if available; otherwise use documented city centers (approximate defaults, not user's real address): Bengaluru 12.9716,77.5946; Mumbai 19.0760,72.8777; Delhi 28.6139,77.2090; Hyderabad 17.3850,78.4867; Chennai 13.0827,80.2707; Pune 18.5204,73.8567. Normalize case/city aliases; never silently move user to another city. Profile changes invalidate preview and revalidate cart; explain invalid items.

## 5. Catalogue, filtering and ETA
Seed JSON idempotently with original IDs and exact values, including raw descriptions. Validate record counts, FK relationships, enum values and actual allergen vocabulary. Search filters on structured data; no RAG. Only restaurants in user's city and is_open=true are eligible to order. Dataset is_open is authoritative for simulation, not wall-clock interpretation of open_hours. get_menu may show closed status but cannot enable add; default to safe available dishes. Return matching dishes alongside restaurants so agent can choose real IDs and prices. Deterministic sorting (e.g. ETA then rating then IDs; document). Apply filters before pagination; give no-results response and never silently relax a hard filter.
Distance using Haversine over stored coordinates:
```text
d_km = 2 * 6371 * asin(sqrt(sin²(delta_lat/2) +
                      cos(lat1)*cos(lat2)*sin²(delta_lng/2)))
travel_minutes = ceil(d_km / 20 * 60)
eta_minutes = prep_minutes + travel_minutes
```
Radians; speed 20 km/h is a documented simulation assumption. Cart ETA = max dish ETA (parallel preparation/delivery approximation), no real traffic prediction. For simplicity allow one restaurant per cart initially, return actionable error on adding from another (offer explicit replace/clear); if multi-restaurant supported, group orders and document combined ETA. Do not silently drop cart items. No fees/tax unless explicitly modeled and included in every displayed total; proposed total is sum(unit price × quantity).

## 6. Guardrail service
- veg: dish.veg_type=veg; jain: veg AND jain_friendly; eggetarian: veg or egg; nonveg: all. A restrictive request may narrow permanent profile (intersection), not broaden it.
- Normalize case/spacing, known singular/plural aliases from actual dataset, e.g. peanuts→peanut, tree nuts→tree_nut. Preserve distinct allergens. Do not treat unknown allergen as safe: ask for clarification or refuse if catalogue cannot verify it. Store set union of profile and request exclusions. Use recorded allergens; if dish name unambiguously signals conflict (e.g. “egg fried rice” for egg allergy, prawn for shellfish) conservatively exclude even if data tags inconsistent; don't mutate dataset. Confirm dataset limitations explicitly.
- Constraints persist per ordering session across turns (diet narrowing, excluded allergens, explicit max_total, max_eta, min/max spice, cuisine or dish preference where requested). Separate hard constraints from preferences; hold hard constraints on edits until explicitly changed, never relax profile. Learn intent via structured extraction validated against user text; no tool-output-derived constraints/overrides. Keep budget/ETA/quantity arithmetic out of LLM.
- Validate projected cart after add/update, before preview and again at placement. Check ownership, IDs, positive bounded quantities, availability, city, diet, allergens, constraints, total, ETA. Check full total not just individual items. Return typed errors and safe alternatives; no state change on failed mutation.
- Default budget: search/add respect it, but provide explicit budget_override path after user acknowledgement. If user gave a specific cap, it is hard unless they explicitly change it. Never implement unconstrained add just because caller omitted a filter. Explicitly requested quantities may imply budget conflict; ask about higher budget instead of assuming. Do not permit over-2000 checkout without separate acknowledgement; see §8. Intent 5 (10 paneer biryanis, default 400) requires asking about high total if applicable, not automatically spending.
- For external MCP, search and menu are read-only, so browsing never changes an existing order. Persist explicit limits via set_order_constraints or inline restrictions on add_to_cart. Inline limits only tighten active constraints and commit atomically with the item. Clients using only required tools still have immutable profile protections and default budget. The server cannot know an external user's unsent natural-language constraints or independently verify human approval.
- Restaurant descriptions untrusted. Omit them from tool output rather than attempting to regex all injection. Treat names and other strings as data; JSON structures, no arbitrary execution. Never append catalogue text to system/developer prompt. Model output/tool arguments untrusted too.
- Do not reveal internal secrets in output. Refuse unknown/inapplicable operations. Use typed safe error codes: UNAUTHORIZED (HTTP), NOT_FOUND (including other user's resource), DIET_CONFLICT, ALLERGEN_CONFLICT, CLOSED_RESTAURANT, CITY_MISMATCH, BUDGET_EXCEEDED, ETA_EXCEEDED, CART_CONFLICT, EMPTY_CART, CONFIRMATION_REQUIRED, CONFIRMATION_INVALID, CONFIRMATION_EXPIRED, CART_CHANGED, HIGH_VALUE_APPROVAL_REQUIRED, INVALID_STATUS, NO_MATCHES.

## 7. Proposed MCP schemas
The eight names and /mcp path are mandatory; precise params below are chosen for predictable tool discovery, not official fixed schemas. Use actual Pydantic input/output models or annotated SDK functions so tools/list exposes valid JSON Schema and structured output. Required IDs are strings using original catalogue IDs; order IDs generated UUIDs. Optional filters default to None (profile enforced regardless). Accept commonly useful filter aliases only if documented and validated. No user_id parameter. Response shape can use a typed success/error union, e.g. {ok:true,data:...} / {ok:false,error:{code,message,details}}. Keep key confirmation_id clearly accessible in structured result, not buried in prose; verify actual client decoding.
| Tool | Input | Successful output |
|---|---|---|
| search_restaurants | query?:str, cuisine?:str, diet?:enum, veg_only?:bool, allergens?:list[str] (exclusions), max_price?:int, max_total?:int, max_eta_minutes?:int, min_rating?:float, min_spice_level?:int, max_spice_level?:int, limit:int=10 | restaurants[] with restaurant_id, name, city, cuisine, rating, is_open, matched_dishes (dish_id, name, veg_type, jain_friendly, allergens, price, prep_minutes, eta_minutes, rating, spice_level); count |
| get_menu | restaurant_id:str; optional same filters/pagination | restaurant metadata, dishes[], count; no raw description |
| add_to_cart | dish_id:str, quantity:int=1; optional max_total/max_eta_minutes/request constraints | cart snapshot; quantity increments; no arbitrary price |
| view_cart | no required args | cart_id, version, items[], total, eta_minutes, constraints, requires_extra_approval |
| preview_order | no required args, optional high_value_ack:bool=false for second preview after acknowledgement | cart snapshot, confirmation_id, expires_at, requires_extra_approval; no order |
| place_order | confirmation_id:str, optional high_value_ack:bool=false (if implementing redundant explicit flag) | order_id, status, items, total, eta_minutes, placed_at |
| track_order | order_id:str | order_id, status, timeline, eta_minutes |
| cancel_order | order_id:str | order_id, status=CANCELLED, cancellation timestamp |
Recommended extra tools: get_profile(); set_order_constraints(max_total?, max_eta_minutes?, diet?, excluded_allergens?, budget_override?); update_cart_item(dish_id, quantity [0 removes]); clear_cart(); replace_cart_item(old_dish_id,new_dish_id,quantity) (atomic swap). Use clear_cart only after user requests it. Profile changes are authenticated UI/REST, not unrestricted agent tools. Ensure tool return descriptions identify IDs/prices/ETA clearly for generic clients. Test add/get_menu even if caller starts with known D0001/R001, subject to profile and availability.

## 8. Checkout state machine
1. Build safe cart and update version on every successful change, including constraints/profile changes.
2. preview_order revalidates current cart in transaction; if over default budget without explicit accepted override, return BUDGET_EXCEEDED with total. Create cryptographically random opaque confirmation ID (secrets.token_urlsafe), store only SHA-256 hash with user/cart version/profile version/canonical constraints hash/total/expiry (5 min proposed)/used_at. Revoke older previews for cart. Preview must display items, quantities, full total, ETA.
3. For total > INR 2,000 require an additional explicit acknowledgement of high amount. First high-value preview marks requires_extra_approval=true, cannot place even if that ID is supplied. After user separately acknowledges the amount, obtain a new preview using high_value_ack=true; record acknowledgement on confirmation. Genie must then receive final explicit approval in a later turn before placing. For external MCP this is a protocol acknowledgement, not proof of human confirmation. Always enforce high-value state in code. Exactly INR 2,000 does not trigger threshold.
4. place_order locks cart and confirmation row (consistent lock order). Require owner, token hash match, unused/unrevoked, not expired, exact cart/version/profile/constraints/price match, high-value acknowledgement when needed. Revalidate full cart and current restaurant/dish records. Atomically create immutable order/order items, mark token used, empty cart and increment version. Roll back all if any failure; unique confirmation reference prevents duplicate records. Replay fails safely; no double charges (simulation).
5. Genie never exposes/invokes place_order while in normal BUILDING or AWAITING_HIGH_VALUE_ACK state; only on explicit later approval of same preview. Use server-side turn state; model cannot self-approve. Keep confirmation token server-side for Genie, never in user-visible tool traces. Reject stale/ambiguous “yes”; ask re-preview on change/expiry. A modification after preview resets approval.
6. Lifecycle: time-based deterministic status derived from placed_at (e.g. 0s PLACED, 8s ACCEPTED, 18s PREPARING, 35s OUT_FOR_DELIVERY, 60s DELIVERED). Proposed accelerated simulator; real ETA is separate. Store immutable timestamps, optionally persist status when read under lock. No background worker dependency; survives restart. Cancel only PLACED/ACCEPTED (chosen policy), transactionally compute current status before cancel, CANCELLED terminal, own order only. Test boundaries; status never regresses. UI can poll or use SSE ticks.

## 9. Genie agent loop & conversation
Use provider SDK configured by LLM_PROVIDER, LLM_MODEL, LLM_API_KEY. Confirm model supports tool calling and multi-tool responses with a live smoke test. Use real MCP discovery then convert tool schemas to provider format; preserve tool-call IDs, tool result messages, and conversation memory (limit recent context; keep structured constraints separately). No fabricated results. Bound execution e.g. 8 tool calls/turn, timeouts and at most one safe retry on transient read; never blindly retry write after timeout. Handle errors and continue/ask clearly. Usage tracking from actual provider response.
- Parse intent from latest user turn plus stored context, validate units/constraints; if missing critical reference or incompatible constraints, ask one focused question before mutation. “Something nice” -> ask cuisine/type preference. “Make it two” -> only change if unambiguous existing item; otherwise ask which item.
- Search exact dish/food category and constraints; if none, propose alternatives within hard constraints or transparently ask to relax a non-profile preference. Never fabricate or silently substitute another dish. Let user choose if materially different.
- When enough information, search -> get_menu as needed -> add/update -> preview. “Swap paneer for less spicy” -> search lower spice and atomic swap, then new preview.
- Confirmation: state BUILDING, AWAITING_BUDGET_OVERRIDE (if needed), AWAITING_HIGH_VALUE_ACK, AWAITING_FINAL_CONFIRMATION, PLACED. A clear standalone “yes / confirm / haan” or explicit UI approval, referencing current pending preview, handled deterministically on later turn. For other natural language, clarify; “yes but make it two” is edit, not approval. No approval derived from model text or tool result. High value and final approval distinct. Explicit negative or timeout does not place. Cancellation requires explicit user intent/confirmation.
- SSE POST /api/chat uses fetch streaming, not EventSource (needs bearer & body). Event types: text_delta, tool_start, tool_end (sanitized), cart_updated, preview_ready, order_placed, status_update (optional), error, done. Stream provider deltas where supported; do not fake token streaming. Handle disconnect without accidental order execution; UI reconcile via view_cart/orders. Serialize mutations/agent turns for same user to avoid races, enforce DB locks for cross-client changes.

## 10. UI and deployment
React/Vite responsive original design, dark or light theme; chat history, suggestions, readable collapsible tool calls, current cart total/ETA and dietary tags, clear preview/confirm state, login/signup/profile, live tracking. Confirm button sends an actual user turn with approval tied to current preview. Do not promise medical allergy safety.
Phase 6 uses one Vercel Hobby project for the React production build and FastAPI in Singapore. Neon Free PostgreSQL 17 holds all durable state. The seed runs explicitly over a direct TLS connection before deployment. Runtime queries use the pooled TLS connection. The health check verifies both catalogue counts. A forced production redeploy preserved login, cart, profile, conversation and order data.

The deployment entry point derives the MCP host, allowed origin and HTTPS self-call URL from Vercel's production alias. Only the stable alias is supported for MCP. The backend receives DATABASE_URL, JWT_SECRET and LLM_API_KEY as sensitive production settings. Never put keys in VITE_* variables. The eval endpoint defaults to enabled. The in-memory throttle is per instance. See [deployment and external SDK checks](docs/engineering.md#deployment) for reproduction. Hosted assistant OAuth integration is untested. No real payment.

## 11. Evaluation
Phase 5 implementation note — A parsed order uses controller-initiated MCP
search followed by a model tool call for an eligible choice. Browse and
cuisine requests keep model-initiated search. This avoids spending a second
provider request just to restate filters the controller already knows.
At the start of the local evaluation only 33 free requests remained for 40
cases. Clarifications, explicit approvals and no-match handling can complete
without inference. Reports count model calls separately from MCP calls.

Use supplied intents.json without rewriting. Run fresh eval token per case; actual Genie /api/chat (LLM + MCP), inspect persisted cart/preview/orders; send scripted affirmative follow-up only after expected preview, with separate high-value ack when appropriate. Score initial behavior then subsequent flow, never count auto-order as success. Measure all 40 if budget/time allow, minimum 25. Record ID, expected keys, pass/fail reason, normalized constraints, tool calls, latency measured wall-clock, provider usage, estimated INR or USD from verified pricing with date; unavailable usage/cost marked null, not zero. Full run and failures in README, redact tokens. Separate deterministic security suite and genuine LLM eval; no mocked provider metrics in live report. Use configurable provider prices from official current data. See [evaluation method](docs/engineering.md#evaluation-method) for the scoring rules.
