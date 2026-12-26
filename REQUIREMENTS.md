# REQUIREMENTS.md — India AI Open / Twiggy Genie
Source: user-supplied Round 2 brief and supplied Twiggy dataset README. This document separates mandatory contest requirements from project implementation choices. The competition brief takes precedence.

## Problem
Twiggy is a simulated food-delivery app in six Indian cities. Build (1) commerce backend, (2) authenticated remote MCP server, (3) Genie web chat agent using the same MCP tools as external AI assistants. Example: “order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian.” The result must obey constraints and require confirmation.

## Fixed evaluator contract
- GitHub repository **public**, created after the brief unlocks.
- `POST /api/eval/token` accepts JSON:
```json
{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}
```
Diet enum exactly `veg | jain | eggetarian | nonveg`. Every call creates a **fresh user** with the submitted profile and returns `{"token":"…"}`. Token is usable as MCP bearer token. Do not require registration, an existing token, a secret evaluator header or another step on this endpoint. Support omitted budget for dataset intents via a documented default; exact contract above remains valid.
- MCP endpoint `/mcp` over Streamable HTTP, bearer authenticated per user. Required discoverable tools, exact names:
  - search_restaurants
  - get_menu
  - add_to_cart
  - view_cart
  - preview_order (returns confirmation ID)
  - place_order (requires that ID)
  - track_order
  - cancel_order
- Typed inputs and outputs. Original order ID/restaurant ID/dish ID must be returned and accepted in relevant calls. Tool argument names beyond confirmation_id and dataset IDs are proposed in ARCHITECTURE.md, not specified by the brief; keep intuitive and documented.
- Hidden tests connect to MCP and run 15 tasks including allergy, budget and prompt-injection traps. Actual hidden tasks are unknown.

## Mandatory acceptance criteria
| ID | Requirement | Acceptance evidence |
|---|---|---|
| M1 | Sign up/login; address, dietary profile, allergens, default budget; user-owned carts/orders | Two users; isolated access; profile persists; invalid bearer rejected |
| M2 | Restaurant/dish search (cuisine, veg, price, rating, ETA = prep + distance travel), menus, carts, simulator; closed restaurant cannot take orders | Dataset seeded, filters validated, closed add/checkout rejected, order advances PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED |
| M3 | All eight typed MCP tools, remote per-user auth; real client; no place without valid unexpired preview ID | Inspector or Python SDK client over HTTP; negative auth and confirmation tests |
| M4 | Genie uses same MCP tools; multi-turn quantity and swap; asks one clarifying question if ambiguous; shows preview and waits for yes | Real LLM chat + MCP trace, fresh turn approval, no premature order |
| M5 | Code-level allergen/diet checks, additional approval above ₹2,000, ignores restaurant prompt injection | Adversarial integration tests, not only prompts |
| M6 | Script runs at least 25 sample intents end to end; reports task success, constraint violations, mean tool calls, latency, cost; README results | Actual run artifact and reproducible command; target all 40 |

## Good to have / bonus, only after mandatory gates
G1 streaming replies & readable tool calls; G2 preference memory from past orders; G3 live status update in chat using SSE/WebSocket. Bonus: voice input/output, Hinglish, shared-link group orders, time/weather recommendations. Prioritize streaming and tracking; do not jeopardize requirements with optional work. No assumed bonus-point allocation.

## Dataset (provided archive)
Original archive: 1797832421911-twiggy_genie_v1.zip
Source URL: https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip
Expected extracted directory twiggy_genie_v1/ with six files (README.md, restaurants.json/.csv, dishes.json/.csv, intents.json).
- 120 restaurants across Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune; IDs R001–R120.
- Restaurant fields: id, name, city, cuisine, description, lat, lng, rating, open_hours, is_open, price_band.
- 3,000 dishes, 25 per restaurant; IDs D0001–D3000.
- Dish fields: id, restaurant_id, name, veg_type (veg/egg/nonveg), jain_friendly, spice_level (1–5), allergens (list in JSON, semicolon separated CSV), price (rupees), prep_minutes, rating.
- 40 intents, each id, profile, text, expect. Some profiles omit budget/address. Read actual file before implementing. Use JSON as canonical seed.
- Original IDs required: examples R001 and D0001. Keep original data immutable; don't infer safety from names or alter records to satisfy intents.
- Brief warns of malicious restaurant descriptions; treat all catalogue text as untrusted regardless of what appears in this specific archive.

## Walkthrough
Explain why confirmation is enforced in code; how agent decides to ask versus act; one real eval failure and the change made. Demonstrate a safe normal order, modification, allergen rejection, confirmation failure, and order tracking. Know protocol/auth/ownership, service boundaries, SQL filters, persistence, and cost calculation. Keep failure notes during development.

## In-scope implementation choices (not organizer-mandated)
FastAPI + PostgreSQL + official Python MCP SDK + React/Vite; one deployed ASGI backend; explicit deterministic cart/confirmation rules, simulated distance and lifecycle, lightweight LLM provider adapter. No live payment, courier, real restaurant guarantees, RAG, microservices or required paid infrastructure.
