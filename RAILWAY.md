# Railway deployment and recovery

**Status** · Railway deployment is pending separate approval. No public application or MCP endpoint has been verified. Keep the original development tree private. Start with the [submission checklist](SUBMISSION-CHECKLIST.md).

## Catalogue

The problem statement supplies the [official India AI Open Round 2 ZIP](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip). A fresh download in an empty release extraction matched the six SHA-256 pins in [release-inputs.json](release-inputs.json) and the original files. Keep the originals and private review out of Git. The only public data entry is `data/.gitkeep`.

```powershell
$env:TWIGGY_DATASET_URL='https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip'
.\.venv\Scripts\python.exe -B setup_catalogue.py --official-download
if ($LASTEXITCODE) { throw 'Catalogue import failed' }
.\.venv\Scripts\python.exe -B setup_catalogue.py --check
```

The [importer](setup_catalogue.py) accepts HTTPS, limits download size and checks all six approved members before writing. It refuses to overwrite different files. Expected names are `restaurants.json`, `restaurants.csv`, `dishes.json`, `dishes.csv`, `intents.json` and `README.md`. Stop on a mismatch and check the organizer source. Never regenerate pins to make a download pass. Offline users can substitute `--source ORIGINAL_ZIP` or supply a directory. No runtime downloads are required.

## Build variables

Set `TWIGGY_DATASET_URL` in two places. GitHub and Railway have independent variable stores.

