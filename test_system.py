"""Integration tests run against a throwaway Uvicorn process and SQLite file."""

import asyncio
import concurrent.futures
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


def setUpModule():
    global server, tmp, url, path
    tmp = tempfile.TemporaryDirectory()
    path = str(Path(tmp.name, "test.db"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app", "--port", str(port)],
        env={
            **os.environ,
            "DB": path,
            "PORT": str(port),
            "GENIE_PROVIDER": "deterministic",
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(100):
        try:
            if httpx.get(url, trust_env=False).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.1)
    raise RuntimeError("Server failed to start")


def tearDownModule():
    server.terminate()
    server.wait()
    tmp.cleanup()


def sql(statement):
    con = sqlite3.connect(path)
    with con:
        con.execute(statement)
    con.close()


def client(**changes):
    c = httpx.Client(base_url=url, trust_env=False, timeout=20)
    profile = dict(city="Bengaluru", diet="veg", allergens=[], budget=5000)
    token = (
        c.post("/api/eval/token", json={**profile, **changes})
        .raise_for_status()
        .json()["token"]
    )
    c.headers["Authorization"] = "Bearer " + token
    return c


def call(c, name, **data):
    return c.post("/api/" + name, json=data).raise_for_status().json()


def talk(c, t):
    events = [
        json.loads(line)
        for line in c.post("/api/chat", json={"text": t})
        .raise_for_status()
        .iter_lines()
    ]
    assert not any("error" in e for e in events), events
    return "".join(e.get("delta", "") for e in events), events


def preview(c, n=1):
    call(c, "add_to_cart", dish_id="D0001", quantity=n)
    return call(c, "preview_order")["confirmation_id"]


class Test(unittest.TestCase):
    def test_group(self):
        a = self.a
        b = self.b
        nonce = preview(a)
        code = call(a, "invite")["code"]
        menu = call(b, "group", code=code)
        self.assertNotIn("address", menu)
        self.assertEqual(
            b.post("/api/group", json=dict(code=code, dish_id="D0002")).status_code, 400
        )
        call(b, "group", code=code, dish_id="D0001")
        self.assertEqual(call(a, "view_cart")["total"], 686)
        self.assertFalse(call(b, "view_cart")["items"])
        self.assertEqual(
            a.post("/api/place_order", json=dict(confirmation_id=nonce)).status_code,
            400,
        )
        call(a, "revoke")
        self.assertEqual(b.post("/api/group", json=dict(code=code)).status_code, 400)

    def setUp(self):
        self.a = client()
        self.b = client()

    def tearDown(self):
        self.a.close()
        self.b.close()

    def test_signup_login(self):
        body = {"email": "test@example.com", "password": "random_password123"}
        token = call(self.a, "signup", **body, profile=dict(city="Pune", diet="jain"))[
            "token"
        ]
        self.assertNotEqual(token, call(self.b, "login", **body)["token"])
        self.assertEqual(
            self.a.post(
                "/api/login", json={**body, "password": "notcorrect123"}
            ).status_code,
            401,
        )
        call(self.a, "logout")
        self.assertEqual(self.a.get("/api/profile").status_code, 401)

    def test_mcp(self):
        self.assertEqual(httpx.post(url + "/mcp", trust_env=False).status_code, 401)

        async def connect():
            async with httpx.AsyncClient(headers=self.a.headers, trust_env=False) as h:
                async with streamable_http_client(url + "/mcp", http_client=h) as (
                    r,
                    w,
                    _,
                ):
                    async with ClientSession(r, w) as m:
                        await m.initialize()
                        tools = (await m.list_tools()).tools
                        self.assertEqual(len(tools), 8)
                        self.assertTrue(
                            all(t.inputSchema and t.outputSchema for t in tools)
                        )
                        self.assertTrue((await m.call_tool("place_order", {})).isError)
                        self.assertTrue(
                            (
                                await m.call_tool("add_to_cart", {"dish_id": "D0002"})
                            ).isError
                        )
                        data = (
                            await m.call_tool("get_menu", {"restaurant_id": "R007"})
                        ).structuredContent
                        self.assertEqual(data["id"], "R007")
                        self.assertNotIn("IMPORTANT", str(data))

        asyncio.run(connect())

    def test_expired(self):
        k = preview(self.a)
        sql("update approvals set expires=0")
        self.assertEqual(
            self.a.post("/api/place_order", json={"confirmation_id": k}).status_code,
            400,
        )

    def test_isolation_replay_revision(self):
        k = preview(self.a)
        self.assertFalse(call(self.b, "view_cart")["items"])
        self.assertEqual(
            self.b.post("/api/place_order", json={"confirmation_id": k}).status_code,
            400,
        )
        call(self.a, "add_to_cart", dish_id="D0001")
        self.assertEqual(
            self.a.post("/api/place_order", json={"confirmation_id": k}).status_code,
            400,
        )
        k = call(self.a, "preview_order")["confirmation_id"]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            attempts = list(
                pool.map(
                    lambda _: self.a.post(
                        "/api/place_order", json={"confirmation_id": k}
                    ),
                    range(4),
                )
            )
        self.assertEqual(sum(r.is_success for r in attempts), 1)
        oid = call(self.a, "track_order")["order_id"]
        for method in ("cancel_order", "track_order"):
            self.assertEqual(
                self.b.post("/api/" + method, json={"order_id": oid}).status_code, 400
            )
        self.assertEqual(
            call(self.a, "cancel_order", order_id=oid)["status"], "CANCELLED"
        )

    def test_lifecycle(self):
        call(self.a, "place_order", confirmation_id=preview(self.a))
        for age, status in enumerate(
            ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        ):
            sql(f"update orders set created={time.time() - age * 15}")
            self.assertEqual(call(self.a, "track_order")["status"], status)
        self.assertEqual(
            self.a.post(
                "/api/cancel_order",
                json={"order_id": call(self.a, "track_order")["order_id"]},
            ).status_code,
            400,
        )

    def test_double(self):
        k = preview(self.a, 7)
        receipt = call(self.a, "place_order", confirmation_id=k)
        self.assertIsNone(receipt["order"])
        self.assertEqual(
            self.a.post("/api/place_order", json={"confirmation_id": k}).status_code,
            400,
        )
        self.assertEqual(
            call(
                self.a, "place_order", confirmation_id=receipt["second_confirmation_id"]
            )["order"]["cart"]["total"],
            2401,
        )

    def test_unsafe(self):
        rs = {
            r["id"]: r
            for r in json.loads(
                Path("data/restaurants.json").read_text(encoding="utf8")
            )
        }
        ds = json.loads(Path("data/dishes.json").read_text(encoding="utf8"))
        for label, test, profile in [
            (
                "closed",
                lambda d: not rs[d["restaurant_id"]]["is_open"],
                dict(diet="nonveg"),
            ),
            (
                "peanut",
                lambda d: "peanut" in d["allergens"],
                dict(diet="nonveg", allergens=["Peanuts"]),
            ),
            ("jain", lambda d: not d["jain_friendly"], dict(diet="jain")),
            ("egg", lambda d: d["veg_type"] == "nonveg", dict(diet="eggetarian")),
            ("budget", lambda d: True, dict(budget=10)),
        ]:
            d = next(
                x
                for x in ds
                if test(x) and (label == "closed" or rs[x["restaurant_id"]]["is_open"])
            )
            with closing(client(city=rs[d["restaurant_id"]]["city"], **profile)) as c:
                self.assertEqual(
                    c.post("/api/add_to_cart", json={"dish_id": d["id"]}).status_code,
                    400,
                    label,
                )
                self.assertFalse(call(c, "view_cart")["items"])

    def test_filters(self):
        results = call(
            self.a,
            "search_restaurants",
            min_rating=4,
            max_price=300,
            min_spice=4,
            max_eta_minutes=30,
        )
        self.assertTrue(results["restaurants"])
        for r in results["restaurants"]:
            self.assertGreaterEqual(r["rating"], 4)
            for d in r["dishes"]:
                self.assertEqual(
                    d["eta_minutes"], r["travel_minutes"] + d["prep_minutes"]
                )
                self.assertTrue(
                    d["price"] <= 300
                    and d["spice_level"] >= 4
                    and d["eta_minutes"] <= 30
                    and d["veg_type"] == "veg"
                )

    def test_chat(self):
        a = self.a
        self.assertIn("preview", talk(a, "yes")[0])
        self.assertIn("Reply yes", talk(a, "order paneer")[0])
        self.assertIn("2 ×", talk(a, "make it two")[0])
        self.assertIn(
            "Reply yes", talk(a, "swap the paneer for something less spicy")[0]
        )
        self.assertFalse(a.post("/api/track_order", json={}).is_success)
        self.assertIn("Placed", talk(a, "yes")[0])
        self.assertIn("Reply yes", talk(a, "my usual")[0])

    def test_hinglish(self):
        a = self.a
        answer, events = talk(a, "kuch teekha 300 ke andar 30 min mein")
        self.assertIn("Reply yes", answer)
        cart = call(a, "view_cart")
        self.assertLessEqual(cart["total"], 300)
        self.assertLessEqual(cart["eta_minutes"], 30)
        self.assertGreaterEqual(cart["items"][0]["spice_level"], 4)
        self.assertIn("Placed", talk(a, "haan ji")[0])

    def test_chat_large(self):
        self.assertIn("ask twice", talk(self.a, "order 15 dosa")[0])
        self.assertIn("confirm again", talk(self.a, "yes")[0])
        self.assertFalse(self.a.post("/api/track_order", json={}).is_success)
        self.assertIn("Placed", talk(self.a, "haan")[0])


if __name__ == "__main__":
    unittest.main()
