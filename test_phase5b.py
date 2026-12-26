"""Operational lifecycle tests on temporary SQLite files and loopback servers."""

import asyncio
import json
import os
import secrets
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack
from pathlib import Path
from unittest.mock import patch

import httpx
from pydantic import ValidationError

import test_dialogue
from genie.server import LocalServer
from mcp_challenge import connect, profile

with patch.dict(os.environ, DB=":memory:", GENIE_PROVIDER="deterministic"):
    import commerce as co
    from genie import maintenance
    from genie.config import Settings
    from genie.operations import Buckets, Budget


class Limits(unittest.TestCase):
    def test_critical_configuration(self):
        for args in [
            dict(PORT=0),
            dict(PUBLIC_HOST="*"),
            dict(TRUSTED_PROXIES="0.0.0.0/0"),
            dict(production=True, DB=":memory:"),
            dict(production=True, debug=True, DB=str(Path.cwd() / "example.db")),
            dict(max_model_calls=4),
        ]:
            with self.assertRaises(ValidationError):
                Settings(_env_file=None, **args)

    def test_bucket_bound_and_expiration(self):
        now = [0]
        limiter = Buckets(
            Settings(_env_file=None, login_rpm=2), capacity=1, clock=lambda: now[0]
        )
        self.assertEqual([limiter.take("login", 0) for _ in range(3)], [0, 0, 30])
        self.assertEqual(limiter.take("login", 1), 60)
        now[0] = 30
        self.assertEqual(limiter.take("login", 0), 0)
        now[0] = 91
        self.assertEqual(limiter.take("login", 1), 0)
        self.assertEqual(len(limiter.entries), 1)

    def test_shared_ip_headers_and_mcp_checkout(self):
        with (
            patch.dict(
                os.environ,
                GENIE_TOKEN_RPM="2",
                GENIE_CHECKOUT_RPM="1",
                GENIE_CHAT_RPM="1",
                GENIE_MAX_INPUT_CHARS="32",
                GENIE_MAX_BODY_BYTES="2048",
            ),
            LocalServer() as srv,
            httpx.Client(base_url=srv.url, trust_env=False, timeout=10) as c,
        ):
            tokens = [
                c.post("/api/eval/token", json=profile()).json()["token"]
                for _ in range(2)
            ]
            self.assertNotEqual(*tokens)
            res = c.post(
                "/api/eval/token",
                headers={"X-Forwarded-For": "192.0.2.1"},
                json=profile(),
            )
            self.assertEqual(res.status_code, 429)
            self.assertGreater(int(res.headers["Retry-After"]), 0)
            self.assertEqual(res.headers["cache-control"], "no-store")
            c.headers["authorization"] = "Bearer " + tokens[0]
            self.assertEqual(
                c.post("/api/chat", json=dict(text="a" * 33)).status_code, 422
            )
            self.assertEqual(
                c.post("/api/chat", json=dict(text="hello")).status_code, 429
            )
            self.assertEqual(c.post("/api/chat", content=b"x" * 2049).status_code, 413)
            self.assertEqual(c.post("/api/view_cart", json={}).status_code, 200)
            self.assertEqual(
                c.post(
                    "/api/place_order", json=dict(confirmation_id="missing")
                ).status_code,
                400,
            )
            rpc = dict(
                jsonrpc="2.0",
                id=1,
                method="tools/call",
                params=dict(
                    name="place_order", arguments=dict(confirmation_id="missing")
                ),
            )
            self.assertEqual(c.post("/mcp", json=rpc).status_code, 429)
            self.assertEqual(c.get("/health/ready").json(), {"ready": True})


