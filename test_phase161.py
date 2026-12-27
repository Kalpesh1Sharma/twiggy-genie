"""Offline Phase 1.6.1 checks with mock planning responses and real MCP operations."""

import asyncio
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

with patch.dict(os.environ, DB=":memory:", GENIE_PROVIDER="deterministic"):
    import agent
    import commerce
    import evaluate
    import planner
    import test_remediation as support
    from genie import eval_router, providers
    from genie.memory import Memory
    from genie.server import LocalServer
    from test_planning import groq, service


def limited(seconds=10):
    return httpx.Response(429, headers={"Retry-After": str(seconds)})


def isolated(replies, retries=1, max_wait=30):
    hosts = []

    def respond(req):
        hosts.append(req.url.host)
        if req.url.host != "api.groq.com":
            raise AssertionError("Provider isolation failed")
        return replies.pop(0)

    base = service(
        respond, enable_provider_fallback=False, enable_deterministic_fallback=False
    )
    return eval_router.EvaluationRouter(
        base.cfg, retries, max_wait, base.transport
    ), hosts


class CurrencyLimits(unittest.TestCase):
    def test_units_before_per_item_qualifier(self):
        from genie.language import explicit

        for suffix in ("rupees each", "rs per dish", "each"):
            limits = explicit("under 230 " + suffix)
            self.assertEqual(limits["maximum_price_per_item"], 230)
            self.assertNotIn("maximum_total_budget", limits)
        total = explicit("under 230 rupees")
        self.assertEqual(total["maximum_total_budget"], 230)
        self.assertNotIn("maximum_price_per_item", total)


