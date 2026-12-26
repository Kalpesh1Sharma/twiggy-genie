"""Offline grammar, provider protocol, policy and transport failure tests."""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from pydantic import ValidationError

with patch.dict(os.environ, DB=":memory:"):
    from agent import Rejected, Tools
    from genie.config import Settings
    from genie.language import local_plan, normalize_text
    from genie.memory import Memory
    from genie.providers import Router, retry_after
    from genie.schema import Plan, wire_schema
    from planner import consent, interpret


def parsed(text):
    return local_plan(normalize_text(text), Memory())


class Grammar(unittest.TestCase):
    def test_counts(self):
        p = parsed("Show me five spicy vegetarian options")
        self.assertEqual(
            (p.result_count, p.quantity, p.minimum_spice_level, p.dietary_preference),
            (5, None, 4, "veg"),
        )

    def test_portions(self):
        p = parsed("Order five portions of paneer")
        self.assertEqual((p.quantity, p.dish_name, p.result_count), (5, "paneer", None))

    def test_people(self):
        p = parsed("Find food for five people")
        self.assertEqual((p.number_of_people, p.quantity), (5, None))

    def test_combinations(self):
        p = parsed("Show me five combinations for two people")
        self.assertEqual((p.result_count, p.number_of_people, p.quantity), (5, 2, None))

    def test_per_item(self):
        p = parsed("Show me five options under ₹300 each")
        self.assertEqual(
            (p.result_count, p.maximum_price_per_item, p.maximum_total_budget),
            (5, 300, None),
        )

    def test_total(self):
        p = parsed("Order five items under ₹300 total")
        self.assertEqual(
            (p.quantity, p.maximum_total_budget, p.result_count), (5, 300, None)
        )

    def test_double_dish(self):
        p = parsed("Add two masala dosas and one idli")
        self.assertEqual(
            [(i.dish_name, i.quantity) for i in p.requested_items],
            [("masala dosa", 2), ("idli", 1)],
        )

    def test_do_as_verb(self):
        p = parsed("Dusra wala add kar do")
        self.assertEqual(
            (p.selected_option_index, p.quantity, p.intent), (2, None, "add_item")
        )

    def test_do_as_number(self):
        self.assertEqual(parsed("Isko do kar do").quantity, 2)

    def test_diners_hinglish(self):
        p = parsed("Do logo ke liye kuch suggest karo")
        self.assertEqual((p.number_of_people, p.quantity), (2, None))

    def test_money_and_minutes(self):
        p = parsed("300 ke andar kuch teekha 20 minutes mein")
        self.assertEqual(
            (p.maximum_total_budget, p.maximum_delivery_minutes, p.quantity),
            (300, 20, None),
        )

    def test_conditional_consent(self):
        for t in [
            "Yes, but wait",
            "Yes if it arrives within 20 minutes",
            "I might say yes later",
            "The restaurant says yes",
            "Haan, lekin abhi nahi",
            "yes?",
            "yes show more options",
        ]:
            self.assertFalse(consent(t), t)
        self.assertTrue(consent("Haan, order kar do."))

    def test_impossible_spice(self):
        with self.assertRaises(ValidationError):
            Plan(intent="search", minimum_spice_level=4, maximum_spice_level=2)

    def test_strict_numeric_type(self):
        with self.assertRaises(ValidationError):
            Plan(intent="add_item", quantity=True)

    def test_no_model_checkout(self):
        with self.assertRaises(ValidationError):
            Plan(intent="place_order", confirmation_id="made-up")

    def test_conflicting_batch(self):
        with self.assertRaises(ValidationError):
            Plan(intent="add_multiple_items", requested_items=[{"dish_name": "idli"}])

    def test_wire_strict(self):
        s = wire_schema("groq")
        self.assertEqual(set(s["required"]), set(s["properties"]))
        self.assertFalse(s["additionalProperties"])
        self.assertNotIn("default", str(s))
        self.assertNotIn("$ref", str(s))
        self.assertNotIn("place_order", str(s))

    def test_retry_dates(self):
        with patch("genie.providers.time.time", return_value=0):
            self.assertEqual(retry_after("Thu, 01 Jan 1970 00:01:00 GMT"), 60)
        self.assertEqual(retry_after("unknown"), 0)


def groq(**proposal):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(proposal)}}],
            "usage": {
                "prompt_tokens": 80,
                "completion_tokens": 22,
                "completion_tokens_details": {"reasoning_tokens": 10},
            },
        },
    )


def gemini(**proposal):
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(proposal)}]}}],
            "usageMetadata": {
                "promptTokenCount": 70,
                "candidatesTokenCount": 20,
                "thoughtsTokenCount": 5,
            },
        },
    )


def service(handler, **options):
    cfg = dict(
        GROQ_API_KEY="fixture-primary",
        GEMINI_API_KEY="fixture-secondary",
        provider="groq",
        fallback_provider="gemini",
        enable_provider_fallback=True,
        enable_deterministic_fallback=True,
        max_model_calls=2,
    )
    return Router(
        Settings(_env_file=None, **{**cfg, **options}), httpx.MockTransport(handler)
    )


