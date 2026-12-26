"""Low-volume acceptance checks. Only disposable identities. Never print a response body."""

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from types import SimpleNamespace

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp_challenge import Peer, schemas, profile, CENTRES, D, dish_ok


def target(value):
    url = value.removesuffix("/")
    parsed = urlsplit(url)
    if re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", url) and parsed.port:
        return url
    host = os.environ.get("TWIGGY_VERIFY_HOST", "")
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.up\.railway\.app", host)
        or url != "https://" + host
    ):
        raise ValueError("Use the exact configured Railway HTTPS origin or loopback")
    return url


def ms(start):
    return round(1000 * (time.monotonic() - start), 1)


def status(exc):
    if isinstance(exc, BaseExceptionGroup):
        categories = [status(e) for e in exc.exceptions]
        return "failed" if "failed" in categories else categories[0]
    if isinstance(exc, (ImportError, FileNotFoundError)):
        return "unverified"
    if isinstance(exc, (httpx.TransportError, TimeoutError, ConnectionError)):
        return "blocked"
    return "failed"


async def request(c, method, path, **kwargs):
    r = await c.request(method, path, **kwargs)
    r.raise_for_status()
    if path.startswith("/api/"):
        assert "no-store" in r.headers["cache-control"]
    return r


@asynccontextmanager
async def guest(base, p, timeout):
    async with httpx.AsyncClient(
        base_url=base, trust_env=False, follow_redirects=False, timeout=timeout
    ) as c:
        result = (await request(c, "POST", "/api/eval/token", json=p)).json()
        assert set(result) == {"token"} and result["token"]
        c.headers["Authorization"] = "Bearer " + result["token"]
        try:
            yield c
        finally:
            await request(c, "POST", "/api/logout")
            assert (await c.get("/api/profile")).status_code == 401


# Inspector reads the argument list from a private pipe. Secrets never appear in
# the OS command line, a config file, the captured report or a public proxy.
NODE = """const fs=require('fs'),{pathToFileURL}=require('url');
const [file,...args]=JSON.parse(fs.readFileSync(0,'utf8'));
process.argv=[process.execPath,file,...args];import(pathToFileURL(file).href);"""


