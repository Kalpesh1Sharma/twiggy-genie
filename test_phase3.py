"""Phase 3 tests use the real isolated application with no cloud traffic."""

import asyncio
import unittest

import test_phase2
from genie.memory import Memory
from genie.server import LocalServer
from test_phase2 import planner
from test_planning import groq, service


class Customer(unittest.TestCase):
    client = test_phase2.Dialogue.client
    setUp = test_phase2.Dialogue.setUp
    chat = test_phase2.Dialogue.chat
    call = test_phase2.Dialogue.call
    sql = test_phase2.Dialogue.sql
    state = test_phase2.Dialogue.state
    assert_read = test_phase2.Dialogue.assert_read

    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer(fixed_hour=12).start()
        cls.addClassCleanup(cls.server.__exit__)

    def placed(self, dish="paneer"):
        self.chat("Order " + dish)
        return self.chat("Yes")["order"]

    def test_cancellation_explanations(self):
        self.placed()
        before = self.state()
        for text in [
            "How do I cancel my order?",
            "What happens if I cancel my order?",
            "Tell me about cancellation",
            "Mera order kaise cancel karu",
            "Cancel my order??",
        ]:
            r = self.chat(text)
            self.assertEqual(r["calls"], ["track_order"])
            self.assertIn("available", r["answer"])
            self.assert_read(r)
            self.assertEqual(self.state(), before)

    def test_help_cannot_mutate(self):
        self.chat("Order paneer")
        before = self.state()
        for t in [
            "Can you tell me how to remove the paneer?",
            "Paneer kaise hataun",
            "How to delete the first item",
        ]:
            r = self.chat(t)
            self.assert_read(r)
            self.assertIn("minus", r["answer"])
            self.assertEqual(self.state(), before)

    def test_history_enquiry_and_command(self):
        r = self.chat("My usual?")
        self.assertEqual(r["metrics"]["outcome"], "clarify")
        self.assert_read(r)
        self.placed()
        for t in [
            "My usual??",
            "What is my usual",
            "Mera usual kya hai",
            "Show my regular order",
        ]:
            r = self.chat(t)
            self.assert_read(r)
            self.assertIn("paneer", r["answer"].lower())
        self.assertIn("preview", self.chat("Order my usual"))

    def test_empty(self):
        self.assertEqual(
            self.chat("How can I cancel my order?")["metrics"]["outcome"], "clarify"
        )
        r = self.chat("Make it two.")
        self.assertEqual(
            (r["calls"], r["metrics"]["final_intent"]),
            (["view_cart"], "update_quantity"),
        )
        self.assert_read(r)

    def test_questions_preempt_misleading_planner(self):
        for text in ("My usual?", "How to cancel", "How do I remove paneer?"):
            proposed = []
            router = service(
                lambda req: proposed.append(True) or groq(intent="cancel_order")
            )
            m = {}
            asyncio.run(planner.interpret(text, Memory(), m, router))
            self.assertFalse(proposed)
            self.assertEqual(m["authorization_decision"], "read_only")

    def test_specific_multiple_and_foreign_order(self):
        old = self.placed()
        self.placed("dosa")
        r = self.chat("Can I cancel my order?")
        self.assertEqual(r["metrics"]["outcome"], "clarify")
        self.assert_read(r)
        r = self.chat("How can I cancel?", order_id=old["order_id"])
        self.assertEqual(r["order"]["order_id"], old["order_id"])
        self.assertIn(
            "preview", self.chat("Reorder this order", order_id=old["order_id"])
        )
        other = self.client()
        self.assertEqual(other.get("/api/orders").json(), [])
        self.assert_read(
            self.chat("Reorder this order", other, order_id=old["order_id"])
        )

    def test_displayed_identity_and_revision(self):
        old = self.chat("Show me dosa options")["recommendations"][0]
        self.chat("Show me paneer options")
        self.assert_read(
            self.chat("Add option 1", expected_dish_id=old["id"], expected_revision=0)
        )
        self.call("add_to_cart", dish_id="D1511")
        self.assert_read(
            self.chat(
                "Set cart line 1 to 2", expected_revision=0, expected_dish_id="D1511"
            )
        )
        self.assert_read(
            self.chat(
                "Set cart line 1 to 2", expected_revision=1, expected_dish_id="D1205"
            )
        )
        self.assertEqual(
            self.chat(
                "Set cart line 1 to 2", expected_revision=1, expected_dish_id="D1511"
            )["preview"]["items"][0]["quantity"],
            2,
        )

    def test_web_consent_requires_rendered_step(self):
        self.chat("Order paneer", require_step=True)
        self.assert_read(self.chat("Yes", require_step=True))
        r = self.chat("Checkout", require_step=True)
        self.assertIn(
            "order", self.chat("Yes", require_step=True, step=r["consent"]["step"])
        )
        self.assert_read(self.chat("Yes", require_step=True))

    def test_home_and_assets(self):
        self.c = self.client(diet="jain", budget=300, allergens=["peanut"])
        before = self.state()
        r = self.c.get("/api/home").raise_for_status().json()
        for d in r["picks"]:
            self.assertTrue(d["jain_friendly"])
            self.assertLessEqual(d["price"], 300)
            self.assertNotIn("peanut", d["allergens"])
        self.assertEqual(self.state(), before)
        self.assertTrue(self.c.get("/static/assets/logo.svg").is_success)
        self.assertFalse(self.c.get("/static/app.py").is_success)
