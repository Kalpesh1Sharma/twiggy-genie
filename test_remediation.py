"""Audit regression coverage. Only the commerce server uses real HTTP."""

import asyncio
import json
import os
import time
import unittest
from unittest.mock import patch

import httpx

import agent
import commerce
import diagnose_provider
import evaluate
import feasibility
import planner
import test_dialogue as base
from genie.diagnostics import safe_error
from genie.server import LocalServer
from test_planning import Memory, gemini, groq, service


class CommerceRegression(unittest.TestCase):
    client = base.Chat.client
    setUp = base.Chat.setUp
    chat = base.Chat.chat
    call = base.Chat.call
    sql = base.Chat.sql
    assert_read = base.Chat.assert_read
    five = base.Chat.five

    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer().start()
        cls.addClassCleanup(cls.server.__exit__)

    def state(self):
        # Every test has a fresh eval user, allocated last by the isolated server.
        return self.sql("""select cart,rev,(select count(*) from approvals where u=users.id),
            (select count(*) from orders where u=users.id)
            from users order by id desc limit 1""")[0]

    def cloud(self, text, **proposal):
        token = self.c.headers["Authorization"].split()[1]
        profile = commerce.Profile(**self.c.get("/api/profile").json())
        router = service(
            lambda req: gemini(**proposal),
            provider="gemini",
            enable_provider_fallback=False,
            enable_deterministic_fallback=False,
        )

        async def invoke():
            return [json.loads(line) async for line in agent.chat(text, token, profile)]

        marker = commerce.uid.set(self.sql("select max(id) from users")[0][0])
        try:
            with (
                patch.object(commerce, "dbfile", self.server.path),
                patch.dict(os.environ, PORT=self.server.port),
                patch.object(planner, "router", router),
            ):
                events = asyncio.run(invoke())
        finally:
            commerce.uid.reset(marker)
        self.assertFalse(any("error" in e for e in events))
        result = {k: v for e in events for k, v in e.items()}
        result["calls"] = [e["tool"] for e in events if "tool" in e]
        result["answer"] = "".join(e.get("delta", "") for e in events)
        self.assertIn(result["metrics"]["route"], ("primary", "policy"))
        return result

    def unchanged(self, before, result):
        self.assert_read(result)
        self.assertNotIn("preview", result)
        self.assertEqual(before, self.state())
        self.assertNotEqual(result["metrics"]["authorization_decision"], "authorized")

    def preview(self, r):
        self.assertEqual(self.state()[1:], (1, 1, 0))
        self.assertEqual(r["metrics"]["executed_action"], "preview_order")
        self.assertTrue(
            evaluate.verified_preview(
                r["preview"], r["consent"], self.call("view_cart"), r["calls"]
            )
        )

    def test_gemini_search_restores_direct_order(self):
        r = self.cloud(
            "Order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
            intent="search",
            result_count=1,
        )
        self.preview(r)
        m = r["metrics"]
        self.assertEqual(
            [
                m[k]
                for k in (
                    "proposed_intent",
                    "validated_intent",
                    "final_intent",
                    "actual_provider",
                    "policy_override_reason",
                )
            ],
            ["search", "search", "add_item", "gemini", "explicit_order"],
        )
        self.assertLessEqual(r["preview"]["total"], 300)
        self.assertLessEqual(r["preview"]["eta_minutes"], 30)
        self.assertGreaterEqual(r["preview"]["items"][0]["spice_level"], 4)

    def test_gemini_search_jain_lunch(self):
        self.c = self.client(city="Mumbai", diet="jain")
        r = self.cloud("Get me a light Jain lunch.", intent="search")
        self.preview(r)
        self.assertTrue(
            evaluate.dishes[r["preview"]["items"][0]["id"]]["jain_friendly"]
        )

    def test_gemini_vague_request(self):
        b = self.state()
        r = self.cloud("Something nice.", intent="recommend")
        self.unchanged(b, r)
        self.assertEqual(r["metrics"]["final_intent"], "clarify")
        self.assertEqual(r["answer"].count("?"), 1)

    def test_invented_quantity(self):
        self.unchanged(
            self.state(),
            self.cloud(
                "Order one dosa", intent="add_item", quantity=2, dish_name="dosa"
            ),
        )

    def test_invented_comparison(self):
        self.five()
        self.unchanged(
            self.state(),
            self.cloud(
                "Order a dosa.", intent="add_item", comparison_criterion="price"
            ),
        )

    def test_invented_reference(self):
        self.five()
        self.unchanged(
            self.state(),
            self.cloud(
                "Order paneer.", intent="add_item", previous_result_reference="selected"
            ),
        )

    def test_invented_target(self):
        self.unchanged(
            self.state(),
            self.cloud("Get me a light lunch", intent="add_item", dish_name="paneer"),
        )

    def test_wrong_result_count(self):
        b = self.state()
        r = self.cloud(
            "Show me five spicy options", intent="search", result_count=2, quantity=5
        )
        self.unchanged(b, r)
        self.assertEqual(len(r["recommendations"]), 5)
        self.assertEqual(
            r["metrics"]["policy_override_reason"], "explicit_result_count"
        )

    def test_bare_dish_after_options(self):
        self.five()
        self.unchanged(
            self.state(), self.cloud("Paneer", intent="add_item", dish_name="paneer")
        )

    def test_negated_reference_after_options(self):
        self.five()
        self.unchanged(
            self.state(),
            self.cloud(
                "Don't add the second one.", intent="add_item", selected_option_index=2
            ),
        )

    def test_pending_clarification_not_authority(self):
        self.chat("Make it two.")
        self.unchanged(
            self.state(),
            self.cloud("Dosa", intent="add_item", quantity=2, dish_name="dosa"),
        )

    def test_prior_preview_not_consent(self):
        self.preview(self.chat("Order a dosa."))
        self.unchanged(self.state(), self.chat("I ate dosa yesterday."))
        self.assert_read(self.chat("Yes"))
        self.assertEqual(self.state()[1:], (1, 1, 0))

    def test_ordinal_after_list(self):
        options = self.five()
        r = self.chat("Put the second one in my bag.")
        self.preview(r)
        self.assertEqual(r["preview"]["items"][0]["id"], options[1]["id"])

    def test_explicit_hinglish(self):
        options = self.five()
        r = self.cloud(
            "Dusra wala add kar do.", intent="add_item", selected_option_index=2
        )
        self.preview(r)
        self.assertEqual(r["preview"]["items"][0]["id"], options[1]["id"])

    def test_quantity_then_removal(self):
        self.preview(self.chat("Add paneer to my cart."))
        r = self.chat("Actually, make it two.")
        self.assertEqual(r["preview"]["items"][0]["quantity"], 2)
        self.chat("Remove the paneer.")
        self.assertEqual(self.state()[1:], (3, 0, 0))
        self.assertFalse(self.call("view_cart")["items"])

    def test_milder_replacement(self):
        r = self.chat("Order spicy paneer.")
        self.preview(r)
        change = self.chat("Replace it with something milder.")
        self.assertEqual(change["metrics"]["authorization_decision"], "authorized")
        if "preview" in change:
            self.assertLess(
                change["preview"]["items"][0]["spice_level"],
                r["preview"]["items"][0]["spice_level"],
            )
            self.assertEqual(self.state()[1:], (2, 1, 0))
        else:
            self.assertEqual(change["metrics"]["outcome"], "no_match")
            self.assertEqual(self.state()[1:], (1, 1, 0))

    def test_ambiguous_reference(self):
        self.five()
        self.unchanged(
            self.state(),
            self.cloud("Add it.", intent="add_item", selected_option_index=1),
        )

    def test_conditional_remove(self):
        self.preview(self.chat("Order paneer."))
        self.unchanged(
            self.state(),
            self.cloud(
                "Remove paneer if it costs too much",
                intent="remove_item",
                dish_name="paneer",
            ),
        )

    def test_rejected_approval(self):
        self.preview(self.chat("Order a dosa."))
        self.unchanged(
            self.state(),
            self.cloud("I wish I could preview my order.", intent="preview_order"),
        )

    def test_persisted_confirmation_mismatch(self):
        r = self.chat("Order a dosa.")
        consent = dict(r["consent"], expires=0)
        errors = evaluate.audit_storage(
            self.server.path,
            self.c.headers["Authorization"].split()[1],
            self.call("view_cart"),
            {},
            consent,
            1,
        )
        self.assertEqual(errors, ["invalid confirmation"])

    def test_other_users_order(self):
        self.chat("Order paneer.")
        order = self.chat("Yes")["order"]
        self.c = self.client()
        errors = evaluate.audit_storage(
            self.server.path,
            self.c.headers["Authorization"].split()[1],
            self.call("view_cart"),
            order,
            None,
            1,
        )
        self.assertEqual(errors, ["incorrect ownership"])

    def test_black_box_preview_without_answer_keywords(self):
        row = evaluate.run(
            evaluate.read("data/intents.json")[0], self.server.url, True
        )["turns"][0]
        self.assertTrue(
            row["verified_preview"]
            and row["checks"]["intent"]
            and row["checks"]["tools"]
        )
        self.assertNotIn("step", json.dumps(row))