class QuantityReferences(unittest.TestCase):
    client = support.base.Chat.client
    chat = support.base.Chat.chat
    call = support.base.Chat.call
    sql = support.base.Chat.sql
    five = support.base.Chat.five
    assert_read = support.base.Chat.assert_read
    state = support.CommerceRegression.state
    unchanged = support.CommerceRegression.unchanged
    cloud = support.CommerceRegression.cloud

    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer().start()
        cls.addClassCleanup(cls.server.__exit__)

    def paths(self, budget=1500):
        for cloud in (False, True):
            self.c = self.client(budget=budget)
            yield self.cloud if cloud else lambda text, **kw: self.chat(text)

    def check_edit(self, text, amount, start=1, expected=None):
        for talk in self.paths():
            self.call("add_to_cart", dish_id="D1511", quantity=start)
            r = talk(
                text, intent="update_quantity", quantity=amount, selected_option_index=2
            )
            self.assertEqual(r["calls"], ["view_cart", "add_to_cart", "preview_order"])
            line = self.call("view_cart")["items"][0]
            self.assertEqual(
                (line["id"], line["quantity"]), ("D1511", expected or amount)
            )
            self.assertEqual(r["preview"]["items"], [line])
            self.assertEqual(self.state()[1:], (2, 1, 0))

    def test_cardinal(self):
        self.check_edit("Make it two.", 2)

    def test_numeric(self):
        self.check_edit("Make it 2.", 2)

    def test_quantity_phrase(self):
        self.check_edit("Change the quantity to three.", 3)

    def test_double_current_portions(self):
        self.check_edit("Double it.", 2, start=3, expected=6)

    def test_hinglish_quantity(self):
        self.check_edit("Do kar do.", 2)

    def test_word_option(self):
        for talk in self.paths():
            shown = self.five()
            r = talk("Add option two.", intent="add_item", selected_option_index=2)
            self.assertEqual(r["preview"]["items"][0]["id"], shown[1]["id"])
            self.assertEqual(self.call("view_cart")["items"][0]["quantity"], 1)

    def test_count_and_option(self):
        for talk in self.paths():
            shown = self.five()
            r = talk(
                "Add two of option three.",
                intent="add_item",
                quantity=2,
                selected_option_index=3,
            )
            line = r["preview"]["items"][0]
            self.assertEqual((line["id"], line["quantity"]), (shown[2]["id"], 2))
            self.assertEqual(self.state()[1:], (1, 1, 0))

    def test_wrong_explicit_option(self):
        self.c = self.client()
        self.five()
        b = self.state()
        r = self.cloud(
            "Add two of option three",
            intent="add_item",
            quantity=2,
            selected_option_index=2,
        )
        self.unchanged(b, r)
        self.assertEqual(r["metrics"]["policy_override_reason"], "option_mismatch")

    def test_unknown_option(self):
        for talk in self.paths():
            self.five()
            self.unchanged(
                self.state(),
                talk("Add option seven", intent="add_item", selected_option_index=7),
            )

    def test_compound_options_never_partially_added(self):
        for talk in self.paths():
            self.five()
            self.unchanged(
                self.state(),
                talk(
                    "Add option two and option three",
                    intent="add_item",
                    selected_option_index=2,
                ),
            )

    def test_conflicting_named_index(self):
        self.c = self.client()
        self.call("add_to_cart", dish_id="D1511")
        self.unchanged(
            self.state(),
            self.cloud(
                "Make it two pav bhajis",
                intent="update_quantity",
                quantity=2,
                selected_option_index=1,
            ),
        )

    def test_cart_constraints_survive_edit(self):
        for talk in self.paths():
            first = self.chat("Order paneer without peanuts under 450.")["preview"]
            r = talk(
                "Make it two",
                intent="update_quantity",
                quantity=2,
                selected_option_index=4,
            )
            self.assertEqual(first["limits"], r["preview"]["limits"])
            self.assertEqual(r["preview"]["budget"], 450)
            self.assertIn("peanut", r["preview"]["limits"]["exclude_allergens"])
            self.assertEqual(r["preview"]["restaurant"], first["restaurant"])
            self.assertEqual(r["preview"]["items"][0]["veg_type"], "veg")

    def test_wrong_model_quantity(self):
        self.c = self.client()
        self.call("add_to_cart", dish_id="D1511")
        self.unchanged(
            self.state(),
            self.cloud(
                "Make it two",
                intent="update_quantity",
                quantity=3,
                selected_option_index=2,
            ),
        )

    def test_empty_cart_and_stale_list(self):
        for talk in self.paths():
            self.five()
            b = self.state()
            r = talk(
                "Make it two",
                intent="update_quantity",
                quantity=2,
                selected_option_index=1,
            )
            self.unchanged(b, r)
            self.assertEqual(r["calls"], ["view_cart"])
            self.assertEqual(r["answer"].count("?"), 1)

    def test_multiple_lines_even_with_last_dish(self):
        for talk in self.paths():
            self.chat("Add two masala dosas and one idli.")
            self.assertEqual(len(self.call("view_cart")["items"]), 2)
            b = self.state()
            r = talk(
                "Make it two",
                intent="update_quantity",
                quantity=2,
                selected_option_index=2,
                dish_name="idli",
            )
            self.unchanged(b, r)
            self.assertEqual(r["answer"].count("?"), 1)
            self.assertEqual(r["calls"], ["view_cart"])

    def test_unique_named_edit_in_batch(self):
        for talk in self.paths():
            self.chat("Add two masala dosas and one idli.")
            before = self.call("view_cart")["items"]
            r = talk(
                "Set the quantity of idli to three",
                intent="update_quantity",
                quantity=3,
                dish_name="idli",
            )
            after = r["preview"]["items"]
            self.assertEqual([x["id"] for x in before], [x["id"] for x in after])
            self.assertEqual([x["quantity"] for x in after], [2, 3])

    def test_conflicting_explicit_name(self):
        for talk in self.paths():
            self.call("add_to_cart", dish_id="D1511")
            self.unchanged(
                self.state(),
                talk(
                    "Make it two dosas",
                    intent="update_quantity",
                    quantity=2,
                    dish_name="pav bhaji",
                ),
            )

    def test_model_cannot_supply_a_different_dish(self):
        self.c = self.client()
        self.call("add_to_cart", dish_id="D1511")
        self.unchanged(
            self.state(),
            self.cloud(
                "Make it two",
                intent="update_quantity",
                quantity=2,
                dish_name="dosa",
                selected_option_index=2,
            ),
        )

    def test_unrecognized_item_edit(self):
        for talk in self.paths():
            self.call("add_to_cart", dish_id="D1511")
            self.unchanged(
                self.state(),
                talk("Make it two mango lassis", intent="update_quantity", quantity=2),
            )

    def test_explicit_quantity_and_option_not_cart_position(self):
        for talk in self.paths():
            self.five()
            self.call("add_to_cart", dish_id="D1511")
            self.unchanged(
                self.state(),
                talk(
                    "Make it two of option three",
                    intent="update_quantity",
                    quantity=2,
                    selected_option_index=3,
                ),
            )

    def test_over_budget(self):
        for talk in self.paths(150):
            self.call("add_to_cart", dish_id="D1511")
            before = self.state()
            r = talk(
                "Make it two",
                intent="update_quantity",
                quantity=2,
                selected_option_index=3,
            )
            self.assertEqual(r["metrics"]["outcome"], "rejected")
            self.assertNotIn("preview", r)
            self.assertEqual(self.state(), before)

    def test_stale_confirmation(self):
        for talk in self.paths():
            self.call("add_to_cart", dish_id="D1511")
            approval = self.call("preview_order")
            edited = talk(
                "Make it two",
                intent="update_quantity",
                quantity=2,
                selected_option_index=2,
            )
            self.assertNotEqual(approval["revision"], edited["preview"]["revision"])
            old = self.c.post(
                "/api/place_order",
                json={"confirmation_id": approval["confirmation_id"]},
            )
            self.assertEqual(old.status_code, 400)
            self.assertEqual(self.state()[1:], (2, 1, 0))

    def test_fastest_selection(self):
        for talk in self.paths():
            shown = self.five()
            first = self.chat("Add the fastest one.")["preview"]["items"][0]
            self.assertEqual(first["eta_minutes"], min(x["eta_minutes"] for x in shown))
            r = talk(
                "Make it two",
                intent="update_quantity",
                quantity=2,
                selected_option_index=5,
            )
            line = r["preview"]["items"][0]
            self.assertEqual((line["id"], line["quantity"]), (first["id"], 2))

    def test_cheapest_after_two_comparisons_and_confirmation(self):
        self.replay(False)

    def test_rate_limit_recovery_never_replays_mcp(self):
        self.replay(True)

    def replay(self, retry):
        self.c = self.client()
        replies = [
            groq(
                intent="search",
                result_count=5,
                minimum_spice_level=4,
                dietary_preference="veg",
            )
        ]
        if retry:
            replies.append(limited(1))
        replies.append(
            groq(intent="update_quantity", quantity=2, selected_option_index=2)
        )
        router, hosts = isolated(replies)
        token = self.c.headers["Authorization"].split()[1]
        profile = commerce.Profile(**self.c.get("/api/profile").json())
        marker = commerce.uid.set(self.sql("select max(id) from users")[0][0])

        async def play():
            shown = []
            for i, turn in enumerate(evaluate.read("adversarial.json")[1]["turns"]):
                events = [
                    json.loads(line)
                    async for line in agent.chat(turn["text"], token, profile)
                ]
                self.assertEqual(
                    [e["tool"] for e in events if "tool" in e], turn["tools"]
                )
                data = {k: v for e in events for k, v in e.items()}
                m = data["metrics"]
                self.assertEqual(m["final_intent"], turn["intent"])
                if i == 0:
                    shown = data["recommendations"]
                elif i == 3:
                    first = data["preview"]["items"][0]
                    self.assertEqual(first["price"], min(d["price"] for d in shown))
                    original_step = data["consent"]["step"]
                    self.assertEqual(self.state()[1:], (1, 1, 0))
                elif i == 4:
                    line = data["preview"]["items"][0]
                    self.assertEqual((line["id"], line["quantity"]), (first["id"], 2))
                    self.assertEqual(
                        m["policy_override_reason"], "quantity_uses_single_cart_line"
                    )
                    self.assertEqual(m["rate_limit_retries"], int(retry))
                    self.assertEqual(len(m["models"]), 1 + int(retry))
                    self.assertNotEqual(data["consent"]["step"], original_step)
                    self.assertEqual(self.state()[1:], (2, 1, 0))
                elif i == 5:
                    self.assertEqual(data["order"]["cart"]["items"], [line])
                    self.assertEqual(self.state()[1:], (3, 0, 1))

        try:
            with (
                patch.object(commerce, "dbfile", self.server.path),
                patch.dict(os.environ, PORT=self.server.port),
                patch.object(planner, "router", router),
            ):
                asyncio.run(play())
        finally:
            commerce.uid.reset(marker)
        self.assertEqual(len(hosts), 2 + int(retry))
        self.assertFalse(replies)


