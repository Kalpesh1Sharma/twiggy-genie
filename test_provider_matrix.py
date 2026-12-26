"""Cloud transports are scripted. Commerce calls use a disposable HTTP MCP server."""

import asyncio
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import test_dialogue
from genie.operations import Buckets, Budget
from genie.server import LocalServer
from test_planning import gemini, groq, service
from test_remediation import reject

with patch.dict(os.environ, DB=":memory:", GENIE_PROVIDER="deterministic"):
    import agent
    import commerce as co
    import planner
    from genie.memory import Memory


def reply(step, req):
    if step == "slow":
        raise httpx.ReadTimeout("private")
    if step == "connect":
        raise httpx.ConnectTimeout("private")
    if step == "network":
        raise httpx.ConnectError("private")
    if step == "schema":
        return reject()
    if step == "bad":
        return httpx.Response(200, text="private")
    if step == "quota":
        return httpx.Response(429, json={"error": {"code": "insufficient_quota"}})
    if isinstance(step, int):
        return httpx.Response(step, text="private")
    return (groq if "groq" in req.url.host else gemini)(
        **(dict(intent="search") if step == "ok" else step)
    )


cases = {
    "primary": (["ok"], "groq"),
    "rate_limit": ([429, "ok"], "gemini"),
    "unavailable": ([503, "ok"], "gemini"),
    "internal": ([500, "ok"], "gemini"),
    "bad_gateway": ([502, "ok"], "gemini"),
    "gateway_timeout": ([504, "ok"], "gemini"),
    "read_timeout": (["slow", "ok"], "gemini"),
    "connect_timeout": (["connect", "ok"], "gemini"),
    "connection_failure": (["network", "ok"], "gemini"),
    "malformed": (["bad", "ok"], "gemini"),
    "recover": (["schema", "ok"], "groq"),
    "recover_failed": (["schema", "bad", "ok"], "gemini"),
    "credentials": ([401, "ok"], "gemini"),
    "secondary_credentials": ([503, 401], "deterministic"),
    "permission": ([403, "ok"], "gemini"),
    "quota": (["quota", "ok"], "gemini"),
    "parameters": ([400, "ok"], "gemini"),
    "invalid_model": ([404, "ok"], "gemini"),
    "open_groq": (["ok"], "gemini"),
    "open_gemini": ([503], "deterministic"),
    "open_both": ([], "deterministic"),
    "both_timeout": (["slow", "slow"], "deterministic"),
    "both_unavailable": ([503, 503], "deterministic"),
    "missing": ([], "deterministic"),
    "disabled": ([], "deterministic"),
    "allowance": ([], "deterministic"),
    "clarify": ([503, 503], "deterministic"),
    "isolated_groq": ([429], "unavailable"),
    "isolated_gemini": ([503], "unavailable"),
    "no_eval_retries": ([429, 429], "deterministic"),
    "fabricated_consent": ([dict(intent="place_order"), "ok"], "gemini"),
    "diet": ([dict(intent="add_item", dish_name="chicken")], "groq"),
    "allergy": ([dict(intent="add_item", dish_name="paneer")], "groq"),
    "single_mutation": (
        ["slow", dict(intent="add_item", dish_name="paneer")],
        "gemini",
    ),
    "approval": ([], "policy"),
}
evidence = {}


class CommerceMatrix(unittest.TestCase):
    client = test_dialogue.Chat.client
    call = test_dialogue.Chat.call
    sql = test_dialogue.Chat.sql

    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer().start()
        cls.addClassCleanup(cls.server.__exit__)

    def scenario(self, name):
        steps, provider = cases[name]
        self.c = self.client(allergens=["dairy"] if name == "allergy" else [])
        seen = []

        def handle(req):
            seen.append("groq" if "groq" in req.url.host else "gemini")
            return reply(steps[len(seen) - 1], req)

        options = dict(provider="auto", max_model_calls=3)
        if name == "missing":
            options.update(GROQ_API_KEY="", GEMINI_API_KEY="")
        if name == "disabled":
            options.update(cloud_enabled=False)
        if name.startswith("isolated"):
            options.update(
                provider=name.split("_")[1],
                enable_provider_fallback=False,
                enable_deterministic_fallback=False,
            )
        router = service(handle, **options)
        for n, h in router.health.items():
            if name in ("open_both", "approval", "open_" + n):
                h.until = router.clock() + 60
                h.failures = 1
        if name == "allowance":
            router.cfg.global_daily = 0
            router.budget = Budget(router.cfg, co, Buckets(router.cfg))
        token = self.c.headers["Authorization"].split()[1]
        profile = co.Profile(**self.c.get("/api/profile").json())

        async def submit(text):
            events = [
                json.loads(line) async for line in agent.chat(text, token, profile)
            ]
            self.assertFalse(any("error" in e for e in events))
            self.assertTrue("".join(e.get("delta", "") for e in events).strip())
            self.assertNotIn("private", str(events))
            return events[-1]["metrics"], [e["tool"] for e in events if "tool" in e]

        async def run():
            marker = co.uid.set(self.sql("SELECT MAX(id) FROM users")[0][0])
            try:
                with (
                    patch.object(co, "dbfile", self.server.path),
                    patch.dict(os.environ, PORT=self.server.port),
                    patch.object(planner, "router", router),
                ):
                    if name == "approval":
                        _, before = await submit("order paneer")
                        self.assertEqual(before.count("preview_order"), 1)
                    return await submit(
                        {
                            "approval": "yes",
                            "diet": "Order chicken",
                            "allergy": "Order paneer",
                            "single_mutation": "Order paneer",
                            "clarify": "Something nice",
                        }.get(name, "Show me dinner")
                    )
            finally:
                co.uid.reset(marker)

        m, tools = asyncio.run(run())
        self.assertEqual([a["provider"] for a in m["models"]], seen)
        self.assertEqual(len(seen), len(steps))
        self.assertEqual(m["provider"], provider)
        if name.startswith("isolated"):
            self.assertEqual(seen, [options["provider"]])
        if name in ("clarify", "isolated_groq", "isolated_gemini"):
            self.assertEqual(m["final_intent"], "clarify")
        if name in ("missing", "disabled", "both_timeout", "allowance"):
            self.assertIn("search_restaurants", tools)
        if name == "allowance":
            self.assertTrue(all(a["reason"] == "daily_limit" for a in m["skipped"]))
        if name in ("recover", "recover_failed"):
            self.assertEqual(m["models"][1]["mode"], "json_object")
        if name in (
            "quota",
            "parameters",
            "invalid_model",
            "permission",
            "credentials",
            "internal",
            "bad_gateway",
            "unavailable",
            "gateway_timeout",
            "read_timeout",
            "connect_timeout",
            "connection_failure",
            "malformed",
            "rate_limit",
        ):
            self.assertEqual(m["models"][0]["category"], name)
        items = self.call("view_cart")["items"]
        orders = self.c.get("/api/orders").raise_for_status().json()
        self.assertEqual(len(orders), int(name == "approval"))
        self.assertEqual(tools.count("place_order"), len(orders))
        self.assertNotIn("cancel_order", tools)
        self.assertEqual(len(items), int(name == "single_mutation"))
        self.assertEqual(tools.count("add_to_cart"), len(items))
        if items:
            self.assertEqual(items[0]["quantity"], 1)
        evidence[name] = dict(
            attempts=seen,
            route=m["route"],
            tools=tools,
            outcome=m["outcome"],
            cart_lines=len(items),
            orders=len(orders),
            errors=[a.get("category") for a in m["models"]],
        )