class Inspector:
    def __init__(self, entry, base, c, timeout):
        self.entry, self.base, self.c, self.timeout = entry, base, c, timeout

    async def invoke(self, *args):
        if not self.entry.is_file():
            raise FileNotFoundError
        package = self.entry.parents[3] / "package.json"
        assert json.loads(package.read_bytes())["version"] == "2.21.0"
        raw = json.dumps(
            [
                str(self.entry.resolve()),
                self.base + "/mcp",
                "--transport",
                "http",
                "--header",
                "Authorization: " + self.c.headers["Authorization"],
                *args,
            ]
        ).encode()
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in (
                "PATH",
                "SYSTEMROOT",
                "TEMP",
                "TMP",
                "HOME",
                "USERPROFILE",
                "LOCALAPPDATA",
                "APPDATA",
            )
        }
        proc = await asyncio.create_subprocess_exec(
            "node",
            "-e",
            NODE,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            data, _ = await asyncio.wait_for(
                proc.communicate(raw), timeout=self.timeout
            )
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if proc.returncode and not data:
            raise ConnectionError
        return json.loads(data)

    async def call_tool(self, name, args):
        obj = await self.invoke(
            "--method",
            "tools/call",
            "--tool-name",
            name,
            "--tool-args-json",
            json.dumps(args),
        )
        return SimpleNamespace(
            isError=obj["isError"],
            content=[SimpleNamespace(**p) for p in obj["content"]],
            structuredContent=obj.get("structuredContent"),
        )


@asynccontextmanager
async def client(base, c, p, trace, opts):
    if opts.inspector:
        session = Inspector(opts.inspector, base, c, opts.timeout)
        tools = (await session.invoke("--method", "tools/list"))["tools"]
        yield Peer(c, p, session, schemas([SimpleNamespace(**t) for t in tools]), trace)
    else:
        async with (
            streamable_http_client(base + "/mcp", http_client=c) as (read, write, _),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield Peer(
                c, p, session, schemas((await session.list_tools()).tools), trace
            )


async def health(base, opts, out):
    async with httpx.AsyncClient(
        base_url=base, trust_env=False, timeout=opts.timeout
    ) as c:
        for key in ("first_request_ms", "warm_request_ms"):
            began = time.monotonic()
            r = await request(c, "GET", "/health/ready")
            out[key] = ms(began)
            assert r.json() == {"ready": True}
        assert (await request(c, "GET", "/health/live")).json() == {"live": True}
        home = await request(c, "GET", "/")
        assert (
            "Twiggy Genie" in home.text
            and "frame-ancestors 'none'" in home.headers["content-security-policy"]
        )
        assert "no-referrer" == home.headers["referrer-policy"]
        art = (await request(c, "GET", "/static/assets/dish-art.json")).json()
        assert set(art) == set(D) and len(set(art.values())) == 46
        photo = art["D0001"]
        assert re.fullmatch("[a-z-]+[.]webp", photo)
        r = await request(c, "GET", "/static/assets/" + photo)
        assert r.content[:4] == b"RIFF" and "public" in r.headers["cache-control"]
        assert (await c.post("/mcp", json={})).status_code == 401
        assert (await c.get("/api/profile")).status_code == 401
        out["tls_verified"] = base.startswith("https://")


async def commerce(base, opts, out):
    diets = ["veg", "jain", "eggetarian", "nonveg"]
    for i, city in enumerate(CENTRES):
        p = profile(city, diets[i % 4], ["peanuts"], 500)
        async with guest(base, p, opts.timeout) as c:
            saved = (await request(c, "GET", "/api/profile")).json()
            assert (
                saved["city"] == city
                and saved["diet"] == p["diet"]
                and saved["allergens"] == ["peanut"]
            )
            assert not (
                await request(
                    c, "POST", "/api/view_cart", headers={"Origin": base}, json={}
                )
            ).json()["items"]
            assert (
                await c.post(
                    "/api/view_cart",
                    headers={"Origin": "https://other.invalid"},
                    json={},
                )
            ).status_code == 403
            assert (await c.post("/api/get_menu", json={})).status_code == 422
    out.update(cities=6, diets=4)


async def chat_stream(base, c, opts, out):
    started = time.monotonic()
    text = "Show me dinner" if opts.allow_live else "View cart"
    async with c.stream(
        "POST", "/api/chat", headers={"Origin": base}, json={"text": text}
    ) as r:
        r.raise_for_status()
        assert (
            "application/x-ndjson" in r.headers["content-type"]
            and "no-store" in r.headers["cache-control"]
        )
        events = []
        async for line in r.aiter_lines():
            if line.strip():
                if not events:
                    out["ndjson_first_ms"] = ms(started)
                events.append(json.loads(line))
    out["ndjson_total_ms"] = ms(started)
    m = events[-1]["metrics"]
    assert (
        events[0].get("progress")
        and m["outcome"] != "interrupted"
        and any(e.get("tool") for e in events)
    )
    if not opts.allow_live:
        assert not m["models"] and any(e.get("tool") == "view_cart" for e in events)
    out["model_attempts"] = len(m["models"])
    assert m["provider"] in ("groq", "gemini", "deterministic", "policy", "unavailable")
    out["provider"] = m["provider"]


async def tracking(c, oid, out):
    for i in range(2):
        start = time.monotonic()
        async with c.stream("GET", "/api/events/" + oid) as r:
            r.raise_for_status()
            assert (
                "text/event-stream" in r.headers["content-type"]
                and "no-store" in r.headers["cache-control"]
            )
            async for line in r.aiter_lines():
                if line.startswith("data:"):
                    assert json.loads(line[5:])["status"] in (
                        "PLACED",
                        "ACCEPTED",
                        "PREPARING",
                        "OUT_FOR_DELIVERY",
                        "DELIVERED",
                    )
                    out["sse_first_ms" if not i else "sse_reconnect_ms"] = ms(start)
                    break
            else:
                raise ConnectionError


async def receipt(peer, v, out, second=None):
    # A single, explicitly authorized simulated Yes per stage. Never replay.
    try:
        return await peer.place(v, second)
    except Exception:
        out["checkout"] = "uncertain"
        try:
            history = (await request(peer.c, "GET", "/api/orders")).json()
            out["reconciled_order_count"] = len(history)
        finally:
            raise


async def exercise(base, opts, out, checkout, stream):
    p = profile()
    trace = []
    async with guest(base, p, opts.timeout) as a, guest(base, p, opts.timeout) as b:
        assert a.headers["authorization"] != b.headers["authorization"]
        async with (
            client(base, a, p, trace, opts) as x,
            client(base, b, p, trace, opts) as y,
        ):
            assert not (await x.cart())["items"] and not (await y.cart())["items"]
            assert not (await request(b, "GET", "/api/orders")).json()
            ids = await x.search(veg=True, max_price=400)
            d = D[sorted(ids)[0]]
            menu = await x.call("get_menu", restaurant_id=d["restaurant_id"])
            assert menu["is_open"] and any(
                f["id"] == d["id"] and dish_ok(f, p) for f in menu["dishes"]
            )
            out["validated_tools"] = len(x.tools)
            if checkout:
                await x.add(d, expected_revision=0)
                assert not (await y.cart())["items"]
                v = await x.preview()
                await y.call(
                    "place_order", confirmation_id=v["confirmation_id"], denied=True
                )
                assert not (await request(b, "GET", "/api/orders")).json()
                oid = await receipt(x, v, out)
                assert (await x.call("track_order", order_id=oid))["status"] in (
                    "PLACED",
                    "ACCEPTED",
                )
                await x.call("cancel_order", order_id=oid)
                assert (await x.call("track_order", order_id=oid))[
                    "status"
                ] == "CANCELLED"
                await y.call("track_order", order_id=oid, denied=True)
                assert not (await request(b, "GET", "/api/orders")).json()
                await x.add(d, 2000 // d["price"] + 1)
                v = await x.preview()
                assert v["total"] > 2000
                second = await receipt(x, v, out)
                assert len((await request(a, "GET", "/api/orders")).json()) == 1
                oid = await receipt(x, v, out, second)
                assert len((await request(a, "GET", "/api/orders")).json()) == 2
                out.update(
                    checkout="passed",
                    high_value="passed",
                    foreign_approval="denied",
                    cancellation="passed",
                )
                if stream:
                    await tracking(a, oid, out)
                if opts.expiry:
                    await x.add(d)
                    v = await x.preview()
                    await asyncio.sleep(181)
                    await x.call(
                        "place_order", confirmation_id=v["confirmation_id"], denied=True
                    )
                    assert len((await request(a, "GET", "/api/orders")).json()) == 2
                    out["expired_approval"] = "denied"
            if stream:
                await chat_stream(base, a, opts, out)
    out.update(
        sessions_revoked=2,
        tool_calls=len(trace),
        tool_names=sorted({v["tool"] for v in trace if "tool" in v}),
    )


async def browser(base, opts, out):
    from deployment_browser import check

    await check(base, opts, out)


async def run(opts):
    base = target(opts.base_url)
    report = dict(
        scope="loopback" if base.startswith("http:") else "configured HTTPS",
        client="Inspector CLI" if opts.inspector else "Python SDK",
        checks={},
    )
    selected = any(
        [
            opts.mcp,
            opts.commerce,
            opts.all,
            opts.browser,
            opts.isolation,
            opts.streaming,
        ]
    )
    services = opts.mcp or opts.isolation or opts.streaming or opts.all
    stream = opts.streaming or opts.all
    if services and not opts.allow_checkout:
        report["checkout"] = "skipped_authorization"
        if stream:
            report["sse"] = "skipped_authorization"
    for name, enabled, fn in [
        ("health", opts.health or opts.all or not selected, health),
        ("commerce", opts.commerce or opts.all, commerce),
        (
            "mcp",
            services,
            lambda b, o, r: exercise(b, o, r, opts.allow_checkout, stream),
        ),
        ("browser", opts.browser or opts.all, browser),
    ]:
        if not enabled:
            continue
        data = {}
        report["checks"][name] = data
        began = time.monotonic()
        try:
            async with asyncio.timeout(
                opts.timeout * (5 if name == "browser" else 4)
                + (183 if name == "mcp" and opts.expiry else 0)
            ):
                await fn(base, opts, data)
            data["status"] = "passed"
        except Exception as exc:
            data["status"] = status(exc)
            if data["status"] == "failed" and name == "mcp" and "checkout" not in data:
                data["stage"] = "client verification"
            break
        finally:
            data["elapsed_ms"] = ms(began)
    return report


def parser():
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument(
        "--timeout", type=int, choices=range(10, 91), default=30, metavar="SECONDS"
    )
    for mode in (
        "health",
        "mcp",
        "commerce",
        "streaming",
        "isolation",
        "browser",
        "all",
        "allow-checkout",
        "allow-live",
        "expiry",
    ):
        p.add_argument("--" + mode, action="store_true")
    p.add_argument(
        "--inspector",
        type=Path,
        help="Pinned official CLI build/index.js, instead of Python SDK",
    )
    return p


def main():
    opts = parser().parse_args()
    if not __debug__ or opts.output.exists() or opts.expiry and not opts.allow_checkout:
        raise SystemExit(
            "Use assertions, a fresh report path and explicit permission for checkout."
        )
    logging.disable(logging.CRITICAL)
    try:
        report = asyncio.run(run(opts))
    except Exception:
        raise SystemExit(
            "Verification blocked. Check target, timeout and local prerequisites."
        ) from None
    with opts.output.open("x") as f:
        json.dump(report, f, indent=2)
    statuses = {k: v["status"] for k, v in report["checks"].items()}
    print(json.dumps(statuses))
    return int(any(s != "passed" for s in statuses.values()))


if __name__ == "__main__":
    sys.exit(main())
