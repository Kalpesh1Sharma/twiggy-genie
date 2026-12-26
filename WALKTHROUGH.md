# Reviewer walkthrough

## Two-minute demo

| Time | Action | Evidence |
|---|---|---|
| 0–20 s | Open a fresh guest, set Bengaluru, vegetarian and a generous ₹1,500 budget. | Local art and eligible picks |
| 20–45 s | Ask for five spicy vegetarian options. Ask which is cheapest, then fastest. | Stable list, actual prices, ETA and expandable MCP trace |
| 45–70 s | Add the cheapest one. Say “Make it two.” | Same dish, changed quantity and a new total |
| 70–95 s | Review the latest preview. Confirm once for this below-threshold order. | Receipt appears only after consent |
| 95–120 s | Refresh tracking, inspect Orders and open voice settings. | Persisted order, live updates and optional speech |

If the budget is exceeded, reduce the quantity and review again. Use simulated accounts throughout. Keep tokens and group links outside recordings.

## Demonstrate the boundary

For a separate run say “Yes if it arrives early” to a preview and show that no order was created. Ask for a new preview. With a larger profile budget, raise the total above ₹2,000. The first yes must return another question. A second independent yes completes the order. In a second browser context, use a private invite to add a compatible dish and show that the host must refresh the preview.

## Five-minute technical walkthrough

1. **0–1 min** Open [architecture](ARCHITECTURE.md) and show the two entry paths. Obtain a fresh guest session privately. Explain the shared commerce signatures.
2. **1–2 min** Run the [official-client exercise](EVALUATION.md#phase-4-checks). Inspect a tool schema, the cart revision and an error result.
3. **2–3 min** Trace a quantity correction through `planner.py`, authorization and `genie/executor.py`. Show the ownership, revision and expiry checks in `commerce.py`.
4. **3–4 min** Open the [mock matrix](phase5b-matrix.json). Follow 429 to Gemini, a failed strict generation to bounded JSON recovery and a late response to local interpretation. Explain the daily reservation.
5. **4–5 min** Compare strict and safe scores, then the [load evidence](phase5b-concurrency.json). Discuss the remaining ties, menu gaps and public deployment gates.

## Requirement map

1. **Why MCP?** Another assistant can discover and invoke the same typed operations over authenticated HTTP. The browser agent uses them too.
2. **Why keep confirmation IDs in backend code?** They are short-lived capabilities. The web agent keeps the nonce away from the model and sends the browser an opaque step. An external client must protect its own ID.
3. **When should Genie ask?** A unique authorized target permits an edit. Ambiguity requires clarification. Earlier empty-bag behavior asked before an authoritative lookup. The corrected flow checks `view_cart` first.
4. **What prevents hallucinated actions?** A strict proposal schema, independent intent checks, an action allowlist and commerce revalidation. A proposed confirmation cannot purchase anything.
5. **Restaurant prompt injection?** Descriptions never become planner instructions. Returned fields are typed and the browser builds text nodes.
6. **Diet and allergens?** Profile rules only narrow. The backend normalizes aliases, supplements explicit ingredient tags and rechecks the final bag. Cross-contact cannot be guaranteed.
7. **No match?** Explain the binding constraint. No supplied meal has spice level zero. A mild option requires the customer to accept an alternative.
8. **Duplicate orders?** A write lock protects the one-use approval and snapshot. After a lost response check Orders and the current bag. An earlier empty cancellation target could look successful. Exact IDs and verified states now gate cancellation.
9. **Outage?** An HTTP 503 on Gemini interrupted a historical isolated evaluation. A separate retry passed. Automatic routing can continue to local handling when the secondary fails.
10. **Why two planning methods?** Language models cover flexible phrasing. Code handles known controls, authorization and emergency interpretation when capacity runs out.
11. **References?** A live planner once treated “Make it two” as a shortlist index. The backend now distinguishes a serving count from explicit selection and resolves against the authoritative bag.
12. **Preference isolation?** Account ID scopes saved tastes. Token, profile and conversation identify short-lived follow-up state. A new guest starts independently.
13. **Groups?** A 15-minute revocable capability exposes compatible choices for one restaurant and permits a one-unit contribution. It grants no host checkout or profile access.
14. **SQLite and one worker?** The demo benefits from atomic local transactions and simple recovery. Web approval steps, locks and circuits live in one process.
15. **Scaling later?** Measure the critical paths, move transactional data to a shared database, coordinate quotas and turns, then test concurrent workers and replay safety before scaling out.
16. **Success versus safety?** A missing dish can cause a strict failure while refusing an invalid order remains safe. Infrastructure gaps do not count as evaluated safe turns.
17. **Measured provider cost?** The historical Groq adversarial estimate is $0.00478715. Incomplete usage prevents totals for the 40-case Groq and main Gemini runs. No billing claim follows.
18. **What did a failure teach?** A tied “expensive item” is ambiguous. Choosing one merely to satisfy a fixture would damage trust. Preserve both the guard and the failing expectation.
19. **Why did 429 matter?** Twenty Groq sample turns recovered through evaluation pacing. Production sends eligible work to a secondary within the deadline and charges each attempt against capacity.
20. **What next?** Verify public TLS and real client behavior, validate container persistence, review live quality on a small budget and measure slow-client tail latency before increasing traffic.


## Longer engineering discussion

Walk through a meal from the perspective of the caller, then of the database.

- **What does the client prove?** A freshly issued bearer binds requests to one user. Show a second isolated guest, enumerate the eight schemas, then use [Inspector](MCP-CLIENT.md) to observe the second approval above ₹2,000. A change in profile or cart invalidates the old preview. Never print a confirmation ID.
- **Where can policy reject a plan?** Compare a Jain profile with a vegetarian one. Jain eligibility requires the catalogue's Jain flag in addition to applicable food rules. Demonstrate an excluded allergen and an insufficient budget. Contrast an unconstrained menu result with an eligible selection.
- **What went wrong in evaluation?** An option index conflicted with a single-line quantity edit after a cheapest-item reference. Code now distinguishes an explicit option number from a quantity. Five remaining sample misses have no exact local catalogue result. See [case analysis](README.md#evaluation).
- **What happens under provider pressure?** Admission reserves capacity before every model send. Eligible Groq errors can take the Gemini path within the same deadline. If both are unavailable, use local interpretation or ask one question. No model can issue checkout approval. Read the route and attempt counts independently. Usage gaps leave cost unknown.
- **Why Railway?** One Docker service, a local persistent volume and an HTTPS entry point fit the single-worker design. Free capacity, sleep latency, shared proxy limits and brief restart downtime are tradeoffs. Direct approvals retain their expiry across restarts. Web checkout must re-preview. The [recovery procedure](RAILWAY.md#cost-monitoring-and-rollback) includes quota and revocation reconciliation.
- **What has actually run?** Local SDK, Inspector CLI, Chromium, SQLite recovery, concurrent clients and deterministic dialogue ran against real application operations. Provider failures and speech were simulated. Historical cloud measurements predate this candidate. Remote clients, hosted CI, constrained Docker and physical devices need fresh evidence.