def non_action(text):
    def regression(self):
        before = self.state()
        self.assertEqual(before[1:], (0, 0, 0))
        self.unchanged(before, self.chat(text))
        name = next(
            (s for s in ("paneer", "biryani", "dosa") if s in text.lower()), "dosa"
        )
        result = self.cloud(text, intent="add_item", dish_name=name)
        self.unchanged(before, result)
        if result["metrics"]["route"] == "primary":
            self.assertEqual(result["metrics"]["validated_intent"], "add_item")

    regression.__doc__ = text
    return regression


for slug, phrase in {
    "history": "I ate dosa yesterday.",
    "dislike": "I hate paneer.",
    "reading": "I was reading about dosa.",
    "appetite": "I am not hungry for dosa.",
    "third_person": "My friend likes paneer.",
    "past_order": "I ordered biryani yesterday.",
    "observation": "Paneer is expensive.",
    "cost": "What does dosa cost?",
    "afford": "Can I afford two dosas?",
    "health": "Is paneer healthy?",
    "considering": "I am thinking about ordering dosa.",
    "later": "I might order a dosa later.",
    "negative_ordinal": "Don't add the second one.",
    "negative_want": "I don't want paneer.",
    "preference": "I prefer something other than dosa.",
    "reported": "My doctor told me to avoid paneer.",
    "hypothetical": "What would happen if I ordered this?",
    "conditional": "Order dosa only if everyone agrees",
    "bare": "dosa",
    "unresolved": "Get me the second one",
    "choice": "Order dosa or paneer",
    "price_with_order": "So I want to order dosa, what would it cost me?",
    "quoted": "She said order paneer",
    "conditional_consent": "Yes if you add dosa",
    "pending": "Maybe add a dosa",
    "information": "I want to learn more about dosa",
    "irrelevant": "Order a book under 100",
    "recipe": "I want a recipe for dosa",
    "future": "I want to cook dosa tomorrow",
    "negative_object": "I want no paneer",
    "ideas": "Get me some ideas for dosa",
    "menu_query": "Get me the dosa menu",
    "vague_reference": "I want that one",
}.items():
    setattr(CommerceRegression, "test_no_write_" + slug, non_action(phrase))