def scenario(name):
    def test(self):
        self.scenario(name)

    return test


for case in cases:
    setattr(CommerceMatrix, "test_" + case, scenario(case))


class Admission(unittest.IsolatedAsyncioTestCase):
    async def ask(self, r):
        metrics = {}
        await planner.interpret("Show me dinner", Memory(), metrics, r)
        return metrics

    async def test_one_probe(self):
        started, release = asyncio.Event(), asyncio.Event()
        now = [0]

        async def handle(req):
            started.set()
            await release.wait()
            return groq(intent="search")

        r = service(handle, enable_provider_fallback=False)
        r.clock = lambda: now[0]
        h = r.health["groq"]
        h.failures, h.until = 1, 10
        now[0] = 11
        probe = asyncio.create_task(self.ask(r))
        await asyncio.wait_for(started.wait(), 3)
        others = await asyncio.gather(*(self.ask(r) for _ in range(10)))
        self.assertTrue(
            all(
                not m["models"] and m["skipped"][0]["reason"] == "circuit_open"
                for m in others
            )
        )
        self.assertEqual(h.active, 1)
        release.set()
        self.assertEqual((await probe)["provider"], "groq")
        self.assertEqual(h.circuit(now[0]), "closed")

    async def test_late_success(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def handle(req):
            if started.is_set():
                return httpx.Response(503)
            started.set()
            await release.wait()
            return groq(intent="search")

        r = service(handle, enable_provider_fallback=False)
        late = asyncio.create_task(self.ask(r))
        await asyncio.wait_for(started.wait(), 3)
        await self.ask(r)
        release.set()
        await late
        self.assertEqual(r.health["groq"].circuit(r.clock()), "open")

    async def test_disconnect(self):
        started = asyncio.Event()

        async def handle(req):
            started.set()
            await asyncio.Event().wait()

        r = service(
            handle, groq_concurrency=1, queue_size=0, enable_provider_fallback=False
        )
        pending = asyncio.create_task(self.ask(r))
        await asyncio.wait_for(started.wait(), 3)
        self.assertEqual((await self.ask(r))["skipped"][0]["reason"], "queue_full")
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertEqual((r.health["groq"].active, r.waiting), (0, 0))

    async def test_late_plan_discarded(self):
        clock = [0]

        def handle(req):
            clock[0] += 20
            return groq(intent="add_item", dish_name="paneer")

        r = service(handle)
        r.clock = lambda: clock[0]
        m = await self.ask(r)
        self.assertEqual(m["models"][0]["category"], "late_response")
        self.assertEqual(m["skipped"][0]["reason"], "deadline")
        self.assertEqual(m["final_intent"], "search")
        self.assertEqual(m["provider"], "deterministic")

    async def test_deadline(self):
        async def hang(req):
            await asyncio.Event().wait()

        r = service(hang, deadline_seconds=0.15)
        m = await asyncio.wait_for(self.ask(r), 2)
        self.assertEqual([a["error"] for a in m["models"]], ["timeout", "timeout"])
        self.assertEqual(m["provider"], "deterministic")
        self.assertFalse(any(h.active for h in r.health.values()))

    async def test_malformed_does_not_disable(self):
        replies = [groq(intent="place_order"), groq(intent="search")]
        r = service(lambda req: replies.pop(0), enable_provider_fallback=False)
        self.assertEqual(
            (await self.ask(r))["models"][0]["category"], "response_validation"
        )
        self.assertEqual((await self.ask(r))["provider"], "groq")


if __name__ == "__main__":
    import sys

    out = Path(sys.argv.pop())
    result = unittest.main(exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
    with out.open("x") as f:
        json.dump(
            dict(
                live=False,
                transport="MockTransport",
                passed=result.testsRun,
                cases=evidence,
                admission=unittest.defaultTestLoader.getTestCaseNames(Admission),
            ),
            f,
            indent=2,
        )
