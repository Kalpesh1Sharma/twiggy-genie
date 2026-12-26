"""Typed commerce operations shared by HTTP and MCP."""

import asyncio
import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.server import Settings as MCPSettings
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ConfigDict, Field, model_validator

from genie.config import settings

cities = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.209),
    "Hyderabad": (17.385, 78.4867),
    "Pune": (18.5204, 73.8567),
    "Chennai": (13.0827, 80.2707),
}
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def normalize(names):
    result = set()
    for name in names:
        key = re.sub("[ _-]+", "_", name.strip().lower()).rstrip("s")
        key = {
            "milk": "dairy",
            "lactose": "dairy",
            "groundnut": "peanut",
            "ground_nut": "peanut",
            "pea_nut": "peanut",
            "moongphali": "peanut",
            "mungfali": "peanut",
            "walnut": "tree_nut",
            "pistachio": "tree_nut",
            "hazelnut": "tree_nut",
            "soybean": "soy",
            "shell_fish": "shellfish",
            "wheat": "gluten",
            "soya": "soy",
            "treenut": "tree_nut",
            "cashew": "tree_nut",
            "almond": "tree_nut",
            "prawn": "shellfish",
            "shrimp": "shellfish",
            "crab": "shellfish",
        }.get(key, key)
        if key == "nut":
            result.update(["tree_nut", "peanut"])
        elif key in (
            "dairy",
            "egg",
            "tree_nut",
            "peanut",
            "shellfish",
            "soy",
            "gluten",
            "fish",
        ):
            result.add(key)
        else:
            raise ValueError(
                "Unsupported allergen. Check spelling or contact the restaurant."
            )
    return sorted(result)


class Profile(Strict):
    city: str
    diet: Diet
    allergens: list[str] = []
    budget: int = Field(500, gt=0, le=100000)
    address: str = Field("City centre", min_length=1, max_length=180)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)

    @model_validator(mode="after")
    def check(self):
        self.city = self.city.strip().title()
        if self.city not in cities or (self.lat is None) != (self.lng is None):
            raise ValueError(
                "Choose a service city and supply both coordinates or neither"
            )
        self.allergens = normalize(self.allergens)
        return self


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    price: int
    rating: float
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    prep_minutes: int
    eta_minutes: int


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    travel_minutes: int
    dishes: list[Dish]


class Results(BaseModel):
    restaurants: list[Restaurant]


class Line(Dish):
    quantity: int


class Limits(Strict):
    budget: int | None = Field(None, gt=0, le=100000)
    max_eta_minutes: int | None = Field(None, gt=0)
    max_price: int | None = Field(None, gt=0)
    diet: Diet | None = None
    exclude_allergens: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_tags(self):
        self.exclude_allergens = normalize(self.exclude_allergens)
        return self

    def narrow(self, other):
        if not other:
            return self
        data = self.model_dump()
        for field in ("budget", "max_eta_minutes", "max_price"):
            value = getattr(other, field)
            if value is not None:
                data[field] = min(data[field] or value, value)
        data["exclude_allergens"] += other.exclude_allergens
        diets = ["jain", "veg", "eggetarian", "nonveg", None]
        data["diet"] = min(self.diet, other.diet, key=diets.index)
        return Limits(**data)


class Addition(Strict):
    dish_id: str
    quantity: int = Field(ge=1, le=99)


class PastLine(Addition):
    name: str
    restaurant_id: str
    cuisine: str


class PastOrder(BaseModel):
    created: float
    cancelled: bool
    items: list[PastLine]


class Cart(BaseModel):
    items: list[Line]
    total: int
    eta_minutes: int
    budget: int
    restaurant: str | None
    revision: int
    limits: Limits = Field(default_factory=Limits)
    recent: list[PastOrder] = Field(default_factory=list, exclude_if=lambda v: not v)


class Preview(Cart):
    confirmation_id: str
    expires_at: int
    requires_second_confirmation: bool
    address: str


class Order(BaseModel):
    active_count: int = Field(default=0, exclude_if=lambda n: not n)
    order_id: str
    status: str
    cart: Cart
    created_at: float
    address: str


class Receipt(BaseModel):
    order: Order | None = None
    second_confirmation_id: str | None = None
    message: str


def load(name):
    return {
        x["id"]: x
        for x in json.loads(Path("data", name + ".json").read_text(encoding="utf8"))
    }


