"""Disposable Phase 4 regressions. Tests never use the application's normal database."""

import json
import os
import re
import secrets
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

import httpx

import test_dialogue
from genie.server import LocalServer
from mcp_challenge import D, R, dish_ok, eta, fixtures, profile

with patch.dict(os.environ, DB=":memory:", GENIE_PROVIDER="deterministic"):
    import commerce as co


class Catalogue(unittest.TestCase):
    def test_exact_family_coverage(self):
        root = Path("static/assets")
        m = json.loads((root / "dish-art.json").read_bytes())
        self.assertEqual(len(m), 3000)
        self.assertEqual(set(m), set(D))
        self.assertEqual(len(set(m.values())), 46)
        self.assertEqual(
            set(m.values()), {p.name for p in root.glob("*.webp")} - {"map.webp"}
        )
        for i, d in D.items():
            family = re.sub(r" \(Coastal\)(?= |$)", "", d["name"])
            family = re.sub(r" \((Regular|Large|Special|Combo)\)$", "", family)
            self.assertEqual(m[i], family.lower().replace(" ", "-") + ".webp")
        for name in set(m.values()):
            self.assertRegex(name, r"^[a-z-]+\.webp$")
            data = (root / name).read_bytes()
            self.assertEqual((data[:4], data[8:12]), (b"RIFF", b"WEBP"))

    def test_distinct_after_image_rename(self):
        from genie.ranking import diverse, rank

        pool = [
            dict(
                d,
                cuisine=R[d["restaurant_id"]]["cuisine"],
                restaurant_rating=R[d["restaurant_id"]]["rating"],
                eta_minutes=eta(d),
            )
            for d in fixtures(profile())
        ]
        before = diverse(rank(pool, hour=12), 3, distinct_only=True)
        for i, d in enumerate(pool):
            d["photo"] = "z" + str(len(pool) - i)
        after = diverse(rank(pool[::-1], hour=12), 3, distinct_only=True)
        self.assertEqual([d["id"] for d in before], [d["id"] for d in after])
        self.assertEqual(len({d["name"].split(" (")[0] for d in after}), 3)


