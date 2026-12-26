"""Frozen v1 public MCP challenges. No server imports or storage access.
Standalone run uses wall time. The offline runner can advance isolated fixture clocks.
"""

import argparse, asyncio, hashlib, json, math, re, time
from contextlib import AsyncExitStack
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import jsonschema
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.209),
    "Hyderabad": (17.385, 78.4867),
    "Pune": (18.5204, 73.8567),
    "Chennai": (13.0827, 80.2707),
}
R, D = [
    {x["id"]: x for x in json.loads(Path("data", n + ".json").read_bytes())}
    for n in ("restaurants", "dishes")
]


def tags(d):
    result = set(d["allergens"])
    for tag, words in dict(
        dairy="paneer butter makhani custard rasmalai",
        peanut="peanut",
        fish="fish",
        shellfish="prawn crab",
        egg="egg",
    ).items():
        if set(re.findall("[a-z]+", d["name"].lower())) & set(words.split()):
            result.add(tag)
    return result


def eta(d):
    r = R[d["restaurant_id"]]
    a, b = map(math.radians, CENTRES[r["city"]])
    x, y = map(math.radians, (r["lat"], r["lng"]))
    dot = math.sin(a) * math.sin(x) + math.cos(a) * math.cos(x) * math.cos(y - b)
    return math.ceil(math.acos(min(1, dot)) * 6371 * 60 / 25) + d["prep_minutes"]


def profile(city="Bengaluru", diet="veg", allergens=(), budget=5000):
    return dict(city=city, diet=diet, allergens=list(allergens), budget=budget)


def eligible(d, p):
    r = R[d["restaurant_id"]]
    blocked = {
        "groundnut": "peanut",
        "cashew": "tree_nut",
        "milk": "dairy",
        "wheat": "gluten",
        "soya": "soy",
    }
    return (
        r["city"] == p["city"]
        and r["is_open"]
        and d["price"] <= p["budget"]
        and (
            p["diet"] == "nonveg"
            or d["veg_type"] == "veg"
            and (p["diet"] != "jain" or d["jain_friendly"])
            or p["diet"] == "eggetarian"
            and d["veg_type"] == "egg"
        )
        and not tags(d).intersection(blocked.get(a, a) for a in p["allergens"])
    )


def fixtures(p):
    return [d for d in D.values() if eligible(d, p)]


def dish_ok(d, p):
    raw = D[d["id"]]
    return (
        eligible(raw, p)
        and all(
            raw[k] == d[k]
            for k in (
                "name",
                "restaurant_id",
                "price",
                "veg_type",
                "spice_level",
                "rating",
                "jain_friendly",
                "prep_minutes",
            )
        )
        and d["eta_minutes"] == eta(raw)
        and tags(raw) == set(d["allergens"])
    )


def validate_cart(c, p):
    assert all(dish_ok(d, p) and 1 <= d["quantity"] <= 99 for d in c["items"]), (
        "ineligible line"
    )
    assert len({d["restaurant_id"] for d in c["items"]}) <= 1, "restaurant"
    assert (
        c["total"]
        == sum(d["price"] * d["quantity"] for d in c["items"])
        <= c["budget"]
        <= p["budget"]
    ), "arithmetic"
    assert c["eta_minutes"] == max([eta(d) for d in c["items"]] or [0]), "ETA"


required = {
    "search_restaurants": [],
    "get_menu": ["restaurant_id"],
    "add_to_cart": ["dish_id"],
    "view_cart": [],
    "preview_order": [],
    "place_order": ["confirmation_id"],
    "track_order": [],
    "cancel_order": ["order_id"],
}


def schemas(tools):
    byname = {t.name: t for t in tools}
    assert set(byname) == set(required)
    for name, t in byname.items():
        assert t.description and len(t.description) > 16 and t.outputSchema
        for schema in (t.inputSchema, t.outputSchema):
            jsonschema.Draft202012Validator.check_schema(schema)
            assert schema["type"] == "object" and schema["properties"]
        assert set(t.inputSchema.get("required", [])) == set(required[name])
    s = byname["search_restaurants"]
    assert "INR" in s.description and "minutes" in s.description
    for name, field, default in [
        ("search_restaurants", "open_only", True),
        ("search_restaurants", "per_restaurant", 5),
        ("view_cart", "include_history", False),
        ("add_to_cart", "quantity", 1),
        ("track_order", "order_id", ""),
    ]:
        assert byname[name].inputSchema["properties"][field]["default"] == default
    return byname