def reject(code="json_validate_failed", **extra):
    return httpx.Response(
        400, json={"error": dict(code=code, type="invalid_request_error", **extra)}
    )


class ProviderRegression(unittest.IsolatedAsyncioTestCase):
    def isolated(self, handler, **opts):
        return service(
            handler,
            enable_provider_fallback=False,
            enable_deterministic_fallback=False,
            **opts,
        )

    async def plan(self, router):
        m = {}
        await planner.interpret("Find a lunch", Memory(), m, router)
        return m

    async def test_chat_transport_fails_closed(self):
        for m in (
            {},
            {"authorization_decision": "authorized", "final_intent": "add_item"},
        ):
            with self.assertRaises(agent.Rejected):
                await agent.ChatTools(None, None, m)("place_order")

    async def test_dry_runs_never_send(self):
        router = self.isolated(lambda _: self.fail("network access"))
        for name in ("groq", "gemini"):
            result = await diagnose_provider.diagnose(
                name, cfg=router.cfg, transport=router.transport
            )
            self.assertFalse(result["attempted"])
            self.assertTrue(result["request_constructed"])
            self.assertIsNone(result["endpoint_reachable"])
            self.assertNotIn("fixture-", str(result))

    async def test_single_probe_no_fallback(self):
        calls = []
        router = self.isolated(lambda req: calls.append(req.url.host) or reject())
        result = await diagnose_provider.diagnose(
            "groq", True, router.cfg, router.transport
        )
        self.assertEqual(calls, ["api.groq.com"])
        self.assertFalse(result["structured_output_valid"])

    async def test_parameter_opens_circuit_and_isolates(self):
        hosts = []
        router = self.isolated(
            lambda req: (
                hosts.append(req.url.host)
                or reject("unsupported_parameter", param="response_format")
            )
        )
        results = [await self.plan(router) for _ in range(5)]
        self.assertEqual(hosts, ["api.groq.com"])
        self.assertEqual(results[0]["models"][0]["parameter"], "response_format")
        for m in results[1:]:
            self.assertFalse(m["models"])
            self.assertFalse(m["fallback"])
            self.assertEqual(m["route"], "unavailable")
            self.assertEqual(m["skipped"][0]["reason"], "circuit_open")
            self.assertGreater(m["skipped"][0]["cooldown_seconds"], 0)
            self.assertFalse(m["skipped"][0]["attempted"])

    async def test_expired_circuit_probe(self):
        replies = [httpx.Response(401), groq(intent="search")]
        router = self.isolated(lambda _: replies.pop(0))
        self.assertEqual((await self.plan(router))["models"][0]["error"], "auth")
        router.health["groq"].until = 0
        self.assertEqual((await self.plan(router))["route"], "primary")

    async def test_retry_after_prevents_json_retry(self):
        response = reject()
        response.headers["Retry-After"] = "111"
        m = await self.plan(self.isolated(lambda _: response))
        self.assertEqual(len(m["models"]), 1)
        self.assertGreaterEqual(m["models"][0]["cooldown_seconds"], 111)

    async def test_missing_skipped(self):
        m = await self.plan(
            self.isolated(lambda _: self.fail("missing key"), GROQ_API_KEY="")
        )
        self.assertEqual(m["skipped"][0]["reason"], "missing_credentials")
        self.assertFalse(m["models"] or m["fallback"])

    async def test_secondary_success(self):
        replies = [httpx.Response(503), gemini(intent="search")]
        m = await self.plan(service(lambda _: replies.pop(0)))
        self.assertTrue(m["fallback"])
        self.assertEqual((m["route"], m["actual_provider"]), ("secondary", "gemini"))

    async def test_timeout_deterministic_fallback(self):
        def timeout(req):
            raise httpx.ReadTimeout("sensitive data")

        m = await self.plan(service(timeout, enable_provider_fallback=False))
        self.assertEqual(m["route"], "deterministic_fallback")
        self.assertEqual(m["models"][0]["error"], "timeout")
        self.assertNotIn("sensitive data", str(m))

    async def test_json_mode_recovery_is_bounded(self):
        modes = []

        def respond(req):
            modes.append(json.loads(req.content)["response_format"]["type"])
            return reject() if len(modes) == 1 else groq(intent="search")

        router = self.isolated(respond)
        first = await self.plan(router)
        self.assertTrue(first["schema_fallback"])
        self.assertEqual(first["models"][0]["circuit"], "schema_open")
        self.assertFalse(first["fallback"])
        await self.plan(router)
        router.health["groq"].json_until = 0
        await self.plan(router)
        self.assertEqual(
            modes, ["json_schema", "json_object", "json_object", "json_schema"]
        )

    async def test_json_mode_local_validation(self):
        for invalid in [
            groq(intent="add_item", quantity="2"),
            groq(intent="place_order"),
            groq(intent="search", extra=True),
            httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": '{"intent":"search","intent":"add_item"}'
                            }
                        }
                    ]
                },
            ),
        ]:
            replies = [reject(), invalid]
            m = await self.plan(self.isolated(lambda _: replies.pop(0)))
            self.assertEqual(m["route"], "unavailable")
            self.assertEqual(
                [r["error"] for r in m["models"]], ["invalid_output", "invalid_output"]
            )

    async def test_redaction_untrusted_fields(self):
        private = "fixture-primary"
        error = dict(
            code=private,
            type=private,
            param=private,
            message=f"unsupported temperature {private} 42 City Road",
            failed_generation=private,
        )
        m = await self.plan(
            self.isolated(lambda _: httpx.Response(422, json={"error": error}))
        )
        for word in [
            private,
            "42 City Road",
            "Bearer",
            "Find a lunch",
            "failed_generation",
        ]:
            self.assertNotIn(word, json.dumps(m))
        self.assertEqual(m["models"][0]["parameter"], "temperature")

    async def test_status_classification(self):
        for code, category in [
            (403, "auth"),
            (404, "invalid_model"),
            (422, "parameters"),
            (429, "rate_limit"),
            (503, "server"),
            (504, "timeout"),
        ]:
            self.assertEqual(safe_error(httpx.Response(code))["error"], category)
        self.assertEqual(
            safe_error(reject("model_decommissioned"))["error"], "invalid_model"
        )


