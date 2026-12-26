"""Single-worker admission controls and aggregate diagnostics."""

import json
import logging
import math
import secrets
import sqlite3
import time
from collections import Counter, OrderedDict
from threading import Lock

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

stats = Counter()


class Buckets:
    """Full burst per minute, continuously refilled. Never evict live debt."""

    def __init__(self, cfg, capacity=20000, clock=time.monotonic):
        self.cfg, self.capacity, self.clock = cfg, capacity, clock
        self.entries = OrderedDict()
        self.lock = Lock()

    def take(self, work, key):
        rate = getattr(self.cfg, work + "_rpm")
        with self.lock:
            now = self.clock()
            while self.entries and next(iter(self.entries.values()))[0] <= now - 60:
                self.entries.popitem(last=False)
            prev, tokens = self.entries.pop((work, key), (now, rate))
            if len(self.entries) >= self.capacity:
                return 60
            tokens = min(rate, tokens + (now - prev) * rate / 60)
            delay = 0 if tokens >= 1 else math.ceil((1 - tokens) * 60 / rate)
            self.entries[work, key] = (now, tokens if delay else tokens - 1)
            return delay


class Budget:
    """Charge a conservative reservation per attempt, even on cancellation or unknown usage."""

    def __init__(self, cfg, commerce, buckets, clock=time.time):
        self.cfg, self.co, self.buckets, self.clock = cfg, commerce, buckets, clock

    def reserve(self, provider):
        cfg = self.cfg
        u = self.co.uid.get()
        if self.buckets.take("planning", u) or self.buckets.take("global", 0):
            return "planning_rate"
        day = int(self.clock() // 86400)
        ceilings = {
            "all": cfg.global_daily,
            provider: getattr(cfg, provider + "_daily"),
            f"user:{u}": cfg.user_daily,
        }
        try:
            with self.co.db(True) as c:
                rows = dict(
                    c.execute(
                        "SELECT bucket,n FROM allowances WHERE day=? AND bucket IN (?,?,?,?)",
                        (day, *ceilings, "micro_usd"),
                    )
                )
                if any(rows.get(k, 0) >= limit for k, limit in ceilings.items()):
                    return "daily_limit"
                amount = math.ceil(cfg.reserve_usd * 1e6)
                if cfg.daily_usd is not None and rows.get(
                    "micro_usd", 0
                ) + amount > int(cfg.daily_usd * 1e6):
                    return "spend_limit"
                c.executemany(
                    "INSERT INTO allowances VALUES(?,?,?) ON CONFLICT(day,bucket) DO UPDATE SET n=n+excluded.n",
                    [(day, k, 1) for k in ceilings] + [(day, "micro_usd", amount)],
                )
        except sqlite3.Error:
            stats["database_errors"] += 1
            return "accounting_unavailable"


def record_turn(m):
    stats["turns"] += 1
    stats["model_calls"] += len(m["models"])
    stats["tool_calls"] += m["tool_calls"]
    stats["fallbacks"] += int(m["fallback"])
    stats["outcome_" + m["outcome"]] += 1
    stats["authorization_" + m["authorization_decision"]] += 1
    for a in m["models"]:
        stats[
            "model_"
            + a["provider"]
            + "_"
            + a.get("category", "ok" if not a.get("error") else a["error"])
        ] += 1
        stats["validation_failures"] += int(a.get("error") == "invalid_output")
    for a in m["skipped"]:
        stats["skip_" + a.get("reason", "other")] += 1


class Boundary:
    """Bound the body before parsing. Keep ASGI disconnects and streaming responses intact."""

    def __init__(self, app, cfg):
        self.app, self.cfg = app, cfg

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        begun = time.monotonic()
        first = True
        started = False
        rid = secrets.token_hex(10)
        status = 500
        path = scope["path"]

        async def output(message):
            nonlocal first, started, status
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = rid
                headers.setdefault("Cache-Control", "no-store")
                headers["Referrer-Policy"] = "no-referrer"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Permissions-Policy"] = (
                    "camera=(), geolocation=(), microphone=(self)"
                )
            elif (
                message.get("body") and first and path == "/api/chat" and status == 200
            ):
                first = False
                stats["first_events"] += 1
                stats["first_event_ms_sum"] += round((time.monotonic() - begun) * 1000)
            await send(message)

        try:
            incoming = receive
            if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
                body = bytearray()
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    if len(body) + len(message["body"]) > self.cfg.max_body_bytes:
                        return await JSONResponse(
                            {"detail": "Request too large."}, 413
                        )(scope, receive, output)
                    body.extend(message["body"])
                    if not message.get("more_body"):
                        break
                if path.startswith("/mcp"):
                    try:
                        data = json.loads(body)
                        if data.get("method") == "tools/call":
                            scope["twiggy.tool"] = data["params"]["name"]
                            stats["mcp_calls"] += 1
                    except (
                        ValueError,
                        TypeError,
                        KeyError,
                        AttributeError,
                        RecursionError,
                    ):
                        pass

                async def replay():
                    nonlocal body
                    if body is None:
                        return await receive()
                    payload, body = bytes(body), None
                    return {"type": "http.request", "body": payload, "more_body": False}

                incoming = replay
            await self.app(scope, incoming, output)
        except Exception as exc:
            if isinstance(exc, sqlite3.Error):
                stats["database_errors"] += 1
            stats["errors"] += 1
            if not started:
                await JSONResponse(
                    {"detail": "Service interrupted. Check your bag and orders."}, 503
                )(scope, receive, output)
            else:
                stats["stream_errors"] += 1
                await output({"type": "http.response.body", "body": b""})
        finally:
            stats["requests"] += 1
            stats[f"http_{status}"] += 1
            stats["request_ms_sum"] += round((time.monotonic() - begun) * 1000)
            if self.cfg.diagnostics and status >= 400:
                logging.getLogger("uvicorn.error").info(
                    json.dumps(dict(request_id=rid, status=status))
                )