1. After repository creation and before the first push, use [gh variable set](https://cli.github.com/manual/gh_variable_set) below. The workflow passes the repository variable to host verification and to the Docker job.
2. In Railway service Variables, set the same value before the first build. It is included in [.env.railway.example](.env.railway.example). [Railway passes build variables through Dockerfile ARG](https://docs.railway.com/builds/dockerfiles). The declaration in the build stage precedes the catalogue step. Only this public URL belongs in the argument. Never substitute credentials or a signed link.

```powershell
# Only after explicit approval and creation of the verified repository
$repo='Kalpesh1Sharma/twiggy-genie'
$env:TWIGGY_DATASET_URL='https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip'
gh variable set TWIGGY_DATASET_URL --repo $repo --body $env:TWIGGY_DATASET_URL
if ($LASTEXITCODE) { throw 'Variable not set' }
$value=gh variable get TWIGGY_DATASET_URL --repo $repo --json value --jq .value
if ($LASTEXITCODE -or $value -cne $env:TWIGGY_DATASET_URL) { throw 'Variable mismatch' }
```

For a direct build from a pristine checkout with the variable set, use `docker build --build-arg TWIGGY_DATASET_URL -t twiggy-genie:local .`. [Docker build arguments](https://docs.docker.com/build/building/variables/) are separate from runtime defaults. Compose forwards the same value. CI first imports host test data, then [docker_check.py](docker_check.py) verifies and extracts the newly built public ZIP into a clean context with no catalogue. The image build must download and verify all six files before the [container smoke test](DEPLOYMENT.md#docker).

## Private preparation

1. The owner confirmed challenge unlock and approved GitHub publication including the artwork. Before hosting, confirm the right to serve the catalogue, check the GitHub identity and review the exact commit. Obtain separate authorization to link GitHub and create a Railway service.
2. Sign in at [Railway](https://railway.com/). Check workspace eligibility and the [Free plan](https://docs.railway.com/pricing/free-plan). At review, Free provides $5 resource usage per cycle, up to one vCPU and 0.5 GB RAM per service with a 0.5 GB volume. A trial has separate one-time credit and expiry. Recheck actual account limits and stop on any payment or upgrade prompt. Exhaustion can interrupt the demo until reset. Check usage before each session and daily while active. Allow normal idle sleep. No warming bots.
3. Use a new empty project, one service, then connect only the approved repository on `main`. Avoid an initial publish on connect. Disable automatic releases until the gates pass, or enable [Wait for CI](https://docs.railway.com/deployments/github-autodeploys) for approved releases. Confirm the selected revision. Do not change unrelated integrations.
4. Set the public build variable from [Build variables](#build-variables) before the initial build. Select root Dockerfile and [configuration as code](https://docs.railway.com/reference/config-as-code) from [railway.json](railway.json). Leave Start Command empty. Use one replica, one worker, one region. No separate predeploy or migration worker. Check the rendered settings for `/state`, `/health/ready`, 120 seconds to start, three on-failure retries, zero overlap and 35 seconds drain. [Schema](https://railway.com/railway.schema.json) validation covers syntax. Confirm platform enforcement on this plan.
5. Attach a dedicated persistent [volume](https://docs.railway.com/volumes) at `/state` before first startup. Keep `DB=/state/twiggy.db`. Volume attachment happens at runtime. The isolated bootstrap checks the mount and path, refuses aliases and unsafe sidecars, prepares the directory and known DB files only, then drops supplementary groups, GID and UID. PID 1 becomes the application as genie (10001), with a 25-second graceful shutdown. No privileged application worker. Missing mount, unexpected UID or unwritable state must stop startup. Never set world-write permissions or silently fall back to ephemeral state.
6. Enter the active lines from [.env.railway.example](.env.railway.example) in private service variables. Stage A uses offline planning. Leave both keys unset. Do not import a workstation dotenv file, override `PORT` or set proxy trust. Confirm the bounded daily settings and cleanup period. The [Dockerfile](Dockerfile) launches on all interfaces with Railway's port. Internal MCP stays on loopback and uses the same port.
7. After deployment approval start privately. Check [readiness](https://docs.railway.com/deployments/healthchecks) before generating a [Railway domain](https://docs.railway.com/networking/domains/working-with-domains). `healthcheck.railway.app` is limited to GET liveness and readiness. A volume may cause downtime during replacement. Set `PUBLIC_HOST` to the exact assigned lowercase hostname only, no scheme, slash, wildcard or port. Apply changes and wait for readiness again. Do not document a live URL until verified.

## Edge acceptance

[Railway's edge reference](https://docs.railway.com/networking/public-networking/specs-and-limits) describes forwarded host, HTTPS protocol and real IP. No stable trusted peer list was established here. Verify actual Host and Origin on the generated domain with the browser network panel and responses. Server-side, compare only booleans for expected host, HTTPS scheme, matching forwarded host and presence of a peer address if troubleshooting. Never log raw headers or IP values. A forwarded value never changes the origin decision. Uvicorn disables proxy parsing here. Shared edge IPs may share rate limits. Browser writes and MCP requests with Origin must match the configured HTTPS origin. Non-browser clients may omit it. Preserve the exact `/mcp` route and Authorization. Check valid TLS, no redirects, no buffering and no cross-origin credentials.

```powershell
$py='.\.venv\Scripts\python.exe'
$env:TWIGGY_VERIFY_HOST=Read-Host 'Exact owner Railway hostname'
$base='https://'+$env:TWIGGY_VERIFY_HOST
& $py -B verify_deployment.py --base-url $base --health --timeout 60 --output ("owner-health-"+[guid]::NewGuid()+".json")
& $py -B verify_deployment.py --base-url $base --commerce --isolation --mcp --streaming --timeout 60 --output ("owner-read-"+[guid]::NewGuid()+".json")
# After simulated checkout approval on Stage A only
& $py -B verify_deployment.py --base-url $base --all --allow-checkout --expiry --timeout 60 --output ("owner-full-"+[guid]::NewGuid()+".json")
```

Use a fresh environment with the official data, Python dependencies and Chromium installed as in [evaluation](EVALUATION.md). Run the first check after natural inactivity. Record first and warm times separately. Only label it cold if sleep was observed. Check each result before advancing. The default is health. Commerce creates fresh profiles in all cities. MCP and isolation share one two-user session exercise. Streaming reads the bag through policy and adds authenticated SSE with checkout. Browser checks use an isolated context. Live-capable chat is separately gated by `--allow-live`. Do not enable it without quota approval. Failed assertions, blocked connections, unavailable dependencies and checks skipped for missing authorization do not establish acceptance. Inspect the nested status fields. Never retry an uncertain order. Reconcile Orders and the bag. See the [Inspector test](MCP-CLIENT.md).

For persistence create a synthetic registered account in a private browser, save a preference, place one simulated order after review, then restart the same service with its volume. Check liveness and readiness, login, preference, exact history count, tracking and revision. Reopen Review before any new web consent. Verify a consumed ID cannot be reused and quota totals did not reset. Revoke test sessions. Do not use real identities or copy tokens into evidence.

## Cost, monitoring and rollback

Stage B needs explicit provider approval. In private Railway settings only, supply approved free keys, enable the three cloud switches and set `GENIE_PROVIDER=auto`. Verify availability against [Groq](https://console.groq.com/docs/model/openai%2Fgpt-oss-120b) and [Gemini](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite). Full route tests are separate from SDK calls. A $4 reservation ceiling at $0.025 per request permits 160 attempts per UTC day, limited further to 80 per user, 140 Groq and 80 Gemini. Up to three attempts per turn include retries and failover. Admission arithmetic does not predict the invoice or guarantee free quota. Stop cloud traffic by disabling the cloud switch and restoring Stage A.

Use aggregate latency, status, restart, disk, memory and throttle counters only. Redact headers, bodies, session IDs and user data. Monitor headroom and service spend. Investigate disk warnings below 50 MB or 10% free. Check [backup commands and retention](DEPLOYMENT.md#sqlite-operations). Before changing versions take a verified SQLite online backup to protected storage, retain an independent copy and test restoration separately. Pause traffic and cloud usage before rollback. Restore a known compatible image with the same volume if the schema permits. For data recovery preserve the damaged volume intact and load a verified snapshot into a fresh dedicated volume under the required filename with no stale sidecars. Reconcile later orders, consumed approvals, revocations and allowances before reopening. Validate integrity, foreign keys, profile, history, readiness, SDK and browser flows privately. Never run two writers during cutover.

## Physical device checklist

Use a synthetic account on the approved HTTPS deployment. Record device, OS, browser and result separately.

- Android Chrome and iOS Safari, portrait and landscape. Inspect four screens, touch targets, safe areas, sticky controls, keyboard resizing and horizontal overflow. Test reduced motion and larger text.
- Ask for microphone access only by gesture. Test denial, unsupported speech, English and Hinglish draft correction, cancel, explicit send, spoken summary, mute and replay. Never use voice alone for implicit consent.
- Open an invite on a second phone, contribute a compatible item and require the host to re-preview. Test revoke, back, order history and cancellation within the window.
- Switch Wi-Fi to cellular, background the app, reconnect, refresh during tracking and interrupt a request once. Verify visible feedback, no duplicate writes and exactly one receipt. Do not record account data or invite URLs.