class Storage(unittest.TestCase):
    client = test_dialogue.Chat.client
    chat = test_dialogue.Chat.chat
    call = test_dialogue.Chat.call
    sql = test_dialogue.Chat.sql

    def setUp(self):
        self.server = LocalServer().start()
        self.addCleanup(self.server.__exit__)
        self.enterContext(patch.object(co, "dbfile", self.server.path))
        self.c = self.client(budget=5000)

    def test_budget_serialization_restart_and_reset(self):
        cfg = Settings(_env_file=None, global_daily=3)
        now = [0]

        def attempt(i):
            co.uid.set(i)
            return Budget(cfg, co, Buckets(cfg), lambda: now[0]).reserve(
                "groq" if i % 2 else "gemini"
            )

        with ThreadPoolExecutor(10) as pool:
            results = list(pool.map(attempt, range(20)))
        self.assertEqual(results.count(None), 3)
        self.assertEqual(results.count("daily_limit"), 17)
        self.server.stop()
        self.server.start()
        self.assertEqual(attempt(1), "daily_limit")
        now[0] += 86400
        self.assertIsNone(attempt(1))

    def test_user_provider_and_cost(self):
        cfg = Settings(_env_file=None, groq_daily=1, user_daily=1, daily_usd=0.05)
        budget = Budget(cfg, co, Buckets(cfg))
        token = co.uid.set(1)
        self.addCleanup(co.uid.reset, token)
        self.assertIsNone(budget.reserve("groq"))
        self.assertEqual(budget.reserve("gemini"), "daily_limit")
        co.uid.set(2)
        self.assertEqual(budget.reserve("groq"), "daily_limit")
        self.assertIsNone(budget.reserve("gemini"))
        co.uid.set(3)
        self.assertEqual(budget.reserve("gemini"), "spend_limit")

    def test_session_revalidated_on_write(self):
        self.call("add_to_cart", dish_id="D0001")
        nonce = self.call("preview_order")["confirmation_id"]
        proof = co.digest(self.c.headers["authorization"].split()[1])
        self.sql("UPDATE sessions SET expires=0")
        marker = co.uid.set(1)
        self.addCleanup(co.uid.reset, marker)
        token = co.session_digest.set(proof)
        self.addCleanup(co.session_digest.reset, token)
        with self.assertRaisesRegex(ValueError, "Session expired"):
            co.place_order(nonce)
        self.assertFalse(self.sql("SELECT id FROM orders"))

    def test_logout_ends_sse(self):
        self.call("add_to_cart", dish_id="D0001")
        oid = self.call(
            "place_order", confirmation_id=self.call("preview_order")["confirmation_id"]
        )["order"]["order_id"]
        with self.c.stream("GET", "/api/events/" + oid, timeout=5) as r:
            lines = r.iter_lines()
            self.assertIn("PLACED", next(lines))
            self.call("logout")
            self.assertFalse([line for line in lines if line])
        self.assertEqual(self.c.get("/api/orders").status_code, 401)

    def test_health(self):
        self.assertEqual(self.c.get("/health/live").json(), dict(live=True))
        r = self.c.get("/health/ready")
        self.assertEqual(r.json(), dict(ready=True))
        self.assertIn("x-request-id", r.headers)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(
            self.c.get("/health/ready", headers={"host": "other.invalid"}).status_code,
            400,
        )
        self.sql("ALTER TABLE allowances RENAME TO unavailable")
        self.assertEqual(self.c.get("/health/ready").status_code, 503)
        self.assertEqual(self.c.get("/health/live").status_code, 200)

    def test_backup_restore_registered_history(self):
        login = dict(
            email="storage@example.invalid", password=secrets.token_urlsafe(18)
        )
        self.c.headers["authorization"] = (
            "Bearer "
            + self.c.post("/api/signup", json=dict(**login, profile=profile())).json()[
                "token"
            ]
        )
        self.chat("Remember I prefer mild food")
        self.call("add_to_cart", dish_id="D0001")
        self.call(
            "place_order", confirmation_id=self.call("preview_order")["confirmation_id"]
        )
        self.sql("UPDATE orders SET created=created-65")
        restored = Path(self.server.tmp.name) / "restored.db"
        with co.db() as c:
            self.assertEqual(c.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            maintenance.backup(c, restored)
        self.server.stop()
        self.server.path = str(restored)
        self.server.start()
        self.c.headers["authorization"] = (
            "Bearer " + self.c.post("/api/login", json=login).json()["token"]
        )
        self.assertEqual(self.c.get("/api/profile").json()["budget"], 5000)
        self.assertEqual(self.c.get("/api/orders").json()[0]["status"], "DELIVERED")
        self.assertIn("mild", self.chat("Show my preferences")["answer"])

    def test_retention(self):
        now = time.time()
        with co.db(True) as c:
            for i in range(2, 10):
                c.execute(
                    "INSERT INTO users(id,profile) VALUES(?,?)",
                    (i, json.dumps(profile())),
                )
                c.execute("INSERT INTO activity VALUES(?,0)", (i,))
            c.execute("UPDATE activity SET seen=0")
            c.execute("UPDATE users SET email='saved@example.invalid' WHERE id=2")
            c.execute("UPDATE users SET cart=? WHERE id=3", ('{"D0001":1}',))
            c.execute("INSERT INTO invites VALUES(4,'fixture','R001',?)", (now + 5,))
            c.execute(
                "INSERT INTO conversations VALUES(5,'scope',0,?,'{}')", (now + 5,)
            )
            c.execute("INSERT INTO orders VALUES('inflight',6,?,'{}',0)", (now,))
            c.execute("INSERT INTO approvals VALUES(7,'digest',0,?,1,'{}')", (now + 5,))
            c.execute("INSERT INTO orders VALUES('done',8,?,'{}',0)", (now - 80,))
            c.execute("INSERT INTO sessions VALUES('expired',9,0)")
            c.execute("INSERT INTO allowances VALUES(1,'all',9)")
            dry = maintenance.clean(c, now=now)
            self.assertEqual(dry["sessions"], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM users").fetchone()[0], 9)
            result = maintenance.clean(c, now=now, apply=True)
            self.assertEqual(result, dry)
            self.assertEqual(result["guests"], 1)
            # Expired dependencies get their own sweep before the guest is eligible.
            self.assertEqual(
                maintenance.clean(c, now=now + 8 * 86400, apply=False)["guests"], 2
            )
            self.assertEqual(result["allowances"], 1)
            self.assertFalse(c.execute("PRAGMA foreign_key_check").fetchall())
        self.assertEqual(
            self.sql("SELECT id FROM users ORDER BY id"),
            [(i,) for i in (1, 2, 3, 4, 5, 6, 7, 9)],
        )

    def test_sdk_lost_receipt_and_duplicate(self):
        async def test():
            async with AsyncExitStack() as stack:
                a = await connect(stack, self.server.url, profile(), [])
                b = await connect(stack, self.server.url, profile(), [], existing=a)
                await a.call("add_to_cart", dish_id="D0001", expected_revision=0)
                v = await a.preview()

                async def click(peer):
                    return (
                        await peer.session.call_tool(
                            "place_order", {"confirmation_id": v["confirmation_id"]}
                        )
                    ).isError

                self.assertEqual(
                    sorted(await asyncio.gather(click(a), click(b))), [False, True]
                )
                # Neither tab uses a lost receipt to decide whether to place again.
                last = await b.call("track_order")
                history = (await a.c.get("/api/orders")).json()
                self.assertEqual([o["order_id"] for o in history], [last["order_id"]])
                self.assertFalse((await b.cart())["items"])

        asyncio.run(test())
