# Operating a single-instance demo

Run Python 3.12 with the pinned [runtime lock](requirements.lock). Use [the configuration template](.env.example) for names and defaults. Process variables take precedence over a private dotenv file. Never bake secrets into build layers, static resources, support bundles or logs. This release has no public hostname.

Use the [Railway guide](RAILWAY.md) and [safe variables](.env.railway.example) for the selected host. Its fixed HTTPS origin and shared peer accounting take precedence over the generic proxy example below.

## Server and edge

`python -B -m genie.serve` binds 127.0.0.1 on `PORT` (8000 by default). The container uses `--host 0.0.0.0`. Set `GENIE_PRODUCTION=true`, `GENIE_DEBUG=false`, an absolute `DB` in an existing writable directory and `PUBLIC_HOST` to exact lowercase hostnames separated by commas without schemes or ports. Production disables API docs. Maintain one worker and a local volume shared with no other instance.

Use a TLS-terminating proxy with a private upstream. Reject unknown Host values at the edge. Preserve Host, Authorization, Origin, Accept, Content-Type and MCP protocol headers. Replace client-supplied forwarding headers with verified client IP and external scheme. Set `TRUSTED_PROXIES` to only the immediate proxy IPs or narrow CIDRs. The launcher ignores forwarded headers by default. Never expose the upstream directly alongside a trusted proxy. Browser writes require matching Origin when supplied. Non-browser clients can omit Origin. There is no credentialed cross-origin policy.

For `/api/chat`, `/api/events/` and `/mcp` disable response buffering, transformations, caching and automatic upstream retries. Allow idle time beyond the 60-second simulation and the 14-second planner window. Configure the same 64 KiB body maximum at the proxy, short header/body timeouts, connection ceilings and coarse upstream traffic controls. Disable access logs containing personal data and redact headers, URLs, request bodies and MCP parameters. Add HSTS at the HTTPS edge after validation. Static art has a one-hour freshness window. Code revalidates. API and session responses are no-store.

`GET /health/live` checks process response. `GET /health/ready` checks lifespan/MCP initialization, catalogue and SQLite schema accessibility. Neither contacts a model. A 503 warrants checking volume access and schema. Set `GENIE_DIAGNOSTICS=true` for private server logs. Minute snapshots report aggregate requests, errors, throttles, model calls and failure types, tool calls, policy decisions, outcomes, fallback counts, active providers, queued work and circuits. Divide total request milliseconds by requests or first-event milliseconds by first events. SSE request duration includes stream lifetime. The edge returns a random X-Request-ID for correlation with sanitized error status lines. Keep these logs private. Counters and local circuits reset on restart.

## Admission and quotas

Token buckets allow an initial burst equal to the minute rate and refill continuously. Inactive entries expire after 60 seconds, with 20,000 entries shared across workloads. At capacity new identities wait. Restart clears these short-term limits. Rejected HTTP workloads return 429 with Retry-After. Per-attempt planner throttles degrade chat, keeping commerce available.

| Scope | Environment suffix after `GENIE_` | Default per minute |
|---|---|---:|
| IP | TOKEN_RPM / SIGNUP_RPM / LOGIN_RPM | 120 / 20 / 30 |
| User | CHAT_RPM / INVITE_RPM / GROUP_RPM | 60 / 20 / 60 |
| User across REST and MCP | CHECKOUT_RPM / WRITE_RPM | 30 / 120 |
| User, or IP for unauthenticated MCP | MCP_RPM | 600 |
| Model admissions per user / process | PLANNING_RPM / GLOBAL_RPM | 30 / 180 |

Password hashing has three concurrent slots. REST menu, tracking and bag reads have no write charge. SSE updates do not consume individual tokens. Multiple guests can share an IP. Rate limiting is defense in depth. Fresh user creation still needs edge-level controls.

`GENIE_PROVIDER=auto` uses Groq then Gemini when enabled. Named modes retain legacy fallback switches. Set `GENIE_ENABLE_PROVIDER_FALLBACK=false` and `GENIE_ENABLE_DETERMINISTIC_FALLBACK=false` for strict isolated runs. `GENIE_PROVIDER=deterministic` bypasses model calls. `GENIE_CLOUD_ENABLED=false` stops both clouds at restart. Individual enable flags, keys and model IDs are listed in the template. Apply settings by restarting the worker.