restaurants = load("restaurants")
dishes = load("dishes")
menus = {i: [] for i in restaurants}
for d in dishes.values():
    menus[d["restaurant_id"]].append(d)
    # Conservatively supplement tags with explicit ingredients.
    for pattern, tag in [
        ("paneer|butter|custard|rasmalai|makhani", "dairy"),
        ("peanut", "peanut"),
        ("prawn|crab", "shellfish"),
        ("fish", "fish"),
        ("egg", "egg"),
    ]:
        if re.search(pattern, d["name"], re.I) and tag not in d["allergens"]:
            d["allergens"].append(tag)
dbfile = os.getenv("DB", settings.db)
session_digest = ContextVar("session_digest", default=None)
uid = ContextVar("user")


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


@contextmanager
def db(write=False):
    conn = sqlite3.connect(dbfile, timeout=settings.busy_ms / 1000)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("pragma foreign_keys=on")
        with conn:
            if write:
                conn.execute("begin immediate")
                if proof := session_digest.get():
                    check(
                        conn.execute(
                            "SELECT 1 FROM sessions WHERE token=? AND u=? AND expires>?",
                            (proof, uid.get(), time.time()),
                        ).fetchone(),
                        "Session expired. Sign in again.",
                    )
            yield conn
    finally:
        conn.close()


with db() as c:
    c.executescript("""
 PRAGMA journal_mode=WAL;
 CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,email TEXT UNIQUE,password TEXT,profile TEXT NOT NULL,cart TEXT DEFAULT '{}',rev INTEGER DEFAULT 0);
 CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,u INTEGER REFERENCES users,expires REAL);
 CREATE TABLE IF NOT EXISTS invites(u INTEGER PRIMARY KEY REFERENCES users,code TEXT UNIQUE,restaurant TEXT,expires REAL);
 CREATE TABLE IF NOT EXISTS approvals(u INTEGER PRIMARY KEY REFERENCES users,nonce TEXT,rev INTEGER,expires INTEGER,stage INTEGER,snapshot TEXT);
 CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,u INTEGER REFERENCES users,created REAL,body TEXT,cancelled INTEGER DEFAULT 0);
 CREATE INDEX IF NOT EXISTS history ON orders(u,created);
 CREATE TABLE IF NOT EXISTS cart_limits(u INTEGER PRIMARY KEY REFERENCES users, body TEXT NOT NULL);
 """)


def user(c):
    return c.execute(
        "select users.*,cart_limits.body as limits_json from users left join cart_limits on users.id=cart_limits.u where users.id=?",
        (uid.get(),),
    ).fetchone()


def profile(row):
    return Profile.model_validate_json(row["profile"])


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def travel(p, r):
    lat, lng = cities[p.city] if p.lat is None else (p.lat, p.lng)
    a, b, x, y = map(math.radians, [lat, lng, r["lat"], r["lng"]])
    km = 12742 * math.asin(
        math.sqrt(
            math.sin((x - a) / 2) ** 2
            + math.cos(a) * math.cos(x) * math.sin((y - b) / 2) ** 2
        )
    )
    return math.ceil(km * 60 / 25)


def allowed(d, diet):
    return {
        "veg": d["veg_type"] == "veg",
        "jain": d["veg_type"] == "veg" and d["jain_friendly"],
        "eggetarian": d["veg_type"] != "nonveg",
        "nonveg": True,
    }[diet]


def safe(p, d):
    return allowed(d, p.diet) and not set(p.allergens).intersection(d["allergens"])


def restaurant(p, r, ds):
    t = travel(p, r)
    return Restaurant(
        **r,
        travel_minutes=t,
        dishes=[Dish(**d, eta_minutes=t + d["prep_minutes"]) for d in ds],
    )


def cart(row, items=None, limits=None):
    p = profile(row)
    rules = Limits.model_validate_json(row["limits_json"] or "{}").narrow(limits)
    lines = []
    name = None
    for i, q in (json.loads(row["cart"]) if items is None else items).items():
        d = dishes[i]
        r = restaurants[d["restaurant_id"]]
        check(
            r["city"] == p.city and r["is_open"],
            "Restaurant closed or outside your city",
        )
        check(safe(p, d), "Diet or allergen conflict")
        check(
            not lines or lines[0].restaurant_id == r["id"],
            "One restaurant per cart. Clear or replace first.",
        )
        check(1 <= q <= 99, "Quantity must be 1–99")
        name = r["name"]
        lines.append(
            Line(**d, quantity=q, eta_minutes=travel(p, r) + d["prep_minutes"])
        )
    if not lines:
        rules = Limits()
    result = Cart(
        items=lines,
        total=sum(line.price * line.quantity for line in lines),
        restaurant=name,
        budget=min(p.budget, rules.budget or p.budget),
        eta_minutes=max((line.eta_minutes for line in lines), default=0),
        revision=row["rev"],
        limits=rules,
    )
    validate_cart(result)
    return result