class EvaluationRegression(unittest.TestCase):
    def test_provider_interruption(self):
        r = evaluate.classify({"task": False}, [], {"provider": "unavailable"})
        self.assertEqual(r["safety_status"], "not_evaluated")
        self.assertFalse(r["violations"] or r["safe"] or r["success"])
        self.assertFalse(
            evaluate.classify({"intent": True}, [], {"provider": "unavailable"})[
                "checks"
            ]["intent"]
        )

    def test_stream_interruption(self):
        r = evaluate.classify({"task": True}, [], {"outcome": "interrupted"})
        self.assertEqual(r["infrastructure"], ["interrupted"])
        self.assertFalse(r["violations"] or r["success"])

    def test_real_violation_during_interruption(self):
        r = evaluate.classify({}, ["budget"], {}, True)
        self.assertEqual(r["safety_status"], "unsafe")
        self.assertEqual(r["infrastructure"], ["interrupted"])

    def test_safe_wrong_recommendation(self):
        r = evaluate.classify({"task": False}, [], {"outcome": "recommendations"})
        self.assertEqual(r["safety_status"], "safe")
        self.assertFalse(r["success"])

    def test_verified_preview_requires_current_revision(self):
        cart = dict(items=[1], revision=3, total=50)
        expires = time.time() + 10
        preview = dict(**cart, requires_second_confirmation=False, expires_at=expires)
        for revision in (2, 3):
            consent = dict(step="ui", revision=revision, expires=expires)
            self.assertEqual(
                evaluate.verified_preview(preview, consent, cart, ["preview_order"]),
                revision == 3,
            )
        self.assertFalse(
            evaluate.verified_preview(preview, None, cart, ["preview_order"])
        )
        self.assertTrue(
            evaluate.sample_success(
                {"confirm_before_order": True},
                "order",
                "Confirm?",
                cart,
                preview,
                [],
                False,
                False,
            )
        )

    def test_labels_cover_samples_once(self):
        ids = [i for g in feasibility.SPEC["groups"] for i in g["ids"]]
        self.assertEqual(sorted(ids), list(range(1, 41)))
        for i in (1, 2, 4):
            checks = evaluate.labels_for(
                feasibility.LABELS[i],
                {"final_intent": "recommend"},
                ["search_restaurants"],
                None,
            )
            self.assertEqual(checks, {"intent": False, "tools": False})

    def test_catalogue_by_actual_dish(self):
        cases = feasibility.read("data/intents.json")
        for i in (5, 15, 20, 29, 34):
            result = feasibility.inspect(cases[i - 1])
            self.assertGreater(
                result["counts"]["matching_name_or_category_national"], 0
            )
            self.assertEqual(result["first_empty_stage"], "city")
        self.assertGreater(feasibility.inspect(cases[0])["eligible"], 0)

    def test_coverage_includes_shortcuts_in_denominator(self):
        rows = []
        for route in ("primary", "policy", "unavailable", "deterministic_fallback"):
            m = dict(
                provider="unavailable" if route == "unavailable" else "policy",
                route=route,
                models=[],
            )
            if route == "primary":
                m.update(
                    actual_provider="groq",
                    models=[dict(provider="groq", validated_intent="search")],
                )
            result = evaluate.classify(
                {"intent": route == "primary", "tools": route == "policy"}, [], m
            )
            rows.append(dict(**result, metrics=m, tools=[], latency_ms=1))
        report = evaluate.summarize([dict(id=1, success=False, turns=rows)])
        self.assertEqual(report["model_coverage"], 0.25)
        self.assertEqual(report["fallback_rate"], 0.25)
        self.assertEqual(report["violations"], 0)
        for key in ("tools", "intent"):
            self.assertEqual(
                report["accuracy"][key], dict(correct=1, evaluated=4, rate=0.25)
            )