- Default planning limits are 600 input characters, 768 output tokens, eight tools and three cloud attempts. Invalid oversized input is rejected without losing restrictions. Provider timeouts are capped by the legacy timeout (15 s), their own 8/7 s limits and the 14 s overall deadline. With an available alternate each attempt may use at most 65% of remaining time.
- Groq allows four concurrent plans, Gemini three. Up to 16 waiters share one process queue with a 600 ms waiting budget. A busy primary can be skipped. Backoff starts at 2 s, adds up to 20% jitter on subsequent failures and caps at 90 s. Throttling without Retry-After defaults to 60 s per provider. Configuration cooldown defaults to 900 s. Explicit upstream retry times are respected even when longer.
- Every admitted retry and fallback reserves one unit against `GENIE_USER_DAILY=80`, `GENIE_GROQ_DAILY=1500` or `GENIE_GEMINI_DAILY=500` and `GENIE_GLOBAL_DAILY=1800`. SQLite counts by UTC day and retains the current and previous days until a sweep. A new day starts at 00:00 UTC. These counters survive restart on the same volume.
- `GENIE_DAILY_USD` is optional. `GENIE_RESERVE_USD=0.025` reserves a fixed estimated amount per admission, including failed or cancelled attempts. No refund is assumed for missing usage. A $1 reservation budget at this setting allows up to 40 reservations. Size this estimate against model pricing and maximum prompts before enabling public access. This ceiling limits reservations only. Usage-based estimates and real billing can differ. Food budgets remain independently enforced in INR. Accounting failures close cloud admission.

## SQLite operations

Store the database, WAL and SHM together on a durable local filesystem. Startup enables WAL and initializes missing tables and indexes. Connections enforce foreign keys and default to a 5 s busy timeout. Disable external traffic during maintenance. Use an initialized disposable copy to rehearse.

```powershell
.\.venv\Scripts\python.exe -B -m genie.maintenance --database $env:DB
.\.venv\Scripts\python.exe -B -m genie.maintenance --database $env:DB --backup (Join-Path $PWD ("backup-"+[guid]::NewGuid()+".db"))
```

The first command is read-only. Adding `--apply` executes one batch. `GENIE_CLEANUP_MINUTES=0` disables the scheduled sweep. For a public demo consider 60 after inspecting dry-run counts. Each table contributes at most `GENIE_CLEANUP_BATCH` (100) expired records per sweep. Conversation saves also prune a bounded expired batch. Guest eligibility uses a 7-day inactivity window, hourly activity sampling, no email or password, empty bag, no session, conversation, approval, invitation or active order. Expired dependencies are cleared first and guests can be deferred to a later sweep. Eligible guest history is disposable. Registered user history is excluded. The limit counts guest accounts, so unusually large guest histories can increase sweep time.

The backup command uses SQLite online backup and checks integrity and foreign keys. Protect backups like credentials. Never copy a running database file alone. For rollback stop the worker, preserve the old DB and its matching WAL/SHM as one set, restore the verified backup to a new empty directory, grant the service user exclusive write access, point DB at that file and restart. Do not mix old sidecars into the restored directory. Check readiness, profile, preferences and history before restoring traffic. Reconcile quota reservations and session revocations since the snapshot before enabling cloud or public access.

## Docker

Docker was unavailable locally. With Docker Desktop running Linux containers, dependencies and Chromium installed, run from a clean extraction in a fresh shell.

```powershell
docker version
.\.venv\Scripts\python.exe -B docker_check.py
```

For the Git deployment path, first [import and check the six files](RAILWAY.md#catalogue) for the local SDK, then run the following in a clean release extraction without an existing output ZIP.

```powershell
$env:TWIGGY_DATASET_URL='https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip'
.\.venv\Scripts\python.exe -B release.py
if ($LASTEXITCODE) { throw 'Packaging failed' }
.\.venv\Scripts\python.exe -B docker_check.py --public-release Twiggy-Phase5C-Release.zip
```

The public build check rejects any archive containing dataset bytes. It verifies the manifest and builds a fresh temporary context using `--build-arg TWIGGY_DATASET_URL`. Keep this variable in the shell. Docker reads the supplied value when the argument is passed by name. The application container does not need a URL to start.

The opt-in script builds a uniquely tagged image and uses a private named volume, ephemeral loopback port and deterministic provider. It checks non-root UID, readiness, liveness, homepage, asset bytes, official SDK checkout, browser checkout, restart, profile and history, SSE and NDJSON. It removes only its own container, volume and image. Build needs base-image and package access. The image uses Python 3.12 slim, one process and `/state/twiggy.db`. Compose binds loopback port 8000 and preserves `state`. Do not use Compose with a private dotenv file for isolated verification.

The Docker check limits CPU to one core and memory to 512 MiB, verifies PID 1 privileges and state modes, tests cancellation and stops, recreates and restarts the container. Use a fresh extraction with the six files imported. The image requires a real mount. Its bootstrap runs with the minimum time as root needed to initialize that mount.

## Inspector

Follow the [SDK and Inspector procedure](MCP-CLIENT.md). The local CLI was exercised with version 2.21.0. Public TLS and interactive clients are pending.

## Local release

From an engineering workspace with the verified evidence, `python -B release.py` writes a new candidate. Add `--review` for engineering evidence. Existing archives are never overwritten. `python -B preflight.py Twiggy-Phase5C-Release.zip` checks names, required files, SHA-256, Python syntax, relative Markdown links, environment documentation, obvious secret and path patterns, original input digests (full bytes in the review) and artwork. Run it on a clean extraction before installing a virtual environment there. The manifest covers every other member. Pattern checks cannot establish licensing or find every secret. The owner approved the project artwork for this repository. Retain the data exclusion and review permissions for new materials before adding them.