class Public(unittest.TestCase):
    client = test_dialogue.Chat.client
    call = test_dialogue.Chat.call
    chat = test_dialogue.Chat.chat
    assert_read = test_dialogue.Chat.assert_read

    @classmethod
    def setUpClass(cls):
        cls.server = LocalServer(fixed_hour=12).start()
        cls.addClassCleanup(cls.server.__exit__)

    def setUp(self):
        self.c = self.client(budget=5000)
        self.owner = self.sql("select max(id) from users")[0][0]

    def sql(self, sql, *params):
        with closing(sqlite3.connect(self.server.path)) as c, c:
            return c.execute(sql, params).fetchall()

    def order(self):
        self.call("add_to_cart", dish_id="D0001")
        return self.call(
            "place_order", confirmation_id=self.call("preview_order")["confirmation_id"]
        )["order"]["order_id"]

    def test_home_rank_oracle(self):
        p = profile()
        pool = fixtures(p)

        def quality(d):
            r = R[d["restaurant_id"]]
            return (
                -(
                    d["rating"]
                    + 0.3 * r["rating"]
                    + 0.3
                    * bool(re.search("rice|biryani|thali|paneer|dal", d["name"], re.I))
                    - 0.003 * eta(d)
                    - 0.0004 * d["price"]
                ),
                d["id"],
            )

        picks = {}
        for d in sorted(pool, key=quality):
            picks.setdefault(d["name"].partition(" (")[0], d["id"])
        actual = self.c.get("/api/home").json()["picks"]
        self.assertEqual([d["id"] for d in actual], list(picks.values())[:3])
        self.assertTrue(all(dish_ok(d, p) for d in actual))

    def test_zero_spice_inventory(self):
        p = profile()
        actual = self.call("search_restaurants", max_spice=0, per_restaurant=25)
        ids = {d["id"] for r in actual["restaurants"] for d in r["dishes"]}
        self.assertTrue(ids)
        self.assertEqual(ids, {i["id"] for i in fixtures(p) if not i["spice_level"]})

    def test_blank_cancel_never_reports_success(self):
        oid = self.order()
        self.assertEqual(
            self.c.post("/api/cancel_order", json={"order_id": ""}).status_code, 422
        )
        self.assertEqual(self.call("track_order", order_id=oid)["status"], "PLACED")

    def test_hinglish_correction_needs_current_amount(self):
        self.call("add_to_cart", dish_id="D0001", quantity=2)
        self.assert_read(self.chat("Teen nahi, ek hi rakho"))
        self.assert_read(self.chat("Do nahi, zero hi rakhna"))
        self.call("add_to_cart", dish_id="D0003")
        self.assert_read(self.chat("Do nahi, ek hi rakho"))
        self.assertEqual(self.call("view_cart")["revision"], 2)

    def test_conditional_removal_ambiguous(self):
        self.call(
            "add_to_cart",
            dish_id="D0001",
            additional_items=[dict(dish_id="D0003", quantity=1)],
        )
        self.chat("Checkout")
        self.assert_read(self.chat("Yes but remove it first"))
        self.assert_read(self.chat("Yes"))
        self.assertEqual(len(self.call("view_cart")["items"]), 2)

    def test_unknown_ingredient_and_profile(self):
        self.assertEqual(
            self.c.put(
                "/api/profile", json=profile(allergens=["unverified-oil"])
            ).status_code,
            422,
        )
        self.assertEqual(
            self.c.post(
                "/api/add_to_cart",
                json={
                    "dish_id": "D0001",
                    "limits": {"exclude_allergens": ["mystery spice"]},
                },
            ).status_code,
            422,
        )
        self.assertFalse(self.call("view_cart")["items"])

    def test_session_matrix(self):
        oid = self.order()
        with httpx.Client(base_url=self.server.url, trust_env=False) as anon:
            expired = self.client()
            self.sql(
                "update sessions set expires=0 where u=(select max(id) from users)"
            )
            self.c.post("/api/logout").raise_for_status()
            for client in (anon, expired, self.c):
                for url in (
                    "/api/home",
                    "/api/orders",
                    "/api/profile",
                    "/api/events/" + oid,
                ):
                    self.assertEqual(client.get(url).status_code, 401)
                for url in ("/api/track_order", "/api/view_cart", "/api/chat", "/mcp"):
                    self.assertEqual(client.post(url, json={}).status_code, 401)

    def test_headers_and_origins(self):
        for path in ("/", "/api/home", "/api/orders", "/api/profile"):
            r = self.c.get(path)
            self.assertIn("no-store", r.headers["cache-control"])
            self.assertIn("script-src 'self'", r.headers["content-security-policy"])
        asset = self.c.get("/static/assets/dabeli.webp")
        self.assertIn("public", asset.headers["cache-control"])
        self.assertEqual(
            self.c.get(
                "/static/assets/dabeli.webp",
                headers={"If-None-Match": asset.headers["etag"]},
            ).status_code,
            304,
        )
        for origin in (
            "null",
            "https://other.invalid",
            self.server.url.replace("http:", "https:"),
        ):
            headers = {"origin": origin}
            self.assertEqual(
                self.c.put("/api/profile", json=profile(), headers=headers).status_code,
                403,
            )
            self.assertEqual(
                self.c.post("/mcp", json={}, headers=headers).status_code, 403
            )
        self.assertEqual(
            self.c.post(
                "/api/view_cart", json={}, headers={"origin": self.server.url}
            ).status_code,
            200,
        )

    def test_password_and_error_redaction(self):
        pw = secrets.token_urlsafe()
        r = self.c.post(
            "/api/signup", json={"email": "invalid", "profile": {}, "password": pw}
        )
        self.assertEqual(r.status_code, 422)
        self.assertTrue(pw not in r.text)
        info = dict(email="test@example.invalid", password=pw)
        self.c.post(
            "/api/signup", json={**info, "profile": profile()}
        ).raise_for_status()
        self.assertTrue(
            pw
            not in self.sql("select password from users where email=?", info["email"])[
                0
            ][0]
        )
        self.assertEqual(
            self.c.post("/api/login", json={**info, "password": pw + "x"}).status_code,
            401,
        )

    def test_controlled_expiry(self):
        self.call("add_to_cart", dish_id="D0001")
        with (
            patch.object(co, "dbfile", self.server.path),
            patch.object(co, "time", Mock()),
            self.identity(),
        ):
            co.time.time.return_value = 10000
            v = co.preview_order()
            self.assertEqual(v.expires_at, 10180)
            co.time.time.return_value = 10180
            with self.assertRaises(ValueError):
                co.place_order(v.confirmation_id)
            v = co.preview_order()
            co.time.time.return_value = v.expires_at - 0.001
            self.assertEqual(co.place_order(v.confirmation_id).order.status, "PLACED")

    def identity(self):
        return patch.object(co, "uid", Mock(get=lambda: self.owner))

    def test_synthetic_thresholds(self):
        self.call("add_to_cart", dish_id="D0001")
        with (
            patch.object(co, "dbfile", self.server.path),
            self.identity(),
            patch.dict(co.dishes["D0001"], price=2000),
        ):
            v = co.preview_order()
            self.assertFalse(v.requires_second_confirmation)
            self.assertTrue(co.place_order(v.confirmation_id).order)
            co.dishes["D0001"]["price"] = 2001
            co.add_to_cart("D0001")
            v = co.preview_order()
            r = co.place_order(v.confirmation_id)
            self.assertIsNone(r.order)
            self.assertTrue(
                bool(r.second_confirmation_id)
                and r.second_confirmation_id != v.confirmation_id
            )
            with self.assertRaises(ValueError):
                co.place_order(v.confirmation_id)
            self.assertEqual(
                co.place_order(r.second_confirmation_id).order.cart.total, 2001
            )

    def test_current_menu_at_preview_and_commit(self):
        self.call("add_to_cart", dish_id="D0001")
        with patch.object(co, "dbfile", self.server.path), self.identity():
            v = co.preview_order()
            with patch.dict(co.dishes["D0001"], price=v.total + 1):
                with self.assertRaises(ValueError):
                    co.place_order(v.confirmation_id)
            for row, changes in [
                (co.restaurants["R001"], dict(is_open=False)),
                (co.dishes["D0001"], dict(veg_type="nonveg")),
            ]:
                with patch.dict(row, changes):
                    with self.assertRaises(ValueError):
                        co.preview_order()
                    with self.assertRaises(ValueError):
                        co.place_order(v.confirmation_id)
            self.assertFalse(self.c.get("/api/orders").json())

    def test_invite_expiry_and_revision(self):
        self.call("add_to_cart", dish_id="D0001")
        invite = self.call("invite")
        guest = self.client()
        self.sql("update invites set expires=0 where u=?", self.owner)
        self.assertEqual(
            guest.post("/api/group", json={"code": invite["code"]}).status_code, 400
        )
        self.assertEqual(self.call("view_cart")["revision"], 1)

    def test_replacement_and_profile_invalidate(self):
        self.call("add_to_cart", dish_id="D0001")
        old = self.call("preview_order")
        quote = self.call("preview_order")

        def invalid(v):
            self.assertGreaterEqual(
                self.c.post(
                    "/api/place_order", json={"confirmation_id": v["confirmation_id"]}
                ).status_code,
                400,
            )

        invalid(old)
        self.call(
            "add_to_cart", dish_id="D1216", mode="replace", replace_dish_id="D0001"
        )
        invalid(quote)
        latest = self.call("preview_order")
        self.c.put("/api/profile", json=profile(diet="jain")).raise_for_status()
        invalid(latest)
        self.assertFalse(self.call("view_cart")["items"])

    def race(self, *calls):
        barrier = Barrier(len(calls), timeout=5)

        def invoke(call):
            barrier.wait()
            return call().status_code

        with ThreadPoolExecutor(len(calls)) as pool:
            return sorted(pool.map(invoke, calls))

    def test_two_sessions_step_and_approval_race(self):
        credentials = dict(
            email="races@example.invalid", password=secrets.token_urlsafe(16)
        )
        self.c.headers["authorization"] = (
            "Bearer "
            + self.c.post(
                "/api/signup", json=dict(**credentials, profile=profile())
            ).json()["token"]
        )
        other = self.client()
        other.headers["authorization"] = (
            "Bearer " + other.post("/api/login", json=credentials).json()["token"]
        )
        self.call("add_to_cart", dish_id="D0001")

        def step(client, n):
            return client.post(
                "/api/add_to_cart",
                json=dict(mode="set", expected_revision=1, dish_id="D0001", quantity=n),
            )

        self.assertEqual(
            self.race(lambda: step(self.c, 2), lambda: step(other, 3)), [200, 400]
        )
        self.assertEqual(self.call("view_cart")["revision"], 2)
        v = self.call("preview_order")

        def yes(c):
            return c.post(
                "/api/place_order", json=dict(confirmation_id=v["confirmation_id"])
            )

        self.assertEqual(self.race(lambda: yes(self.c), lambda: yes(other)), [200, 400])
        self.assertEqual(len(self.c.get("/api/orders").json()), 1)
        self.assertEqual(self.call("view_cart")["revision"], 3)

    def test_group_versus_commit(self):
        self.call("add_to_cart", dish_id="D0001")
        guest = self.client()
        code = self.call("invite")["code"]
        v = self.call("preview_order")
        results = self.race(
            lambda: guest.post("/api/group", json=dict(code=code, dish_id="D0001")),
            lambda: self.c.post(
                "/api/place_order", json={"confirmation_id": v["confirmation_id"]}
            ),
        )
        self.assertEqual(results, [200, 400])
        orders = self.c.get("/api/orders").json()
        self.assertEqual(self.call("view_cart")["total"], 0 if orders else 686)
        if orders:
            self.assertEqual(orders[0]["cart"]["total"], 343)
        self.assertEqual(self.call("view_cart")["revision"], 2)
        self.assertEqual(
            self.c.post(
                "/api/place_order", json={"confirmation_id": v["confirmation_id"]}
            ).status_code,
            400,
        )

    def test_sse_resume_and_terminal(self):
        oid = self.order()
        url = "/api/events/" + oid

        def age(n):
            self.sql("update orders set created=? where id=?", time.time() - n, oid)

        with self.c.stream("GET", url) as response:
            self.assertEqual(response.headers["x-accel-buffering"], "no")
            self.assertEqual(
                json.loads(next(response.iter_lines())[6:])["status"], "PLACED"
            )
        age(16)
        seen = []
        with self.c.stream("GET", url) as response:
            for line in response.iter_lines():
                if not line:
                    continue
                e = json.loads(line[6:])
                self.assertIn("server_time", e)
                seen.append(e["status"])
                if len(seen) < 4:
                    age(16 + len(seen) * 15)
        self.assertEqual(
            seen, ["ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
        )

    def test_cancel_boundary(self):
        first, second = self.order(), self.order()
        with (
            patch.object(co, "dbfile", self.server.path),
            patch.object(co, "time", Mock()),
            self.identity(),
        ):
            for oid, age in ((first, 29.999), (second, 30)):
                start = self.sql("select created from orders where id=?", oid)[0][0]
                co.time.time.return_value = start + age
                if age < 30:
                    self.assertEqual(co.cancel_order(oid).status, "CANCELLED")
                else:
                    with self.assertRaises(ValueError):
                        co.cancel_order(oid)
