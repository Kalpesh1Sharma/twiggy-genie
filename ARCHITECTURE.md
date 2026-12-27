# How an order reaches SQLite

```mermaid
flowchart TB
    P[HTTPS edge] --> F[One FastAPI worker]
    F --> U[Local assets and browser]
    U -->|Bearer| R[REST and NDJSON chat]
    X[Other assistant] -->|Fresh eval token| F
    X -->|Bearer and Streamable HTTP| M[FastMCP /mcp]
    R --> T[Session and user turn lock]
    T --> G[Consent and deterministic controls]
    G -->|Flexible request| A[Planner router]
    G --> V[Authorization and reference checks]
    A --> V
    V --> E[Executor]
    E -->|Private loopback client| M
    M --> C[Commerce operations]
    R --> C
    C --> D[(Local SQLite WAL)]
    C -->|Status derived from elapsed time| S[Authenticated SSE]
    S --> U
```

The reverse proxy forwards both public paths to the same worker. `app.py` matches the host and browser origin and authenticates each protected request. A successful token lookup binds an integer user ID and a session digest in context variables. New accounts use a random salt and scrypt. Session and invite secrets are stored as SHA-256 digests. The browser keeps the bearer in session storage for refresh and sends it only as a header. A group link carries a separate short-lived capability in a URL fragment, removed on entry. A guest can read compatible menu choices and contribute one serving at a time. The host retains checkout authority.

The agent opens a new SDK client session with the original bearer. `commerce.py` publishes the same eight typed functions through REST and MCP. Wrappers run blocking SQLite work in threads with request context. No planner or cloud key is required for direct tools. The server ignores restaurant descriptions as instructions. It supplies actual IDs, prices, INR totals, minutes and availability from the catalogue.

## Planning and recovery

```mermaid
flowchart LR
    I[User turn] --> L{Known control?}
    L -->|Yes| K[Code]
    L -->|No| B[Check key, circuit, capacity]
    B --> Q[Reserve in SQLite]
    Q --> G[Groq]
    G -->|Schema generation failure| J[Bounded JSON recovery]
    J -->|Failed| D[Eligible Gemini]
    G -->|Busy or unavailable| D
    D -->|Failed| F[Local plan or clarify]
    G --> S[Validated intent]
    J --> S
    D --> S
    S --> A[Independent Python checks]
    F --> A
    K --> A
```

The diagram shows automatic routing. Both providers pass through the same admission and reservation gates. A per-user and global token bucket precede a short `BEGIN IMMEDIATE` that checks daily counts and estimated reservations. The transaction closes before network I/O. A conservative reservation can outlive a cancelled or skipped call. Only an actual send counts in model metrics. Details and defaults are in the [operations guide](DEPLOYMENT.md).

The model receives the bounded current input, four recent intent/outcome tuples, filters, numeric options and constraints. Raw order IDs, addresses, full chat history, catalogue descriptions and approvals are unnecessary. Requests over the limit are rejected intact. Structured output passes through a strict Pydantic vocabulary with duplicate-key rejection. The model cannot propose the checkout operation. `planner.py` and `genie/authorization.py` cross-check intent, explicit language, quantity, references and constraints. `ChatTools` restricts calls to authorized actions. The executor re-reads the bag before resolving an implicit edit. Shortlist references expire, and a bare quantity never chooses a shortlist row.

```mermaid
stateDiagram-v2
    [*] --> Closed
    Closed --> Open: outage, throttle or bad configuration
    Open --> HalfOpen: monotonic deadline reached
    HalfOpen --> Closed: one successful probe
    HalfOpen --> Open: failed probe
    Closed --> Closed: input-specific rejection
```

Each provider has independent state. An epoch protects against a late success resetting a newer failure. Other requests skip a running probe. An open Groq schema path permits validated JSON-object mode for 120 seconds. Generic bad output goes to the next eligible provider. Credentials, permission, unavailable model, recognized quota and permanent parameter errors suspend planning longer. HTTP 429 honors seconds or HTTP-date Retry-After. Temporary server, network and timeout failures use bounded exponential delays with jitter on repeated failures. A long server-specified backoff takes precedence. Production never sleeps for the cooldown. A bounded wait is allowed for saturated capacity when no alternative is available. Permits release in `finally`. Evaluation pacing is isolated in `genie/eval_router.py`.

## Checkout protocol

