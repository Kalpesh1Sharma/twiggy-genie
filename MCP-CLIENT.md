# Connect a disposable client

Start the [offline service](README.md#run-on-windows) with its own empty database. In a second shell set the following variables. For an approved remote run use the exact owner configured HTTPS origin from the [Railway procedure](RAILWAY.md#edge-acceptance). Use the identical catalogue on both ends.

```powershell
$base='http://127.0.0.1:8000'
$py='.\.venv\Scripts\python.exe'
& $py -B verify_deployment.py --base-url $base --health --mcp --output ("owner-sdk-read-"+[guid]::NewGuid()+".json")
```

The official Python SDK initializes Streamable HTTP at `$base/mcp` without a trailing slash. The client compares all eight names, input and output schemas, profile isolation and live catalogue results. No API key is needed. An empty or expired bearer returns 401. An incorrect browser origin returns 403. Check Host and URL spelling before diagnosing a handshake failure.

## Inspector CLI

Use the [official CLI](https://github.com/modelcontextprotocol/inspector/blob/main/clients/cli/README.md) from a trusted, fresh local install. Version 2.21.0 was exercised with Node 26.14.0 and npm 11.21.3. Check the package engine range before use. Keep the package and its temporary files outside the repository.

```powershell
$dir=Join-Path $env:TEMP ("twiggy-inspector-"+[guid]::NewGuid())
npm.cmd install --prefix $dir --no-audit --no-fund --ignore-scripts @modelcontextprotocol/inspector@2.21.0
$cli=Join-Path $dir 'node_modules\@modelcontextprotocol\inspector\clients\cli\build\index.js'
& $py -B verify_deployment.py --base-url $base --mcp --timeout 60 --inspector $cli --output ("owner-inspector-read-"+[guid]::NewGuid()+".json")
```

The wrapper passes arguments through a private subprocess pipe. It does not expose a proxy, put authorization or confirmation IDs in a command line, or save raw tool responses. Use only a verified package path. Each CLI operation opens an initialized HTTP client. The SDK instead keeps the connection for a session. Both use a new guest pair per run and revoke on normal exit.

For deliberately authorized simulated orders only, run each command separately. The expiry case waits 181 seconds. Allow time for tool discovery and checkout. The control prompt for streaming is View cart.

```powershell
& $py -B verify_deployment.py --base-url $base --mcp --streaming --allow-checkout --expiry --timeout 60 --output ("owner-sdk-order-"+[guid]::NewGuid()+".json")
& $py -B verify_deployment.py --base-url $base --mcp --streaming --allow-checkout --expiry --timeout 60 --inspector $cli --output ("owner-inspector-order-"+[guid]::NewGuid()+".json")
```

## Manual inspection and compatible assistants

Only use a client supporting remote Streamable HTTP and a protected custom Authorization header. A client restricted to OAuth requires a different integration. Use a private local Inspector interface only on loopback with its own authentication enabled. Never forward the interface or proxy. Do not share recordings, URLs containing secrets, clipboard history or terminal transcripts. Use synthetic data. Do not delegate consent to the assistant.

```powershell
$p='{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
$a=(Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType 'application/json' -Body $p).token
$b=(Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType 'application/json' -Body $p).token
```

Each successful call returns a new token and isolated user. Use a private secret-input mechanism to supply `Bearer <token>`. If the client cannot accept it safely, use the CLI wrapper. Keep each guest in a separate client.

1. Initialize A, list tools and compare the [eight contracts](README.md#bearer-token-and-real-mcp-client). Search with `search_restaurants` using `veg=true` and `max_price=400`. Select an open result with `get_menu` and inspect the actual allergen list and total.
2. Read `view_cart` and pass its revision, one eligible dish ID and quantity one to `add_to_cart`. Verify the line and total. B must have an empty cart and order history.
3. Call `preview_order` on the current revision. Read the total and request explicit consent. Only then pass the returned confirmation ID to `place_order`. A different session owner, an edit or 180 seconds of age invalidates the approval. A total over ₹2,000 on a sufficiently funded guest requires two separate consents. The first produces a new challenge and must leave history unchanged.
4. Call `track_order` with the receipt ID. On explicit request call `cancel_order` within 30 seconds and check CANCELLED. B cannot track A's order. Inspect `isError` and structured content. Refresh a stale preview before soliciting new approval. After an interruption read history and cart before taking any further action.
5. Disconnect and revoke both disposable sessions in that same private shell.

```powershell
foreach ($session in @($a,$b)) {
  Invoke-RestMethod -Method Post -Uri "$base/api/logout" -Headers @{Authorization="Bearer $session"} | Out-Null
}
Remove-Variable a,b,session
```

Local SDK and CLI evidence each covers 28 tool calls, both checkout levels, rejection of foreign and expired approval, cancellation, tracking, SSE reconnect and two revoked guests. Interactive GUI, third-party assistant and public HTTPS evidence remain pending.
