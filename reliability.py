"""Local-only HTTP load probe. Writes aggregate results and no user content."""

import argparse
import asyncio
import json
import math
import os
import statistics
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import httpx

from genie.server import LocalServer


def measured_app():
    """Record SQLite errors in the local test process without changing HTTP responses."""
    import atexit
    import sqlite3
    from contextlib import contextmanager
    import commerce
    from genie.operations import stats

    original = commerce.db

    @contextmanager
    def observed(*args, **kwargs):
        try:
            with original(*args, **kwargs) as conn:
                yield conn
        except sqlite3.Error as exc:
            if getattr(exc, "sqlite_errorcode", 0) & 255 in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            ):
                stats["lock_failures"] += 1
            raise

    commerce.db = observed
    from app import app

    @atexit.register
    def write():
        Path(os.environ["DB"]).with_suffix(".counts").write_text(
            json.dumps(dict(stats))
        )

    return app


def mock_app():
    """Uvicorn test factory. No transport other than MockTransport can reach a planner."""
    from genie.config import Settings
    from genie.providers import Router

    plan = json.dumps(dict(intent="search"))
    import planner

    failures = 0

    async def respond(req):
        nonlocal failures
        if "groq" in req.url.host:
            if "lunch" in req.content.decode().split('"role":"user"')[-1]:
                await asyncio.sleep(1.5)
            elif failures == 0:
                failures += 1
                return httpx.Response(503)
            return httpx.Response(
                200, json={"choices": [{"message": {"content": plan}}]}
            )
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": plan}]}}]}
        )

    cfg = Settings(
        _env_file=None,
        provider="auto",
        GROQ_API_KEY="mock",
        GEMINI_API_KEY="mock",
        enable_provider_fallback=True,
        enable_deterministic_fallback=True,
    )
    planner.router = Router(cfg, httpx.MockTransport(respond))
    return measured_app()