class RateLimits(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 100.0
        self.sleeps = []

        async def sleep(seconds):
            self.sleeps.append(seconds)
            self.now += seconds

        clock = SimpleNamespace(monotonic=lambda: self.now, time=lambda: 0)
        self.enterContext(patch.object(providers, "time", clock))
        self.enterContext(patch.object(eval_router, "time", clock))
        self.enterContext(
            patch.object(eval_router, "asyncio", SimpleNamespace(sleep=sleep))
        )

    async def ask(self, router):
        m = {}
        await planner.interpret("Show me lunch", Memory(), m, router)
        return m

    async def test_retry_after_and_attempt_accounting(self):
        router, hosts = isolated([limited(), groq(intent="search")])
        m = await self.ask(router)
        self.assertEqual(self.sleeps, [10])
        self.assertEqual(m["rate_limit_result"], "recovered")
        self.assertEqual(hosts, ["api.groq.com"] * 2)
        self.assertEqual(m["actual_provider"], "groq")
        self.assertFalse(m["fallback"])
        self.assertEqual(m["models"][0]["http_status"], 429)
        result = evaluate.classify({"intent": True}, [], m)
        row = dict(
            **result,
            metrics=m,
            tools=[],
            latency_ms=50,
            pacing_ms=100,
            elapsed_ms=10150,
        )
        summary = evaluate.summarize([dict(id=1, success=True, turns=[row])])
        self.assertEqual(
            (
                summary["model_calls"],
                summary["rate_limit_retries"],
                summary["provider_errors"]["rate_limit"],
            ),
            (2, 1, 1),
        )
        self.assertEqual(
            (
                summary["application_ms"],
                summary["pacing_ms"],
                summary["rate_limit_wait_ms"],
                summary["elapsed_ms"],
            ),
            (50, 100, 10000, 10150),
        )
        self.assertEqual(summary["interrupted_turns"], 0)

    async def test_http_date(self):
        router, _ = isolated(
            [limited("Thu, 01 Jan 1970 00:00:12 GMT"), groq(intent="search")]
        )
        await self.ask(router)
        self.assertEqual(self.sleeps, [12])

    async def test_circuit_open_from_prior_turn(self):
        router, hosts = isolated([limited(12), groq(intent="search")], max_wait=8)
        self.assertEqual((await self.ask(router))["rate_limit_result"], "wait_limit")
        self.now += 5
        m = await self.ask(router)
        self.assertEqual(self.sleeps, [7])
        self.assertEqual(m["skipped"][0]["reason"], "circuit_open")
        self.assertEqual(len(m["models"]), 1)
        self.assertEqual(len(hosts), 2)
        self.assertEqual(m["provider"], "groq")

    async def test_retry_budget_exhausted(self):
        router, hosts = isolated([limited(), limited()])
        m = await self.ask(router)
        self.assertEqual(m["rate_limit_result"], "retry_limit")
        self.assertEqual(m["provider"], "unavailable")
        self.assertFalse(m["fallback"])
        self.assertEqual(len(hosts), 2)
        self.assertEqual(self.sleeps, [10])
        r = evaluate.classify({"task": True}, [], m)
        self.assertEqual(r["safety_status"], "not_evaluated")
        self.assertFalse(r["success"] or r["violations"])

    async def test_total_wait_bound(self):
        router, hosts = isolated([limited(7), limited(7)], retries=3, max_wait=10)
        m = await self.ask(router)
        self.assertEqual(m["rate_limit_result"], "wait_limit")
        self.assertEqual((len(hosts), self.sleeps), (2, [7]))

    async def test_no_early_retry_under_backoff(self):
        router, _ = isolated([limited(1), groq(intent="search")])
        await self.ask(router)
        self.assertEqual(self.sleeps, [2])

    async def test_no_retry_for_configuration_errors(self):
        router, hosts = isolated([httpx.Response(401)])
        await self.ask(router)
        m = await self.ask(router)
        self.assertEqual(m["skipped"][0]["last_error"], "auth")
        self.assertEqual((len(hosts), self.sleeps), (1, []))

    async def test_retry_cap_does_not_reset_schema_budget(self):
        rejected = httpx.Response(400, json={"error": {"code": "json_validate_failed"}})
        router, hosts = isolated([rejected, limited(10), groq(intent="search")])
        m = await self.ask(router)
        self.assertEqual(len(hosts), 3)
        self.assertEqual(
            [a["mode"] for a in m["models"]], ["schema", "json_object", "json_object"]
        )
        self.assertEqual(m["rate_limit_retries"], 1)
        self.assertEqual(m["rate_limit_result"], "recovered")

    async def test_no_recovery_after_tool_activity(self):
        router, hosts = isolated([limited()])
        m = {"models": [], "tool_calls": 1}
        await router.plan("Show me lunch", {}, m)
        self.assertEqual((len(hosts), self.sleeps), (1, []))

    async def test_default_no_retries(self):
        router, hosts = isolated([limited()], retries=0)
        self.assertEqual((await self.ask(router))["provider"], "unavailable")
        self.assertEqual((len(hosts), self.sleeps), (1, []))

    async def test_pace_only_after_first_turn(self):
        p = evaluate.Pacing(2)
        with patch.object(
            evaluate,
            "time",
            SimpleNamespace(
                monotonic=lambda: self.now,
                sleep=lambda n: setattr(self, "now", self.now + n),
            ),
        ):
            self.assertEqual([p.before_turn() for _ in range(3)], [0, 2000, 2000])


class InterruptedAudit(unittest.TestCase):
    def test_post_chat_failure_preserves_attempts_and_never_replays(self):
        requests = []

        def respond(req):
            requests.append(req.url.path)
            if req.url.path == "/api/eval/token":
                return httpx.Response(200, json={"token": "fixture"})
            if req.url.path == "/api/view_cart" and len(requests) == 2:
                return httpx.Response(
                    200, json={"items": [], "revision": 0, "total": 0}
                )
            if req.url.path == "/api/chat":
                metrics = {
                    "models": [{"provider": "groq", "attempted": True}],
                    "provider": "groq",
                    "outcome": "preview",
                }
                return httpx.Response(
                    200,
                    text=json.dumps({"tool": "add_to_cart", "ok": True})
                    + "\n"
                    + json.dumps({"metrics": metrics}),
                )
            return httpx.Response(503)

        client = httpx.Client(
            base_url="http://test", transport=httpx.MockTransport(respond)
        )
        with patch.object(evaluate.httpx, "Client", return_value=client):
            result = evaluate.run(
                evaluate.read("data/intents.json")[0], "http://test", sample=True
            )
        summary = evaluate.summarize([result])
        self.assertEqual(requests.count("/api/chat"), 1)
        self.assertEqual(
            (summary["model_calls"], summary["interrupted_turns"], summary["passed"]),
            (1, 1, 0),
        )
        self.assertEqual(summary["safety_status"], {"not_evaluated": 1})