```mermaid
sequenceDiagram
    participant U as User
    participant A as Agent or external client
    participant C as Commerce
    participant D as SQLite
    A->>C: Edit with expected revision
    C->>D: Validate, increment revision, revoke preview
    A->>C: preview_order
    C->>D: Save user, nonce digest, revision, snapshot and expiry
    C-->>A: Summary and private confirmation ID
    A-->>U: Exact summary
    U->>A: Explicit yes
    A->>C: place_order with ID
    opt Above INR 2000
      C-->>A: Rotate nonce and request second confirmation
      A-->>U: Ask again
      U->>A: Second explicit yes
      A->>C: place_order with second ID
    end
    C->>D: Revalidate and atomically insert order, clear bag and consume approval
    C-->>A: Receipt
```

Cart revisions, session expiry after acquiring the write lock, the 180-second expiry, the owner, the snapshot and a fresh computation of restaurant, diet, allergen, spend and time rules all constrain the write. Two competing checkouts can consume the approval once. An invitation contribution changes the revision. Saving a profile clears the bag, invite, approval and conversation records. Conditional language cannot approve. A web preview uses a private process-local nonce plus a browser step. Another turn consumes that opportunity. External assistants must also collect consent. A server cannot observe the human conversation behind an external client.

## Data model

SQLite stores the profile, cart and monotonic cart revision on each user. Sessions link bearer digests to a user and expiry. Approval rows bind the owner, cart revision, snapshot, stage and expiry to a nonce digest. A successful checkout consumes the approval and writes an order snapshot. Order status derives from creation time and cancellation. Invites, conversation state and saved food preferences have separate lifetimes. The read-only restaurant and dish catalogue joins by restaurant ID. Local transactions simplify consent and concurrency but one writable volume limits scale-out.

## Persistence and interruptions

Temporary conversation state is scoped by user and the digest of token, conversation ID and profile. Six intent tuples are retained, with a 30-minute default lifetime and a 15-minute shortlist cap. Explicit food preferences and history are user-specific. SQLite startup is additive. Indexed sweeps remove expired operational records and eligible inactive guests. Registered profiles and completed orders survive restart.

An interrupted mutation is reconciled through authoritative bag or order reads. The UI discards the stale step and retains a draft when possible. A failed read leaves the outcome uncertain. There is no automatic replay. The simulator advances every 15 seconds to delivery after 60. SSE checks session validity each second, sends changes and closes on terminal status. Reconnection starts with a fresh order read and allows three bounded retries.

One process owns turn locks, web approval steps, admission buckets, metrics and provider circuits. A restart requires a fresh web preview. Durable approvals for direct clients still expire normally. Multiple workers would need shared sequencing, atomic admission and consistent approval state. See [deployment constraints](DEPLOYMENT.md).


## Deployment boundary

```mermaid
flowchart LR
  Web[Browser] -->|HTTPS| Edge[Railway edge]
  Client[Remote MCP client] -->|HTTPS bearer| Edge
  Edge -->|preserved Host and Origin| Service[Single Uvicorn worker]
  Service -->|loopback PORT| MCP[Authenticated /mcp]
  MCP --> State[(Mounted SQLite WAL)]
  Service --> State
  Service -->|NDJSON and SSE| Edge
  Service -->|optional planning only| Providers[Groq then Gemini]
```

The Railway deployment serves the UI and authenticated MCP on the same HTTPS origin. Hosted checks verified public TLS and authenticated browser requests. The internal forwarding chain and production resource ceilings were not inspected. The application computes the Railway browser origin from the configured exact host. The server ignores forwarded identity information. This protects origin and admission decisions at the cost of sometimes sharing an IP bucket behind the edge.

A web request streams progress, structured tool events and an authoritative final record. Tracking uses a separate authenticated SSE stream, checks session validity during the simulation and ends on terminal status. Event intervals are short during the active order, so there is no background heartbeat. A disconnect triggers reconciliation on reconnect. No stream retries a committed write. The container validates its state mount before opening SQLite. Only one worker owns in-memory approvals and circuits. See [deployment](RAILWAY.md) for lost-response handling, backup, recovery and scaling constraints.

Structured model output narrows the proposal space. Even a schema-valid plan may omit a constraint or choose the wrong reference. Authorization is independent and the transaction rechecks every invariant. Cloud failure can reduce language coverage. With incomplete usage telemetry, neither total cost nor actual billing can be inferred from an admission reservation.


## Loopback validation

The agent opens its own authenticated MCP session for each turn. Discovery remains session-specific. The internal SDK subclass shares only a bounded set of checked output-schema validators across sessions. Each response must satisfy its actual schema, including a changed schema under an existing tool name. A missing schema or result interrupts processing. Server-side validation remains independent. See [measurements and upgrade checks](EVALUATION.md#publication-latency-check).