async def wave(base, n, pressure=False):
    latency = []
    status = Counter()
    errors = Counter()
    measures = Counter()
    start = time.perf_counter()
    async with httpx.AsyncClient(base_url=base, trust_env=False, timeout=25) as c:

        async def send(path, data=None, auth=None, sse=False, expected=200):
            at = time.perf_counter()
            try:
                async with c.stream(
                    "POST" if data is not None else "GET", path, json=data, headers=auth
                ) as r:
                    status[r.status_code] += 1
                    if r.status_code != expected:
                        measures["unexpected_http"] += 1
                        raise AssertionError("status")
                    if expected == 429:
                        assert int(r.headers["Retry-After"]) > 0
                        measures["expected_throttles"] += 1
                        return
                    if sse:
                        first = await anext(r.aiter_lines())
                        assert (
                            first.startswith("data: ")
                            and json.loads(first[6:])["status"]
                        )
                        measures["tracking"] += 1
                        return
                    payload = await r.aread()
                    if path == "/api/chat":
                        events = [json.loads(line) for line in payload.splitlines()]
                        m = events[-1]["metrics"]
                        assert m["outcome"] not in ("interrupted", "rejected")
                        measures["attempts"] += len(m["models"])
                        measures["open_skips"] += sum(
                            a["reason"] == "circuit_open" for a in m["skipped"]
                        )
                        measures[m["route"]] += 1
                        assert any(e.get("recommendations") for e in events)
                        return m["provider"]
                    return json.loads(payload)
            except Exception as exc:
                errors[type(exc).__name__] += 1
                raise
            finally:
                latency.append((time.perf_counter() - at) * 1000)

        async def join(i):
            user = await send(
                "/api/eval/token",
                dict(city="Bengaluru", diet="veg", budget=5000, address=f"Fixture {i}"),
            )
            return {"Authorization": "Bearer " + user["token"]}

        async def many(fn):
            result = await asyncio.gather(
                *(fn(i) for i in range(n)), return_exceptions=True
            )
            for item in result:
                if isinstance(item, Exception):
                    raise item
            return result

        users = await many(join)

        async def search(i):
            return await send("/api/chat", {"text": "Show me dinner"}, users[i])

        if pressure:
            slow = asyncio.create_task(
                send("/api/chat", {"text": "Show me lunch"}, users[0])
            )
            await asyncio.sleep(0.12)
            assert await search(1) == "gemini"
            await asyncio.gather(*(search(i) for i in range(2, n)))
            assert not slow.done()
            measures["unblocked_peers"] = n - 1
            assert await slow == "groq"
            await asyncio.sleep(1)
            assert await search(1) == "groq"
            measures["recovered"] = 1
            await send("/api/chat", {"text": "Show me dinner"}, users[1], expected=429)
        else:
            await many(search)

            async def add(i):
                result = await send(
                    "/api/add_to_cart",
                    dict(dish_id="D0001", expected_revision=0, quantity=i % 4 + 1),
                    users[i],
                )
                assert result["revision"] == 1

            await many(add)

            async def group(i):
                invite = await send("/api/invite", {}, users[i])
                await send(
                    "/api/group",
                    dict(code=invite["code"], dish_id="D0001"),
                    users[(i + 1) % n],
                )

            await many(group)

            async def preview(i):
                v = await send(
                    "/api/preview_order", dict(expected_revision=2), users[i]
                )
                if v["items"][0]["quantity"] != i % 4 + 2 or not v[
                    "address"
                ].startswith(f"Fixture {i},"):
                    measures["wrong_cart"] += 1
                return v["confirmation_id"]

            approvals = await many(preview)

            async def place(i):
                receipt = await send(
                    "/api/place_order", dict(confirmation_id=approvals[i]), users[i]
                )
                return receipt["order"]["order_id"]

            ids = await many(place)
            measures["duplicate_orders"] += n - len(set(ids))

            async def track(i):
                await send("/api/events/" + ids[i], auth=users[i], sse=True)

            await asyncio.gather(many(track), many(search))

            async def check(i):
                history = await send("/api/orders", auth=users[i])
                if len(history) != 1:
                    measures["duplicate_orders"] += 1
                if [o["order_id"] for o in history] != [ids[i]]:
                    measures["cross_user"] += 1
                bag = await send("/api/view_cart", {}, users[i])
                assert bag["revision"] == 3 and not bag["items"]

            await many(check)
    seconds = time.perf_counter() - start
    assert not any(
        measures[k]
        for k in ("cross_user", "duplicate_orders", "wrong_cart", "unexpected_http")
    )
    assert not errors
    if pressure:
        assert measures["open_skips"] >= n - 2 and measures["expected_throttles"] == 1
    return dict(
        users=n,
        completed=len(latency),
        failed=sum(errors.values()),
        exceptions=dict(errors),
        http_status=dict(status),
        wrong_cart=measures["wrong_cart"],
        cross_user=measures["cross_user"],
        duplicate_orders=measures["duplicate_orders"],
        metrics=dict(measures),
        requests_per_second=round(len(latency) / seconds, 2),
        latency_ms={
            k: round(v, 2)
            for k, v in dict(
                mean=statistics.mean(latency),
                median=statistics.median(latency),
                p95=sorted(latency)[math.ceil(0.95 * len(latency)) - 1],
                maximum=max(latency),
            ).items()
        },
    )


def collect(s, n, mocked=False):
    result = asyncio.run(wave(s.url, n, mocked))
    s.stop()
    stats = Counter(json.loads(Path(s.path).with_suffix(".counts").read_bytes()))
    assert stats["model_calls"] == result["metrics"]["attempts"]
    result.update(observed_db_lock_failures=stats["lock_failures"], server_stats=stats)
    assert not stats["lock_failures"] and not stats["database_errors"]
    return result


def run():
    results = []
    for n in (5, 10, 20):
        with LocalServer(factory="reliability:measured_app") as s:
            results.append(collect(s, n))
    with (
        patch.dict(os.environ, GENIE_CHAT_RPM="2"),
        LocalServer(factory="reliability:mock_app") as s,
    ):
        pressure = collect(s, 5, True)
    return dict(
        live=False,
        ordinary=results,
        mocked_pressure=pressure,
        scope="Local single worker. HTTP latency to first event for SSE. Status and persisted outcomes checked.",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    out = parser.parse_args().output
    report = run()
    with out.open("x") as f:
        json.dump(report, f, indent=2)
    print(json.dumps(report))
