# Submission evidence and release gates

These are rubric weights. Scoring belongs to the judges. M and G identifiers below are a working crosswalk to the supplied project materials. The owner confirmed the challenge has unlocked. [Current results](phase5c-results.json) summarize the checks. Raw synthetic traces and detailed screenshots are confined to the private review.

| Area and weight | Source | Tests and command | Evidence and local status | Limit and remaining external check |
|---|---|---|---|---|
| M1 Auth and data model · 10 | `app.py`, `commerce.py`, `genie/maintenance.py` | `test_system.py`, `test_phase5b.py`, `test_phase5c.py` · A, H | Pass locally. Fresh token, six cities, four diets, restart and backup | Shared proxy limits. Verify fresh hosted guest and persistence across service replacement |
| M2 Commerce API · 15 | `commerce.py` and generated REST endpoints in `app.py` | `test_system.py`, `test_phase4.py` · A, B | Pass locally. Same eligibility, one restaurant, revisions, preview, order, tracking, cancel | Simulated delivery. Repeat on HTTPS with synthetic data |
| M3 MCP server · 20 | `commerce.py`, `app.py`, `mcp_challenge.py` | `test_phase5b.py` · B, H | 15/15, eight typed tools. SDK and Inspector CLI each completed 28 calls | Remote Streamable HTTP, TLS, public bearer and assistant connection pending |
| M4 Agent quality · 20 | `agent.py`, `planner.py`, `genie/executor.py`, `genie/providers.py` | `test_planning.py`, `test_phase161.py`, `test_dialogue.py` · A, C, D | 21/21 independent chains, 74/74 turns. Mock providers 41/41 | Catalogue gaps and ambiguous ties. Live automatic routing requires quota approval |
| M5 Guardrails · 15 | `genie/authorization.py`, `commerce.py`, `genie/operations.py` | `test_remediation.py`, `test_phase5b.py`, `test_phase5c.py` · A, B, D | Zero detected violations or unauthorized edits, placements or cancellations. Invalid, expired, reused and foreign approvals rejected | Allergen metadata cannot prove absence of cross-contact. Recheck through real edge |
| M6 Evals · 10 | `evaluate.py`, `ci_checks.py`, `run_challenge.py` | `test_phase2.py` · B, C, D | 35/40 strict, 40/40 safe, 6/6 adversarial, 184/186 extended turns | Five sample misses and two extended misses remain. No claim about hidden cases |
| Engineering · 10 | `Dockerfile`, `railway.json`, `genie/storage.py`, `.github/workflows/test.yml` | `test_phase5c.py` · A, F, H | 350 local tests. Schema, 74 static files and runtime restart checked | See [hosted CI](https://github.com/Kalpesh1Sharma/twiggy-genie/actions/workflows/test.yml) for container results. Hosted application, usage and Railway volume checks remain pending |
| G1 Streaming and visible tools | `app.py`, `static/transport.js` | `browser_smoke.py` · E, H | NDJSON, progressive trace and interrupted receipt checked | Verify edge flushing and slow networks |
| G2 Reorder and saved preferences | `genie/memory.py`, `genie/executor.py` | `test_dialogue.py` · C, E | Account isolation, forget and revalidated reorder | Verify on hosted restart. Web steps are process-local |
| G3 Tracking | `commerce.py`, `app.py` | `test_phase5b.py` · E, H | SSE, disconnect, logout, selected receipt, terminal state | Simulated one-minute lifecycle. Mobile background and reconnect pending |

## Bonus coverage up to 30

| Feature | Source and test | Evidence | External limit |
|---|---|---|---|
| Voice input and output | `static/`, `browser_smoke.py` · E | Draft, denial, fallback, mute and mock synthesis passed | Physical microphone and speech engine pending |
| Hinglish | `genie/language.py`, `test_phase161.py` · A, D | Local multilingual interpretation checks | Speech and new dialects unverified |
| Group ordering | `app.py`, `commerce.py`, `browser_smoke.py` · A, E | Two browser contexts, limited invite and stale preview rejection | Two physical phones pending |
| Time of day | `genie/ranking.py`, `test_phase2.py` and `test_phase4.py` · A, E | Local ranking and artwork checks | Recheck local meal boundaries on host. No weather integration |

## Commands and gates

Use an isolated environment with original data from [setup](README.md#run-on-windows). Commands A through E use [these PowerShell variables](EVALUATION.md#phase-4-checks). Use fresh output paths.

- A · `& $py -B -m unittest -q`
- B · `& $py -B run_challenge.py mcp --output "$out/mcp.json"`
- C · `& $py -B run_challenge.py dialogue --output "$out/dialogue.json"`
- D · `& $py -B test_provider_matrix.py "$out/matrix.json"` and `& $py -B evaluate.py --provider deterministic --fixed-hour 12 --suite sample --output "$out/sample.json"`. Repeat for `adversarial` and `phase2` with distinct filenames.
- E · `& $py -B browser_smoke.py --output "$out/browser"` after installing Chromium.
- F · `python -B docker_check.py` with a Linux engine. Public ZIP validation uses `python -B preflight.py Twiggy-Phase5C-Release.zip`.
- H · [Client acceptance](MCP-CLIENT.md) and [host checks](RAILWAY.md#edge-acceptance) against the owner's assigned host only.

## Artwork provenance

The supplied Phase 3 kit describes the three example food illustrations and tracking map as generated for this project. Byte comparisons matched those four WebPs, the logo, rider, placeholder, seven animated Genie SVGs and design tokens to the kit. The local reduced-motion stills derive from the mascot artwork. All 43 additional food WebPs matched the supplied Phase 4 ZIP byte for byte. The complete 46-family mapping and screenshots use these assets. No external font files are bundled.

The owner confirmed that all project artwork was generated with ChatGPT during development and approved publication of the illustrations, branding, tracking artwork, mascots and screenshots in this repository. This approval does not establish a general license for reuse. The competition dataset is distributed separately by the organizer.

## Release checklist

- [x] Owner confirmed challenge unlock and approved the project artwork and public GitHub release.
- [x] Verify the official organizer ZIP against all six digests. Public package excludes original data bytes and includes [integrity setup](RAILWAY.md#catalogue).
- [ ] Confirm the right to serve the original catalogue on the competition demo. Set the non-secret URL via the [build guide](RAILWAY.md#build-variables) after authorization.
- [ ] Review installed dependency notices before redistributing binaries. Runtime pins refer to separately installed packages. Metadata includes MIT, BSD, Apache, PSF and MPL terms. Local SVGs and system font references require no bundled font download.
- [ ] Require green CI including Docker on the current commit before deployment. Recheck the file manifest on every release.
- [ ] Approve Railway access, verify Free eligibility, grant the selected repository only and perform [service acceptance](RAILWAY.md).
- [ ] Approve any live model calls separately, record the actual budget and run [controlled checks](EVALUATION.md#owner-only-provider-checks).
- [ ] Complete [device verification](RAILWAY.md#physical-device-checklist), then add the verified links, current run IDs and repeat package integrity checks.