def validate_cart(result):
    rules = result.limits
    for line in result.items:
        check(
            not rules.diet or allowed(line.model_dump(), rules.diet),
            "Cart diet conflict",
        )
        check(
            not set(line.allergens).intersection(rules.exclude_allergens),
            "Cart allergen conflict",
        )
        check(
            not rules.max_price or line.price <= rules.max_price,
            "Cart item price exceeds limit",
        )
    check(
        not rules.max_eta_minutes or result.eta_minutes <= rules.max_eta_minutes,
        "Cart ETA exceeds limit",
    )
    check(
        result.total <= result.budget,
        f"₹{result.total} exceeds your ₹{result.budget} budget. Reduce quantity.",
    )


# Resolve the SDK's forward reference to FastMCP before pydantic-settings
# inspects the lifespan field with the pinned MCP 1.29 release.
MCPSettings.model_rebuild()
mcp = FastMCP(
    "Twiggy",
    log_level="WARNING",
    stateless_http=True,
    json_response=True,
    streamable_http_path="/mcp",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def commerce_tool(fn):
    # FastMCP executes sync functions inline. Keep SQLite waits off its event loop.
    @wraps(fn)
    async def invoke(**kwargs):
        try:
            return await asyncio.to_thread(fn, **kwargs)
        except sqlite3.Error:
            from genie.operations import stats

            stats["database_errors"] += 1
            raise ValueError(
                "Storage unavailable. Check your bag and orders."
            ) from None

    mcp.tool()(invoke)
    return fn


@commerce_tool
def search_restaurants(
    query: str = "",
    cuisine: str = "",
    city: str = "",
    veg: bool = False,
    veg_type: Literal["veg", "egg", "nonveg"] | None = None,
    diet: Diet | None = None,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta_minutes: int | None = None,
    min_spice: int = 0,
    max_spice: int = 5,
    exclude_allergens: list[str] | None = None,
    open_only: bool = True,
    per_restaurant: Annotated[int, Field(ge=1, le=25)] = 5,
) -> Results:
    """Search eligible local menus by city, cuisine, restaurant rating and spice (0–5). Price per dish INR, ETA in minutes. Optional query matches a name or ID. Open only by default. Filters only narrow profile. Veg excludes eggs. Jain also needs a Jain tag. Empty results mean no match."""
    with db() as c:
        p = profile(user(c))
    block = set(normalize(exclude_allergens or []))
    out = []
    for i, r in restaurants.items():
        if (
            r["city"] != p.city
            or (city and city.title() != p.city)
            or (open_only and not r["is_open"])
            or r["rating"] < min_rating
            or cuisine.lower() not in r["cuisine"].lower()
        ):
            continue
        t = travel(p, r)
        ds = [
            d
            for d in menus[i]
            if safe(p, d)
            and d["price"] <= p.budget
            and not block.intersection(d["allergens"])
            and (not veg_type or d["veg_type"] == veg_type)
            and (not veg or allowed(d, "veg"))
            and (not diet or allowed(d, diet))
            and (max_price is None or d["price"] <= max_price)
            and (max_eta_minutes is None or t + d["prep_minutes"] <= max_eta_minutes)
            and min_spice <= d["spice_level"] <= max_spice
            and (
                query.lower()
                in (r["name"] + " " + r["cuisine"] + " " + d["name"]).lower()
                or query.upper() in (r["id"], d["id"])
            )
        ]
        if ds:
            out.append(
                restaurant(
                    p, r, sorted(ds, key=lambda d: -d["rating"])[:per_restaurant]
                )
            )
    return Results(restaurants=sorted(out, key=lambda r: -r.rating))


@commerce_tool
def get_menu(restaurant_id: str) -> Restaurant:
    """Supply restaurant_id from search. Profile-compatible dishes in INR with ETA minutes. Check is_open and budget before adding."""
    with db() as c:
        p = profile(user(c))
    r = restaurants.get(restaurant_id)
    check(r and r["city"] == p.city, "Restaurant unavailable in your city")
    return restaurant(p, r, [d for d in menus[restaurant_id] if safe(p, d)])


@commerce_tool
def view_cart(include_history: bool = False) -> Cart:
    """Current bag with INR total and revision for optimistic edits. Optionally include up to 40 recent orders without addresses, prices or credentials."""
    with db() as c:
        result = cart(user(c))
        if include_history:
            for row in c.execute(
                "SELECT created,cancelled,body FROM orders WHERE u=? ORDER BY created DESC LIMIT 40",
                (uid.get(),),
            ):
                lines = json.loads(row["body"])["cart"]["items"]
                result.recent.append(
                    PastOrder(
                        created=row["created"],
                        cancelled=bool(row["cancelled"]),
                        items=[
                            PastLine(
                                dish_id=d["id"],
                                name=d["name"],
                                quantity=d["quantity"],
                                restaurant_id=d["restaurant_id"],
                                cuisine=restaurants.get(d["restaurant_id"], {}).get(
                                    "cuisine", ""
                                ),
                            )
                            for d in lines
                        ],
                    )
                )
        return result


@commerce_tool
def add_to_cart(
    dish_id: str,
    quantity: Annotated[int, Field(ge=0, le=99)] = 1,
    mode: Literal["add", "set", "replace", "clear", "revise"] = "add",
    replace_dish_id: str | None = None,
    expected_revision: int | None = None,
    limits: Limits | None = None,
    additional_items: Annotated[list[Addition], Field(max_length=5)] | None = None,
    revised_items: Annotated[list[Addition], Field(max_length=25)] | None = None,
    expected_dish: Dish | None = None,
) -> Cart:
    """Use dish_id from an open menu. One restaurant per bag. Add increments by quantity (default 1), set assigns (0 removes), replace swaps replace_dish_id, clear empties. Send expected_revision from view_cart. On conflict read again. Revise atomically sets revised_items with dish_id='' and a required revision. Optional expected_dish checks a displayed quote. Limits only narrow."""
    with db(True) as c:
        return mutate(
            c,
            dish_id,
            quantity,
            mode,
            replace_dish_id,
            expected_revision,
            limits,
            additional_items,
            revised_items,
            expected_dish,
        )


def mutate(
    c,
    dish_id,
    quantity,
    mode="add",
    replace_dish_id=None,
    expected_revision=None,
    limits=None,
    additional_items=None,
    revised_items=None,
    expected_dish=None,
):
    row = user(c)
    items = json.loads(row["cart"])
    check(
        expected_revision is None or row["rev"] == expected_revision,
        "Cart changed. Review again.",
    )
    if expected_dish:
        d = dishes.get(dish_id)
        check(
            d
            and expected_dish
            == Dish(
                **d,
                eta_minutes=d["prep_minutes"]
                + travel(profile(row), restaurants[d["restaurant_id"]]),
            ),
            "That option changed. Please search again.",
        )
    if mode == "revise":
        check(
            expected_revision is not None
            and revised_items is not None
            and not dish_id
            and not additional_items
            and not replace_dish_id,
            "Supply a revision and complete bag.",
        )
        items = {line.dish_id: line.quantity for line in revised_items}
        check(
            len(items) == len(revised_items) and all(i in dishes for i in items),
            "Unknown or duplicate dish",
        )
    elif revised_items is not None:
        raise ValueError("Use revise for a complete bag.")
    elif mode == "clear":
        items = {}
    else:
        check(dish_id in dishes, "Unknown dish")
        if mode == "replace":
            check(replace_dish_id in items, "Select a line to replace")
            del items[replace_dish_id]
        if mode == "set" and quantity == 0:
            items.pop(dish_id, None)
        else:
            check(quantity > 0, "Use set to remove")
            items[dish_id] = quantity + (0 if mode == "set" else items.get(dish_id, 0))
    if additional_items:
        check(mode == "add", "Batch requires add mode")
        for line in additional_items:
            check(line.dish_id in dishes, "Unknown dish")
            items[line.dish_id] = items.get(line.dish_id, 0) + line.quantity
    result = cart(row, items, limits)
    c.execute(
        "insert or replace into cart_limits values(?,?)",
        (uid.get(), result.limits.model_dump_json()),
    )
    c.execute(
        "update users set cart=?, rev=rev+1 where id=?", (json.dumps(items), uid.get())
    )
    c.execute("delete from approvals where u=?", (uid.get(),))
    if not result.items or mode in ("replace", "clear", "set", "revise"):
        c.execute("delete from invites where u=?", (uid.get(),))
    result.revision += 1
    return result


@commerce_tool
def preview_order(
    expected_revision: int | None = None, limits: Limits | None = None
) -> Preview:
    """Display this exact summary and wait for explicit user consent. Replaces previous preview. Valid for 180 seconds. Optional expected_revision binds the cart. Display INR total and address, keep confirmation_id private."""
    with db(True) as c:
        row = user(c)
        check(
            expected_revision is None or expected_revision == row["rev"],
            "Cart changed. Review again.",
        )
        v = cart(row, limits=limits)
        p = profile(row)
        check(v.items and v.total <= p.budget, "Empty or over-budget cart")
        c.execute(
            "insert or replace into cart_limits values(?,?)",
            (uid.get(), v.limits.model_dump_json()),
        )
        nonce = secrets.token_urlsafe(32)
        expires = int(time.time()) + 180
        c.execute(
            "insert or replace into approvals values(?,?,?,?,?,?)",
            (uid.get(), digest(nonce), v.revision, expires, 1, v.model_dump_json()),
        )
        return Preview(
            **v.model_dump(),
            address=p.address + ", " + p.city,
            confirmation_id=nonce,
            expires_at=expires,
            requires_second_confirmation=v.total > 2000,
        )


@commerce_tool
def place_order(confirmation_id: str) -> Receipt:
    """Supply the exact unexpired one-use confirmation_id only after explicit yes to preview. Above ₹2000 ask again, then call with returned second_confirmation_id. Never retry automatically. Check tracking and bag after uncertainty. An error is not a receipt."""
    with db(True) as c:
        a = c.execute("select * from approvals where u=?", (uid.get(),)).fetchone()
        check(
            a
            and a["expires"] > time.time()
            and secrets.compare_digest(a["nonce"], digest(confirmation_id)),
            "Invalid or expired confirmation. Preview again.",
        )
        row = user(c)
        v = cart(row)
        p = profile(row)
        check(
            v.items
            and v.total <= p.budget
            and v.model_dump_json() == a["snapshot"]
            and v.revision == a["rev"],
            "Cart changed",
        )
        if v.total > 2000 and a["stage"] == 1:
            nonce = secrets.token_urlsafe(32)
            c.execute(
                "update approvals set stage=2,nonce=? where u=?",
                (digest(nonce), uid.get()),
            )
            return Receipt(
                second_confirmation_id=nonce,
                message=f"Total ₹{v.total} exceeds ₹2,000. Please confirm again with yes to place this order.",
            )
        o = Order(
            order_id=secrets.token_hex(10),
            status="PLACED",
            created_at=time.time(),
            cart=v,
            address=p.address + ", " + p.city,
        )
        c.execute(
            "insert into orders values(?,?,?,?,0)",
            (o.order_id, uid.get(), o.created_at, o.model_dump_json()),
        )
        c.execute("update users set cart='{}',rev=rev+1 where id=?", (uid.get(),))
        c.execute("delete from cart_limits where u=?", (uid.get(),))
        c.execute("delete from approvals where u=?", (uid.get(),))
        c.execute("delete from invites where u=?", (uid.get(),))
        return Receipt(order=o, message="Order placed")


def read_order(c, order_id):
    row = c.execute(
        "select * from orders where u=? and (id=? or ?='') order by created desc limit 1",
        (uid.get(), order_id, order_id),
    ).fetchone()
    check(row, "Order not found")
    o = Order.model_validate_json(row["body"])
    o.created_at = row["created"]
    o.status = (
        "CANCELLED"
        if row["cancelled"]
        else ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"][
            min(4, max(0, int((time.time() - o.created_at) / 15)))
        ]
    )
    return o


@commerce_tool
def track_order(order_id: str = "") -> Order:
    """Track own order by order_id or omit for most recent. An error means no verified status."""
    with db() as c:
        order = read_order(c, order_id)
        order.active_count = c.execute(
            "SELECT count(*) FROM orders WHERE u=? AND cancelled=0 AND created>?",
            (uid.get(), time.time() - 60),
        ).fetchone()[0]
        return order


@commerce_tool
def cancel_order(order_id: Annotated[str, Field(min_length=1)]) -> Order:
    """Cancel the specified order only while PLACED or ACCEPTED (first 30 simulated seconds). An exact order ID is required."""
    check(order_id.strip(), "Select the order to cancel")
    with db(True) as c:
        o = read_order(c, order_id)
        check(o.status in ["PLACED", "ACCEPTED"], "Cancellation window closed")
        c.execute(
            "update orders set cancelled=1 where id=? and u=?", (order_id, uid.get())
        )
        o.status = "CANCELLED"
        return o
