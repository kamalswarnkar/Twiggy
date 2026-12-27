# Twiggy Genie

**India AI Open by AccioJob · Round 2**

Twiggy Genie turns a food request into a cart you can inspect, edit and approve.
It covers **120 restaurants and 3,000 dishes across six Indian cities**. Try
“Find me a spicy vegetarian meal under ₹300, within 30 minutes, with no peanuts.”
Open the tool trace to see how Genie searched, then ask “Make it two” to check
whether the new total still fits.

[Live app](https://twiggy-genie-pi-fawn.vercel.app/) · [Demo video](https://github.com/kamalswarnkar/Twiggy/raw/refs/heads/main/demo/demo.mp4) · [API docs](https://twiggy-genie-pi-fawn.vercel.app/docs) · [MCP tools](docs/engineering.md#discoverable-tools) · [Engineering guide](docs/engineering.md) · [Evaluation results](evals/totals.csv)

[![Watch the demo showing the chat, MCP tool trace and cart](demo/preview.jpg)](https://github.com/kamalswarnkar/Twiggy/raw/refs/heads/main/demo/demo.mp4)

**[Download the recording](demo/demo.mp4)** · 5 min 08 s · 1080p · Captioned, no audio.
Follow a request through checkout, then see how Genie handles substitutions,
allergen restrictions, budget changes, cancellations and saved favourites.

> Use synthetic account details. Orders, tracking and payments are simulated.
> Allergen checks cover the supplied catalogue only. They cannot establish
> real-world food safety or rule out cross-contact.

## How an order works

1. **Find eligible dishes.** React streams the conversation and tool activity from FastAPI.
   Genie calls the same authenticated MCP tools available to external clients.
   The model can propose dishes from a shortlist. It has no database credentials.
2. **Check each edit.** REST and MCP share Python services that verify ownership,
   city, availability, diet, allergens, price and ETA. A request cap is binding.
   Going above the saved budget requires an explicit override.
3. **Review and approve.** Genie waits for a later, explicit approval. Orders over
   ₹2,000 require a separate acknowledgement. Editing the cart invalidates its
   preview. PostgreSQL consumes a valid, single-use confirmation and creates the
   order in one transaction.
4. **Track the simulation.** Follow the order through delivery, cancel within
   the allowed window or reorder an eligible favourite.

## Deployment and stack

| Component | Where it runs | Why it is used |
| --- | --- | --- |
| React 19, TypeScript, Vite | [Vercel CDN](https://twiggy-genie-pi-fawn.vercel.app/) | Static assets load independently of the API. The UI displays streamed turns, editable carts and order updates. |
| Python, FastAPI, Pydantic | Vercel Python function in Singapore | One application serves the commerce API, chat, MCP, [OpenAPI docs](https://twiggy-genie-pi-fawn.vercel.app/docs) and [health check](https://twiggy-genie-pi-fawn.vercel.app/healthz) on one origin. |
| Official Python MCP SDK, HTTPX | Inside the FastAPI application | Streamable HTTP gives Genie and other clients the same typed tools and authorization checks. |
| PostgreSQL 17, SQLAlchemy 2, psycopg 3 | Neon in Singapore | Persistent accounts, conversations, carts and orders survive function restarts. Transactions protect checkout. |
| Nemotron 3.5 Lightning | OpenRouter free route | Server-side model calls help select dishes. Tool execution and approval stay in Python. |
| Docker Compose, Uvicorn, Ollama | Local development | The optional local stack runs the app against PostgreSQL and host-side Llama 3.2 3B without spending hosted model quota. |

The public site was checked on **27 December 2026** and runs the **26 December**
release. The newer restriction parsing and cart fixes in this repository require
a separate [Vercel CLI deployment](docs/engineering.md#deployment). A Git push
alone does not update the site.

## Run locally

For the local model path, start Docker Desktop with Linux containers and
Ollama on the host. Use Python to generate local secrets on the first run.
Skip the Python command if you already have a configured root `.env`.
See [`.env.example`](.env.example) for configuration.

```sh
ollama pull llama3.2:3b
python -c "import secrets; f=open('.env','x'); print('POSTGRES_PASSWORD='+secrets.token_hex(24),file=f); print('JWT_SECRET='+secrets.token_hex(32),file=f)"
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build --wait
```

Open [the local app](http://127.0.0.1:5173/) or [FastAPI docs](http://127.0.0.1:8000/docs).
Keep both Compose files in the command to use Ollama. The overlay clears the
hosted provider key. For OpenRouter or direct Python development, follow
[local setup](docs/engineering.md#local-setup).

## Connect an MCP client

Use Streamable HTTP at `https://twiggy-genie-pi-fawn.vercel.app/mcp` without
a trailing slash. `POST /api/eval/token` creates a fresh, isolated identity
for each request. Send `Authorization: Bearer <token>` on every MCP request.
See [the token example](docs/engineering.md#public-mcp-access) and
[all 14 tool schemas](docs/engineering.md#discoverable-tools).

With the [backend environment](docs/engineering.md#backend-setup) activated,
run the official SDK check from the repository root.

```sh
cd backend
python -m scripts.check_mcp --base-url https://twiggy-genie-pi-fawn.vercel.app
```

This exercises the eight required tools, including placing and cancelling one
simulated order. It needs no model key. An external client must obtain human
approval before placing an order. A preview ID alone cannot prove consent.

## Testing and evaluation

With local PostgreSQL running and [development dependencies installed](docs/engineering.md#backend-setup),
run these checks from the repository root. They require no hosted inference.

```sh
npm test --prefix frontend
npm run build --prefix frontend
cd backend
python -m app.dataset
python -m pytest -q --tb=short
python -m scripts.audit_eval baseline live
```

Pytest checks the commerce rules, authentication, chat and real MCP transport
against isolated PostgreSQL schemas. Controlled model responses make failures
repeatable. Node's test runner checks frontend behavior. TypeScript and Vite
verify the production build.

| Recorded evaluation on 26 December 2026 | Result |
| --- | ---: |
| Supplied intents passing the local rubric | 40 / 40 |
| Cases with a detected constraint violation | 0 / 40 |
| Original orders / accepted substitutions | 17 / 10 |
| Clarifications / no eligible match | 6 / 7 |
| MCP calls / mean per case | 190 / 4.75 |
| Cases using live inference / provider calls | 25 / 27 |
| Mean elapsed time including approval turns | 6.482 s |
| Reported input / output tokens | 29,857 / 8,268 |
| Estimated model token cost on the tested free route | USD 0.00 |

The local rubric credits appropriate questions and no-match responses.
**27 simulated orders** were placed. These figures predate the latest parser
changes and do not predict the competition's hidden score. The later
controller check used a stand-in model. A fresh live evaluation consumes quota.

[Case results](evals/live.csv) · [JSON evidence](evals/live.json) · [Method and rerun commands](docs/engineering.md#evaluation-method) · [Case 5 failure and fix](docs/engineering.md#case-5-and-substitution-ranking)

## Project references

- [Competition requirements](REQUIREMENTS.md) and [architecture decisions](ARCHITECTURE.md)
- [Commerce API](docs/engineering.md#commerce-api), [chat protocol](docs/engineering.md#chat-protocol) and [deployment instructions](docs/engineering.md#deployment)
- [Demo recorder](demo/record.mjs) uses Playwright with Chrome and FFmpeg.
  With the local app running, `npm ci --prefix demo` followed by
  `npm run record --prefix demo` replaces `demo/demo.mp4` and creates a
  synthetic account. Use the Ollama setup to preserve hosted quota.