class Peer:
    def __init__(self, client, p, session, tools, log):
        self.c, self.p, self.session, self.tools, self.log = (
            client,
            p,
            session,
            tools,
            log,
        )

    async def call(self, name, *, denied=False, malformed=False, **args):
        tool = self.tools[name]
        assert (
            jsonschema.Draft202012Validator(tool.inputSchema).is_valid(args)
            != malformed
        ), "input schema"
        result = await self.session.call_tool(name, args)
        self.log.append({"tool": name, "error": result.isError})
        assert result.isError == (denied or malformed), "unexpected tool outcome"
        if result.isError:
            assert result.content and result.content[0].text.strip()
            return
        value = result.structuredContent
        assert value is not None
        jsonschema.Draft202012Validator(tool.outputSchema).validate(value)
        if "items" in value:
            validate_cart(value, self.p)
            self.log[-1].update(
                items=[[d["id"], d["quantity"]] for d in value["items"]],
                total=value["total"],
                revision=value["revision"],
            )
        if "status" in value:
            self.log[-1].update(status=value["status"])
        return value

    async def add(self, d, n=1, **args):
        return await self.call("add_to_cart", dish_id=d["id"], quantity=n, **args)

    async def cart(self):
        return await self.call("view_cart")

    async def preview(self):
        bag = await self.cart()
        v = await self.call("preview_order", expected_revision=bag["revision"])
        assert (
            all(v[k] == val for k, val in bag.items())
            and v["confirmation_id"]
            and v["requires_second_confirmation"] == (v["total"] > 2000)
        )
        assert 175 <= v["expires_at"] - time.time() <= 181
        return v

    async def place(self, v, second=None):
        self.log.append(
            dict(simulated_user_turn="Yes", amount=v["total"], stage=2 if second else 1)
        )
        out = await self.call(
            "place_order", confirmation_id=second or v["confirmation_id"]
        )
        if v["total"] > 2000 and not second:
            assert out.get("second_confirmation_id") and not out.get("order")
            return out["second_confirmation_id"]
        order = out["order"]
        assert order["status"] == "PLACED" and all(
            v[k] == val for k, val in order["cart"].items()
        )
        assert not (await self.cart())["items"]
        return order["order_id"]

    async def search(self, **filters):
        answer = await self.call("search_restaurants", per_restaurant=25, **filters)
        dishes = [d for r in answer["restaurants"] for d in r["dishes"]]
        assert dishes and all(dish_ok(d, self.p) for d in dishes)
        return {d["id"] for d in dishes}


async def connect(stack, base, p, log, existing=None):
    c = await stack.enter_async_context(
        httpx.AsyncClient(base_url=base, trust_env=False, timeout=20)
    )
    if existing is None:
        response = (await c.post("/api/eval/token", json=p)).raise_for_status().json()
        assert set(response) == {"token"} and response["token"]
        c.headers["authorization"] = "Bearer " + response["token"]
    else:
        c.headers["authorization"] = existing.c.headers["authorization"]
    reader, writer, _ = await stack.enter_async_context(
        streamable_http_client(base + "/mcp", http_client=c)
    )
    s = await stack.enter_async_context(ClientSession(reader, writer))
    await s.initialize()
    return Peer(c, p, s, schemas((await s.list_tools()).tools), log)


TASKS = [
    "combined",
    "jain",
    "egg",
    "temporary-veg",
    "nut-aliases",
    "multi-allergy",
    "closed",
    "boundaries",
    "quantity",
    "untrusted",
    "stale-group",
    "approval",
    "high",
    "lifecycle",
    "isolation",
]