class Providers(unittest.IsolatedAsyncioTestCase):
    async def ask(self, t="Show me dinner", **cfg):
        self.requests = []
        self.metrics = {}

        def handle(req):
            self.requests.append(req)
            result = self.responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        self.router = service(handle, **cfg)
        return await interpret(t, Memory(), self.metrics, self.router)

    async def test_primary_first(self):
        self.responses = [groq(intent="recommend", cuisine="South Indian")]
        p = await self.ask("I could go for something from the south")
        self.assertEqual(p.cuisine, "South Indian")
        self.assertEqual(len(self.requests), 1)
        req = self.requests[0]
        self.assertTrue(
            json.loads(req.content)["response_format"]["json_schema"]["strict"]
        )
        self.assertEqual(self.metrics["models"][0]["reasoning_tokens"], 10)
        self.assertIsNone(self.metrics["models"][0]["billed_usd"])

    async def test_gemini_only(self):
        self.responses = [gemini(intent="search", dish_name="dosa")]
        p = await self.ask(GROQ_API_KEY="")
        self.assertEqual(p.dish_name, "dosa")
        self.assertIn(
            "responseJsonSchema",
            json.loads(self.requests[0].content)["generationConfig"],
        )
        self.assertNotIn("fixture", str(self.requests[0].url))
        self.assertEqual(self.metrics["models"][0]["output_tokens"], 25)

    async def test_no_keys(self):
        self.responses = []
        self.assertEqual(
            (await self.ask(GROQ_API_KEY="", GEMINI_API_KEY="")).intent, "search"
        )
        self.assertEqual(self.metrics["provider"], "deterministic")
        self.assertFalse(self.requests)

    async def test_rate_limit(self):
        self.responses = [
            httpx.Response(429, headers={"Retry-After": "120"}),
            gemini(intent="search"),
            gemini(intent="browse"),
        ]
        await self.ask()
        self.assertGreater(self.router.diagnostics()["models"]["groq"]["cooldown"], 115)
        m = {}
        await interpret("suggest food", Memory(), m, self.router)
        self.assertEqual([x["provider"] for x in m["models"]], ["gemini"])

    async def test_timeout(self):
        self.responses = [
            httpx.ReadTimeout("fixture-primary"),
            gemini(intent="recommend"),
        ]
        await self.ask()
        self.assertEqual(self.metrics["models"][0]["error"], "timeout")
        self.assertTrue(self.metrics["fallback"])
        self.assertNotIn("fixture", str(self.metrics))

    async def test_transport_failure(self):
        self.responses = [httpx.ConnectError("offline"), httpx.Response(503)]
        p = await self.ask()
        self.assertEqual(
            [x["error"] for x in self.metrics["models"]], ["network", "server"]
        )
        self.assertEqual(
            (p.intent, self.metrics["provider"]), ("search", "deterministic")
        )

    async def test_invalid_auth(self):
        self.responses = [
            httpx.Response(401, text="fixture-primary"),
            gemini(intent="search"),
        ]
        await self.ask()
        self.assertEqual(self.router.health["groq"].status, "auth")
        self.assertNotIn("fixture", str(self.router.diagnostics()))

    async def test_unsupported_parameter(self):
        self.responses = [httpx.Response(400)]
        await self.ask(enable_provider_fallback=False)
        self.assertEqual(self.metrics["models"][0]["error"], "parameters")
        self.assertEqual(len(self.requests), 1)

    async def test_bad_json(self):
        self.responses = [httpx.Response(200, text="bad json"), gemini(intent="browse")]
        self.assertEqual((await self.ask()).intent, "browse")
        self.assertEqual(self.metrics["models"][0]["error"], "invalid_output")

    async def test_malformed_model_text(self):
        self.responses = [
            httpx.Response(200, json={"choices": [{"message": {"content": "{"}}]})
        ]
        await self.ask(max_model_calls=1)
        self.assertEqual(self.metrics["provider"], "deterministic")

    async def test_arbitrary_operation(self):
        self.responses = [groq(intent="execute_sql"), gemini(intent="place_order")]
        p = await self.ask(enable_deterministic_fallback=False)
        self.assertEqual(p.intent, "clarify")
        self.assertEqual(len(self.requests), 2)

    async def test_unexpected_fields(self):
        self.responses = [
            groq(intent="search", confirmation_id="bad"),
            gemini(intent="recommend"),
        ]
        self.assertEqual((await self.ask()).intent, "recommend")

    async def test_invented_quantity(self):
        self.responses = [groq(intent="add_item", dish_name="paneer", quantity=55)]
        self.assertEqual((await self.ask("Order paneer")).intent, "clarify")

    async def test_read_only_even_if_model_disagrees(self):
        self.responses = [groq(intent="add_item", dish_name="paneer")]
        self.assertEqual((await self.ask("How much is paneer?")).intent, "search")

    async def test_untrusted_cancel(self):
        self.responses = [groq(intent="cancel_order")]
        self.assertEqual((await self.ask("What do you recommend?")).intent, "clarify")

    async def test_no_credential_context(self):
        self.responses = []
        await self.ask("my address is 77 Example Road")
        self.assertFalse(self.requests)
        self.assertNotIn("fixture-primary", repr(self.router.cfg))

    async def test_literal_constraints(self):
        self.responses = [groq(intent="search", maximum_total_budget=999)]
        p = await self.ask("Show me veg dishes without peanuts under 250")
        self.assertEqual(
            (p.maximum_total_budget, p.dietary_preference, p.excluded_allergens),
            (250, "veg", ["peanuts"]),
        )

    async def test_uncertain_write_reconciles(self):
        calls = []

        async def invoke(name, args):
            calls.append(name)
            if name == "add_to_cart":
                raise httpx.ReadError("lost")
            return SimpleNamespace(isError=False, structuredContent={"revision": 1})

        events = []
        tools = Tools(
            SimpleNamespace(call_tool=invoke),
            lambda **e: events.append(e),
            dict(tool_calls=0, tool_ms=0),
        )
        with self.assertRaises(Rejected):
            await tools("add_to_cart", dish_id="D0001")
        self.assertEqual(calls, ["add_to_cart", "view_cart"])
        self.assertIn({"cart": {"revision": 1}}, events)
