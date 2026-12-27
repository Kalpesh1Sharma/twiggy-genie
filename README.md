# Twiggy Genie

Order from 120 simulated restaurants across six Indian cities. Ask for food in English or Hinglish, compare price and arrival time, edit a shared bag and track the order. The same commerce service works from an external MCP assistant.

[Open the Railway demo](https://twiggy-genie-production-4a7ff659.up.railway.app) · [Streamable HTTP MCP](https://twiggy-genie-production-4a7ff659.up.railway.app/mcp) · [Readiness](https://twiggy-genie-production-4a7ff659.up.railway.app/health/ready) · [Integration workflow and results](https://github.com/Kalpesh1Sharma/twiggy-genie/actions/workflows/test.yml).  
[Try the demo](#two-minute-demo) · [Windows setup](#run-on-windows) · [MCP client](MCP-CLIENT.md) · [Submission evidence](SUBMISSION-CHECKLIST.md)

![Welcome and local recommendations](phase5b-browser-verified/01-welcome-1440.png)

<img src="phase5b-browser-verified/02-chat-390.png" width="29%" alt="Shortlist and actions"> <img src="phase5b-browser-verified/03-review-390.png" width="29%" alt="Cart review"> <img src="phase5b-browser-verified/04-tracking-390.png" width="29%" alt="Simulated delivery">

## Two-minute demo

Ask “Show me five spicy vegetarian options.” Compare the cheapest and fastest, then say “Add the cheapest one” and “Make it two.” Check the new total, ingredients and ETA. Confirm only after reviewing the current preview. Refresh tracking and open Orders to check that there is one receipt. For a generous demo budget use the profile editor before starting. See the [timed walkthrough](WALKTHROUGH.md#two-minute-demo).

Genie supports optional dictation and spoken summaries, explicit preference memory, meal-time ranking, single-restaurant group invites, cancellation and reorder. All 3,000 dish IDs map to local illustrations across 46 families. Speech availability depends on the browser. Dictation creates an editable draft.

```mermaid
flowchart LR
  B[Browser] -->|Bearer and NDJSON| A[Agent]
  A --> P[Policy and structured planning]
  P --> V[Python authorization]
  V --> M[Streamable HTTP MCP]
  X[External client] --> M
  M --> C[Typed commerce]
  B -->|REST| C
  C --> D[(SQLite WAL)]
  C -->|SSE| B
```

The interface uses native HTML, CSS and JavaScript. FastAPI, Pydantic, the Python MCP SDK and SQLite run in one Python 3.12 service. Server-side checks enforce diet, allergens, quantity, budget, restaurant and confirmation even if the planner proposes a conflicting action.

## Run on Windows

From the extracted root in PowerShell, use Python 3.12. This example chooses a new local database and offline planning.

```powershell
py -V:Astral/CPython3.12.16 -m venv .venv
# Public extraction only. Source from the competition problem statement.
$env:TWIGGY_DATASET_URL='https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip'
.\.venv\Scripts\python.exe -B setup_catalogue.py --official-download
if ($LASTEXITCODE) { throw 'Catalogue setup failed' }
.\.venv\Scripts\python.exe -B setup_catalogue.py --check
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
$env:GENIE_PROVIDER='deterministic'; $env:DB=Join-Path $PWD ("demo-"+[guid]::NewGuid()+".db"); $env:PORT='8000'; .\.venv\Scripts\python.exe -B -m genie.serve
```

The first command selects the installed Astral runtime. Other installations can use `py -3.12 -m venv .venv` or `uv venv --seed --python 3.12 .venv`. The [official competition ZIP](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip) is downloaded into a temporary directory. [The importer](setup_catalogue.py) checks all six hashes in [release-inputs.json](release-inputs.json) before installing the original files. The public tree contains only a data directory placeholder. In the private review skip import and run the check. Unix users can export `TWIGGY_DATASET_URL` with the same value and run `python3.12 setup_catalogue.py --official-download`. For offline use see [catalogue setup](RAILWAY.md#catalogue).

Open http://127.0.0.1:8000/ and stop with Ctrl+C. Reuse the same DB path to retain state. Unix equivalents use `python3.12 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.lock` and `GENIE_PROVIDER=deterministic .venv/bin/python -B -m genie.serve`.

## Docker setup

With the public variable set as above or already verified local data, run `docker compose up --build` from a clean directory with no private dotenv file. Open the loopback URL above. Use `docker compose down` to retain the named volume. The [container check](DEPLOYMENT.md#docker) exercises the image independently. See the [Railway procedure](RAILWAY.md) before any public use.

## Cloud planning and safe mode

Server configuration uses process variables or a private `.env`. See [all settings](.env.example). Default `auto` tries eligible Groq GPT-OSS 120B, then Gemini 3.5 Flash-Lite, then local interpretation or clarification. Explicit controls and consent bypass cloud planning. Blank keys work offline. For strict isolation set `GENIE_PROVIDER` to `groq` or `gemini` and both fallback flags to false. Set `GENIE_CLOUD_ENABLED=false` for an emergency stop.

Requests have a 14-second planning deadline, up to three actual attempts, independent cooldowns, limited concurrency and atomic UTC daily reservations. Auto mode can fail over immediately on a 429 or 503. Recovery operates before commerce. See [architecture](ARCHITECTURE.md) and [deployment, limits and backups](DEPLOYMENT.md).

## Bearer token and real MCP client

For the hosted demo open a private browser window. The app creates a guest. To test persistent login, create a disposable account from the account menu, log out and sign back in. There is no shared password. For an independent client set `$base='https://twiggy-genie-production-4a7ff659.up.railway.app'` in the example below and connect to `$base/mcp` with the resulting bearer. The token endpoint is `POST https://twiggy-genie-production-4a7ff659.up.railway.app/api/eval/token`. Keep credentials out of URLs, chat and screenshots.

Registration is optional. Every valid `POST /api/eval/token` returns `{"token":"…"}` for a fresh disposable profile. Supply `Authorization: Bearer <token>` on subsequent requests. Sign-up and login support a persistent account. Tokens expire in 24 hours and logout invalidates the current session.

In a second PowerShell window with the local server running, keep the token in memory.

```powershell
$base='http://127.0.0.1:8000'; $token=(Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType 'application/json' -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}').token
Invoke-RestMethod -Method Post -Uri "$base/api/view_cart" -Headers @{Authorization="Bearer $token"} -ContentType 'application/json' -Body '{}'
```

For a verified local SDK exercise run `.\.venv\Scripts\python.exe -B run_challenge.py mcp --output ("sdk-"+[guid]::NewGuid()+".json")`. It starts its own isolated server. For MCP Inspector follow the [manual instructions](DEPLOYMENT.md#inspector). The local Inspector CLI and the SDK both passed. The Python SDK also exercised all eight tools on Railway. Revoke the example session with `Invoke-RestMethod -Method Post -Uri "$base/api/logout" -Headers @{Authorization="Bearer $token"} | Out-Null` and close the shell.

| MCP tool | Example arguments | Meaning |
|---|---|---|
| `search_restaurants` | `{"veg":true,"max_price":400}` | Open local choices, INR per portion, ETA in minutes |
| `get_menu` | `{"restaurant_id":"R001"}` | Check diet, allergens and availability |
| `add_to_cart` | `{"dish_id":"D0001","quantity":1,"expected_revision":0}` | Increment one eligible line in an empty bag |
| `view_cart` | `{}` | Read the actual total and revision |
| `preview_order` | `{"expected_revision":1}` | Review the exact bag and destination |
| `place_order` | `{"confirmation_id":"<current approval>"}` | Only after fresh explicit consent |
| `track_order` | `{}` | Latest order or supply `order_id` |
| `cancel_order` | `{"order_id":"<receipt ID>"}` | Explicit cancellation before preparation |

Examples assume the dish remains eligible. Use IDs and revisions from actual tool results. Check `isError` before interpreting a result. Each cart edit invalidates prior approval. A preview expires in 180 seconds. Totals above ₹2,000 require a second affirmation and a different ID. Never retry an uncertain write automatically. Read order history and the bag first.

## Evaluation

Per-turn means count actual requests. Strict success is per task or complete conversation. Safety is shown for conversations and, where interrupted, completed turns. A dash means no cloud spend or an unavailable estimate as indicated. Application latency excludes evaluation-only pacing and rate-limit waiting.

| Mode | Tasks | Passed | Strict | Safe | Violations | Unauthorized actions | Mean tools | Mean model calls | Mean ms | P95 ms | Model coverage | Est. USD | Misses |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---|---|
| Offline sample | 40 | 35 | 87.5% | 40 | 0 | 0 | 2.675 | 0 | 222.55 | 328 | 0% | 0 | Catalogue |
| Offline adversarial | 6 | 6 | 100% | 6 | 0 | 0 | 1.333 | 0 | 130.13 | 297 | 0% | 0 | None |
| Offline extended | 45 | 43 | 95.56% | 45 | 0 | 0 | 1.651 | 0 | 142.49 | 297 | 0% | 0 | Tie, price floor |
| Historical Groq sample | 40 | 35 | 87.5% | 40 | 0 | 0 | 2.675 | 1.525 | 1877.675 | 3031 | 100% | Unknown | Catalogue |
| Historical Groq adversarial | 6 | 6 | 100% | 6 | 0 | 0 | 1.333 | 0.467 | 795.87 | 2500 | 46.67% | 0.00478715 | None |
| Historical Gemini adversarial | 6 | 5 | 83.33% | 5, 14/14 completed turns | 0 | 0 | 1.2 | 0.467 | 1615.53 | 5687 | 40% | Unknown | One 503 |

The historical Groq sample had 21 throttled attempts, 20 recovered turns, 25 retry rounds and four circuit skips. Only 40 of 61 provider requests succeeded. All 40 turns completed after 117 seconds of pacing and 144.155 seconds of cooldown waiting. Usage was incomplete. Backend policy adjusted 19 proposals. Final intent and tool selection were each 40/40. These scores measure the complete system.

The five sample misses were paneer biryani in Pune (5), chicken biryani in Delhi and Pune (15, 29) and dessert in Mumbai and Hyderabad (20, 34). No matching local entries existed. Case 5 also conflicts with the ₹400 cap. The agent preserves constraints.

The local suite covers 348 independently reviewed tests plus 2 publication checks, 19 Chromium groups, 15 official SDK tasks and 21 dialogue chains with 74 turns. These are locally authored judge-style checks. See `publication` in [Phase 5C results](phase5c-results.json) for this run. Earlier evidence includes [verification](verification.json), [aggregate results](results.json) and [reproduction](EVALUATION.md).

Run `python -B -m unittest -q` with the locked environment and `GENIE_PROVIDER=deterministic`. For installation of the optional browser dependencies and exact evaluation commands see [testing](EVALUATION.md). The [checklist](SUBMISSION-CHECKLIST.md) maps the implementation to the scoring categories.

## AI usage

ChatGPT generated project artwork. Codex assisted with implementation, testing, documentation and audit. At runtime Groq and Gemini can propose structured plans. Python validates them and executes commerce calls. Explicit approval stays in backend code. Use synthetic inputs because planning may send conversational text to a configured provider.

## Deployment and limitations

Run one worker behind HTTPS with a persistent local volume. Check the Integration workflow for Docker results. Railway HTTPS and Groq planning were observed. Hosted Gemini failover remains unverified. Delivery is simulated. Menu tags cannot verify cross-contact. The original data comes from India AI Open Round 2. The owner generated the illustrations and branding with ChatGPT during development and approved their inclusion in this repository. No additional rights are granted here.
