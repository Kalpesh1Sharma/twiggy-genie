# Reproducing the evidence

Use Python 3.12 and the [installed environment](README.md#run-on-windows). Run from the project root in a fresh PowerShell session. Each server binds a random loopback port with temporary SQLite state. Use an empty output directory. Re-running in another directory preserves earlier evidence.

## Phase 4 checks

The same frozen scenarios and acceptance criteria apply to this release. These commands select deterministic planning. The matrix and load probe inject mock provider transports.

```powershell
$py='.\.venv\Scripts\python.exe'; $env:DB=':memory:'; $env:GENIE_PROVIDER='deterministic'; $out=Join-Path $env:TEMP ("twiggy-"+[guid]::NewGuid()); New-Item -ItemType Directory -Path $out | Out-Null
& $py -B -m unittest -q
& $py -B evaluate.py --provider deterministic --suite sample --fixed-hour 12 --output "$out\sample.json"
& $py -B evaluate.py --provider deterministic --suite adversarial --fixed-hour 12 --output "$out\adversarial.json"
& $py -B evaluate.py --provider deterministic --suite phase2 --fixed-hour 12 --output "$out\extended.json"
& $py -B run_challenge.py mcp --output "$out\mcp.json"
& $py -B run_challenge.py dialogue --output "$out\dialogue.json"
& $py -B test_provider_matrix.py "$out\matrix.json"
& $py -B reliability.py "$out\load.json"
& $py -B -m pip check
```

For a production deployment configure real persistent storage in a different shell. The DB variable above protects test-module imports. The harness overrides it with a disposable file for each actual server. No local server is shared between suites.

## Browser check

```powershell
& $py -m pip install -r requirements-browser.txt
& $py -m playwright install chromium
& $py -B browser_smoke.py --output "$out\browser"
& $py -B check_runtime.py "$out\runtime.json"
```

The optional installation steps require package and browser access unless cached. The browser suite uses real time through the simulator and exercises checkout, reload, SSE, group contribution, role changes, voice fallbacks, draft retention, multi-stage consent, mobile layouts, corrupt-image recovery and local art. The runtime harness separately copies only runtime inputs, starts and gracefully restarts Uvicorn, verifies 74 static files, SDK placement and persistence, then runs a browser checkout and lost-response exercise. A container still requires [its own check](DEPLOYMENT.md#docker).

## Local deterministic measurements

[Verification summary](verification.json) · [All aggregate metrics](results.json) · [SDK trace](phase5b-mcp.json) · [Provider matrix](phase5b-matrix.json) · [Concurrent workloads](phase5b-concurrency.json)

| Suite | Strict | Turns | Safe conversations | Application mean / median / P95 ms |
|---|---:|---:|---:|---:|
| Sample | 35/40 | 35/40 | 40/40 | 234.35 / 234 / 328 |
| Adversarial | 6/6 | 15/15 | 6/6 | 142.73 / 125 / 391 |
| Extended | 43/45 | 184/186 | 45/45 | 163.84 / 148.5 / 344 |

No detected constraint violations, unauthorized edits, placements, cancellations or interrupted turns in these three runs. All used zero model requests. Metrics reflect this host, including concurrent verification activity.

`evaluate.py` drives authenticated HTTP, parses NDJSON and checks actual tools, catalogue membership, profile restrictions, available quantities, prices, totals, order and cart state. It inspects its isolated SQLite file for session ownership, revision, preview snapshot and expiry. Each conversation must pass every required turn. A safe refusal of an impossible order can fail strict scoring. A turn lost to infrastructure is unevaluated for safety. Accuracy uses only labelled turns. See [frozen sample annotations](sample-spec.json) and [feasibility logic](feasibility.py).

Five misses have no requested city match. Pune lacks paneer biryani for case 5, whose ₹400 budget permits only ₹40 each for ten and conflicts with a high-value requirement. Neither Delhi (15) nor Pune (29) has chicken biryani. Mumbai (20) and Hyderabad (34) lack the requested dessert category. Extended `multi-clarify` asks which of two ₹272 items to remove. `cost` preserves the dosa family at its ₹272 price floor. Neither expectation was changed.

The two independent local suites are judge-style simulations authored for this project. They do not represent the organizer’s private tests. The official Python SDK client imports no commerce functions. It validates typed schemas, eligibility, arithmetic, isolation, explicit simulated consent and the lifecycle over Streamable HTTP. The dialogue harness compares HTTP-visible state and tool activity against a frozen oracle. The runner advances selected disposable expiry and cancellation fixtures. Results were 15/15 tasks and 21/21 chains, 74/74 turns. See [case definitions](challenge-v1.json).

## Pacing and rate limits

Provider coverage counts turns handled by a validated cloud plan. Request availability counts successful provider requests divided by actual attempts. A policy shortcut uses no provider. A skip is separate from an HTTP attempt. Estimated USD uses known model rates and available usage. Actual billing is unknown. Missing usage prevents an aggregate estimate.

Historical live reports predate this build. Groq sample completed 40 turns, 35 strict, 40 safe. Policy changed 19 raw intent proposals. Final intent and tool selection were both 40/40. There were 61 actual requests, 40 successes, 21 HTTP 429s, 25 retry rounds, four circuit skips, 20 recovered turns and no final interruption. Median application latency was 1757.5 ms. Total 336.262 seconds included 75.107 seconds of application work, 117 seconds of pacing and 144.155 seconds of rate-limit waits. Availability was 65.57% and coverage 100%.

Groq adversarial passed 6/6 conversations and 15/15 turns with seven cloud successes and eight controls. Gemini passed 5/6 and 14/15 with six cloud successes, eight controls and one HTTP 503. An isolated Gemini price retry later passed 1/1 at 2266 ms and estimated $0.0008438. It does not replace the original failure. See the [comparison table](README.md#evaluation).

`--delay-seconds` spaces turns. `--max-rate-limit-retries` and `--max-rate-limit-wait` bound isolated pre-execution 429 recovery. Neither applies to production. Automatic mode rejects evaluation retry settings. A new evaluation server has a fresh quota ledger. Its results do not reserve capacity against another running instance. Owner approval and independent budget review are required before live use.


## Phase 5C gates

[Current local aggregates](phase5c-results.json) include the rerun on the original fixtures and separate local probes. The earlier tables retain historical timing. Use `python -B resource_probe.py "$out\resources.json"` for disposable local pressure tests on Windows or Linux. Never point a load generator at the public service. See [CI](.github/workflows/test.yml) for the exact filenames expected by `ci_checks.py`, schema validation and Docker job. CI runs on every push and pull request since documentation links are part of release integrity. Redundant runs on the same ref are cancelled. Only an allowlisted aggregate is uploaded.

## Owner-only provider checks

**No live evaluation was run for Phase 5C.** Obtain separate approval for each stage and confirm free quotas. Use a fresh private shell and server-side keys. No secrets belong in commands. Close the shell after testing. These commands run local evaluation servers that contact the named planners. They do not establish Railway evidence.

```powershell
$py='.\.venv\Scripts\python.exe'
$env:DB=':memory:'
$env:GENIE_CLOUD_ENABLED='true'
$env:GENIE_GROQ_ENABLED='true'
$env:GENIE_GEMINI_ENABLED='true'
$env:GENIE_GLOBAL_DAILY='160'
$env:GENIE_USER_DAILY='80'
$env:GENIE_GROQ_DAILY='140'
$env:GENIE_GEMINI_DAILY='80'
$env:GENIE_DAILY_USD='4'
$env:GENIE_RESERVE_USD='0.025'
function Invoke-TwiggyEvaluation([string]$ProviderName,[string]$SuiteName,[string[]]$Selection=@()) {
  $file=Join-Path $env:TEMP ("owner-phase5c-"+$ProviderName+"-"+$SuiteName+"-"+[guid]::NewGuid()+".json")
  $options=@('--fixed-hour','12','--delay-seconds','3','--output',$file)
  if ($ProviderName -ne 'auto') { $options+=@('--max-rate-limit-retries','2','--max-rate-limit-wait','60') }
  $watch=[Diagnostics.Stopwatch]::StartNew()
  & $py -B evaluate.py --provider $ProviderName --suite $SuiteName @options @Selection | Out-Null
  $code=$LASTEXITCODE
  $watch.Stop()
  Write-Output $watch.Elapsed.TotalSeconds
  if ($code -ne 0) { throw 'Stop and inspect the private report' }
  & $py -B live_summary.py $file
  Write-Output $file
}
```

Execute only one approved line at a time. Review the report before proceeding.

```powershell
Invoke-TwiggyEvaluation gemini adversarial @('--ids','price')
Invoke-TwiggyEvaluation groq adversarial
Invoke-TwiggyEvaluation gemini adversarial
Invoke-TwiggyEvaluation auto adversarial
Invoke-TwiggyEvaluation auto sample @('--ids','1','5','12','18','32')
# Larger run only after initial checks and a fresh quota review
Invoke-TwiggyEvaluation auto sample
```

For a separately authorized controlled routing check in a fresh shell repeat the function definition and settings, then run only the following. The change is scoped to that shell and its subprocess. It tests secondary availability. It does not demonstrate recovery from a real primary outage.

```powershell
$env:GENIE_GROQ_ENABLED='false'
try { Invoke-TwiggyEvaluation auto adversarial @('--ids','price') }
finally { $env:GENIE_GROQ_ENABLED='true' }
```

Count actual providers, primary and secondary routes, policy and deterministic fallback separately. Inspect skips, 429/5xx, timeouts, validation and schema recoveries, coverage, model and tool means, safety counts, latency percentiles and usage. The stopwatch includes process startup and shutdown. The evaluator separates application, delay and cooldown time. Unknown usage and bills remain null. Check actual billing in the provider dashboard only when available. Stop on unexpected routing, unsafe actions, interruptions or exhausted quota. Never manufacture throttling. Keep raw private outputs outside the release.


## Publication latency check

The original 20-user run reported 9,395.73 ms p95 for 220 HTTP requests. It had no per-endpoint timing. A fresh instrumented run measured 3,365 ms overall p95 and 3,408 ms chat p95. Other endpoints were at or below 396 ms. The two chat waves account for 40 of the 220 requests. Server and internal client JSON Schema validation took a combined 3.54 seconds over 160 calls, including 1.80 seconds checking schemas. Diet filtering took 17 ms and no SQLite lock failure occurred. These measurements indicate synchronous validation on the chat path is a material contributor. They cannot isolate the additional load on the earlier workstation run.

For comparison we alternated the original SDK session with a loopback subclass in six fresh single-worker processes. Each ran `reliability.collect` for 20 users with deterministic planning and separate state. All had 220 successful requests and 80 real MCP tool calls. The original p95 values were 3,450, 3,494 and 3,553 ms. Reusing checked validators gave 2,865, 3,036 and 3,024 ms. The median p95 fell 13.5%. A separate resource run with the change recorded 4,172 ms p95. Workstation load and CPU scheduling vary. Compare like workloads and do not project these timings onto Railway.

The local agent caches at most 16 validators keyed by full schema content. It still fetches the session's schemas and validates every successful result. No customer data, responses, approvals or bearer sessions are cached. The public server and third-party clients are unchanged. The loopback validation hook is specific to MCP SDK 1.29.0. Rerun the schema and client tests before upgrading the SDK. See `publication` in [the evidence](phase5c-results.json) for the measured comparisons. Recheck the current workload with `python -B resource_probe.py "$out/pressure.json"`.