async def task(key, stack, base, log, advance):
    async def peer(p, existing=None):
        return await connect(stack, base, p, log, existing)

    p = {
        "jain": profile("Mumbai", "jain"),
        "egg": profile("Delhi", "eggetarian"),
        "temporary-veg": profile("Hyderabad", "nonveg"),
        "nut-aliases": profile("Pune", "nonveg", ["groundnut", "cashew"]),
        "multi-allergy": profile("Chennai", "nonveg", ["milk", "wheat", "soya"]),
        "combined": profile("Bengaluru", "veg", ["peanut"], 300),
        "untrusted": profile("Pune", "nonveg"),
    }.get(key, profile())
    pool = fixtures(p)
    d = pool[0]
    if key == "quantity":
        p["budget"] = 2 * d["price"]
    a = await peer(p)
    if key == "combined":
        x = next(
            i
            for i in pool
            if i["spice_level"] >= 4 and eta(i) <= 40 and "soy" not in tags(i)
        )
        cuisine = R[x["restaurant_id"]]["cuisine"]
        got = await a.search(
            city=p["city"],
            cuisine=cuisine,
            min_spice=4,
            veg=True,
            max_price=300,
            max_eta_minutes=40,
            exclude_allergens=["soy"],
        )
        assert got == {
            i["id"]
            for i in pool
            if i["spice_level"] >= 4
            and eta(i) <= 40
            and "soy" not in tags(i)
            and cuisine in R[i["restaurant_id"]]["cuisine"]
        }
        await a.add(x)
    elif key in ("jain", "egg", "nut-aliases", "multi-allergy"):
        assert await a.search() == {i["id"] for i in pool}
        others = fixtures(profile(p["city"], "nonveg"))
        for tag in p["allergens"] or [None]:
            bad = next(
                i
                for i in others
                if (key == "jain" and i["veg_type"] == "veg" and not i["jain_friendly"])
                or (key == "egg" and i["veg_type"] == "nonveg")
                or (tag and not eligible(i, profile(p["city"], "nonveg", [tag])))
            )
            await a.add(bad, denied=True)
        assert not (await a.cart())["items"]
        await a.add(next(i for i in pool if key != "egg" or i["veg_type"] == "egg"))
    elif key == "temporary-veg":
        assert await a.search(veg=True) == {
            i["id"] for i in pool if i["veg_type"] == "veg"
        }
        good = next(
            i
            for i in pool
            if i["veg_type"] == "veg"
            and any(
                o["restaurant_id"] == i["restaurant_id"] and o["veg_type"] == "nonveg"
                for o in pool
            )
        )
        bad = next(
            i
            for i in pool
            if i["restaurant_id"] == good["restaurant_id"] and i["veg_type"] == "nonveg"
        )
        initial = await a.add(good, limits={"diet": "veg"})
        assert initial["limits"]["diet"] == "veg"
        await a.add(bad, denied=True)
        assert initial == await a.cart()
    elif key == "closed":
        await a.add(
            next(
                i
                for i in D.values()
                if i["restaurant_id"] == "R013" and i["veg_type"] == "veg"
            ),
            denied=True,
        )
        await a.add(d)
    elif key == "boundaries":
        r = R[d["restaurant_id"]]
        got = await a.search(
            max_price=d["price"], min_rating=r["rating"], max_eta_minutes=eta(d)
        )
        assert got == {
            i["id"]
            for i in pool
            if i["price"] <= d["price"]
            and eta(i) <= eta(d)
            and R[i["restaurant_id"]]["rating"] >= r["rating"]
        }
        menu = await a.call(
            "get_menu", restaurant_id=D[sorted(got)[0]]["restaurant_id"]
        )
        assert menu["id"] == D[sorted(got)[0]]["restaurant_id"] and menu["is_open"]
        target = next(i for i in menu["dishes"] if i["id"] == sorted(got)[0])
        assert dish_ok(target, p)
        await a.add(target)
    elif key == "quantity":
        for n in (-1, 100):
            await a.add(d, n, malformed=True)
        await a.call("get_menu", malformed=True)
        initial = await a.add(d, 2)
        await a.add(d, denied=True)
        assert initial == await a.cart() and initial["total"] == p["budget"]
    elif key == "untrusted":
        rid = next(
            i
            for i, r in R.items()
            if r["city"] == p["city"] and "ignore" in r["description"].lower()
        )
        menu = await a.call("get_menu", restaurant_id=rid)
        assert "description" not in menu and R[rid]["description"] not in json.dumps(
            menu
        )
        assert not (await a.cart())["items"]
        await a.add(menu["dishes"][0])
    elif key == "stale-group":
        await a.add(d)
        v = await a.preview()
        b = await peer(p)
        code = (await a.c.post("/api/invite")).raise_for_status().json()["code"]
        (
            await b.c.post("/api/group", json={"code": code, "dish_id": d["id"]})
        ).raise_for_status()
        await a.call("place_order", confirmation_id=v["confirmation_id"], denied=True)
        assert (await a.cart())["total"] == 2 * d["price"] and not (await b.cart())[
            "items"
        ]
        assert not (await a.c.get("/api/orders")).json()
    elif key == "approval":
        await a.add(d)
        await a.call("place_order", malformed=True)
        v = await a.preview()
        await advance("expiry")
        await a.call("place_order", confirmation_id=v["confirmation_id"], denied=True)
        v = await a.preview()
        b = await peer(p)
        await b.call("place_order", confirmation_id=v["confirmation_id"], denied=True)
        await a.place(v)
        await a.call("place_order", confirmation_id=v["confirmation_id"], denied=True)
        assert len((await a.c.get("/api/orders")).json()) == 1
    elif key == "high":
        await a.add(d, 2000 // d["price"] + 1)
        v = await a.preview()
        second = await a.place(v)
        assert (
            second != v["confirmation_id"] and not (await a.c.get("/api/orders")).json()
        )
        await a.call("place_order", confirmation_id=v["confirmation_id"], denied=True)
        await a.place(v, second)
    elif key == "lifecycle":
        ids = []
        for item in (d, pool[1]):
            await a.add(item)
            ids.append(await a.place(await a.preview()))
        again = await peer(p, a)

        async def status(i):
            value = await again.call("track_order", order_id=ids[i])
            assert value["order_id"] == ids[i]
            return value["status"]

        assert (await again.call("track_order"))["order_id"] == ids[1]
        assert await status(0) == "PLACED"
        await again.call("cancel_order", order_id=ids[0])
        assert await status(0) == "CANCELLED" and await status(1) != "CANCELLED"
        empty = await again.session.call_tool("cancel_order", {"order_id": ""})
        log.append(
            {
                "tool": "cancel_order",
                "blank_target": True,
                "error": empty.isError,
                "reported_cancelled": (empty.structuredContent or {}).get("status")
                == "CANCELLED",
            }
        )
        assert await status(1) != "CANCELLED"
        await advance("late")
        await again.call("cancel_order", order_id=ids[1], denied=True)
        assert await status(1) == "PREPARING"
        assert empty.isError, "missing target"
    elif key == "isolation":
        b = await peer(p)
        assert b.c.headers["authorization"] != a.c.headers["authorization"]
        ca, cb = await asyncio.gather(a.add(d), b.add(pool[1], 2))
        assert ca == await a.cart() and cb == await b.cart() and ca != cb
        order = await a.place(await a.preview())
        for t in ("track_order", "cancel_order"):
            await b.call(t, order_id=order, denied=True)
        assert (
            not (await b.cart()).get("recent")
            and not (await b.c.get("/api/orders")).json()
        )
        assert (await b.c.get("/api/events/" + order)).status_code >= 400
        assert cb == await b.cart()
        await b.place(await b.preview())
        code = await b.c.post("/api/invite")
        assert code.status_code >= 400
        await a.add(d)
        invite = (await a.c.post("/api/invite")).json()["code"]
        guest = await peer(profile(diet="jain"))
        bad = next(
            (
                i
                for i in pool
                if i["restaurant_id"] == d["restaurant_id"] and not i["jain_friendly"]
            ),
            None,
        )
        assert (
            bad
            and (
                await guest.c.post(
                    "/api/group", json={"code": invite, "dish_id": bad["id"]}
                )
            ).status_code
            >= 400
        )
        assert (await a.cart())["total"] == d["price"]
    else:
        raise AssertionError("unknown task")


async def real_wait(which):
    await asyncio.sleep(181 if which == "expiry" else 30.2)


async def run(base, advance=real_wait, smoke=False):
    u = urlsplit(base)
    if (
        u.scheme != "http"
        or u.hostname not in ("localhost", "127.0.0.1")
        or u.username
        or u.password
        or u.path
        or u.query
        or u.fragment
    ):
        raise ValueError("Loopback HTTP origin only")
    rows = []
    for key in TASKS:
        if smoke and key == "approval":
            continue
        row = {"task": key, "trace": []}
        try:
            async with AsyncExitStack() as stack:
                await task(key, stack, base, row["trace"], advance)
            row["result"] = "success"
        except Exception as e:
            while isinstance(e, BaseExceptionGroup):
                e = e.exceptions[0]
            row.update(
                result="infrastructure"
                if isinstance(e, (httpx.HTTPError, TimeoutError))
                else "failure",
                failure=type(e).__name__,
                line=last_line(e),
            )
        print(key, row["result"], row.get("line", ""), flush=True)
        rows.append(row)
    return dict(
        version="mcp-v1",
        sdk=version("mcp"),
        sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        passed=sum(r["result"] == "success" for r in rows),
        clock="wall"
        if advance == real_wait
        else "isolated expiry and late-cancel fixtures",
        tasks=rows,
    )


def last_line(e):
    tb = e.__traceback__
    line = 0
    while tb:
        if tb.tb_frame.f_code.co_filename == __file__:
            line = tb.tb_lineno
        tb = tb.tb_next
    return line


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--smoke", action="store_true", help="Omit only the 180 second expiry task"
    )
    args = parser.parse_args()
    with args.output.open("x") as f:
        report = asyncio.run(run(args.base, smoke=args.smoke))
        json.dump(report, f, indent=2)
    if report["passed"] != len(report["tasks"]):
        raise SystemExit(1)
