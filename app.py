import asyncio
import hashlib
import json
import logging
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager, suppress
from inspect import Parameter, signature
from threading import BoundedSemaphore

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, create_model

import commerce as co
from agent import chat
from commerce import Profile, Strict, db, digest, uid
from genie import maintenance, memory, operations, ranking
from genie.config import settings
from planner import router

limits = operations.Buckets(settings)


def sweep():
    with db(True) as c:
        return maintenance.clean(c, apply=True)


async def monitor():
    elapsed = 0
    while True:
        await asyncio.sleep(60)
        elapsed += 1
        if settings.production and elapsed % 5 == 0:
            from genie.storage import capacity
            from pathlib import Path

            try:
                await asyncio.to_thread(capacity, Path(settings.db).parent)
            except OSError:
                logging.getLogger("uvicorn.error").warning(
                    "Cannot measure state capacity"
                )
        if settings.cleanup_minutes and elapsed >= settings.cleanup_minutes:
            elapsed = 0
            try:
                await asyncio.to_thread(sweep)
            except sqlite3.Error:
                operations.stats["database_errors"] += 1
        if settings.diagnostics:
            logging.getLogger("uvicorn.error").info(
                json.dumps(
                    dict(stats=dict(operations.stats), planner=router.diagnostics())
                )
            )


@asynccontextmanager
async def lifespan(app):
    memory.initialize()
    with db(True) as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS display_names(u INTEGER PRIMARY KEY REFERENCES users, name TEXT NOT NULL)"
        )
        maintenance.initialize(c)
    router.budget = operations.Budget(settings, co, limits)
    logger = logging.getLogger("uvicorn.error")
    if not router.names():
        logger.info(
            "Genie is running without cloud models. Deterministic safe mode or clarification policy active."
        )
    if router.cfg.debug:
        logger.info("Planner health %s", router.diagnostics())
    async with co.mcp.session_manager.run():
        app.state.ready = True
        task = asyncio.create_task(monitor())
        try:
            yield
        finally:
            app.state.ready = False
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


remote = co.mcp.streamable_http_app()
app = FastAPI(
    lifespan=lifespan, openapi_url=None if settings.production else "/openapi.json"
)


def throttle(work, key):
    if delay := limits.take(work, key):
        operations.stats["limited_" + work] += 1
        return JSONResponse(
            {"detail": "Too many requests. Please wait a moment."},
            429,
            headers={"Retry-After": str(delay)},
        )


@app.get("/health/live")
def live():
    return {"live": True}


@app.get("/health/ready")
def ready():
    try:
        if (
            getattr(app.state, "ready", False)
            and len(co.dishes) == 3000
            and co.restaurants
        ):
            with db() as c:
                for table in (
                    "users",
                    "sessions",
                    "invites",
                    "orders",
                    "cart_limits",
                    "approvals",
                    "conversations",
                    "food_preferences",
                    "activity",
                    "allowances",
                    "display_names",
                ):
                    c.execute(f"SELECT 1 FROM {table} LIMIT 1")
            return {"ready": True}
    except sqlite3.Error:
        operations.stats["database_errors"] += 1
    return JSONResponse({"ready": False}, 503)


def authenticated(token):
    with db() as c:
        now = time.time()
        row = c.execute(
            "SELECT sessions.u,activity.seen FROM sessions LEFT JOIN activity USING(u) WHERE token=? AND expires>?",
            (digest(token), now),
        ).fetchone()
        if row and row["seen"] is not None and row["seen"] < now - 3600:
            c.execute(
                "UPDATE activity SET seen=? WHERE u=? AND seen<?",
                (now, row["u"], now - 3600),
            )
        return row


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    authority = request.headers.get("host", "")
    if (
        len(request.headers.getlist("host")) != 1
        or len(request.headers.getlist("origin")) > 1
    ):
        return JSONResponse({"detail": "Ambiguous request headers"}, 400)
    if authority.split(":")[0] == "healthcheck.railway.app":
        if (
            not settings.railway
            or request.method != "GET"
            or path not in ("/health/live", "/health/ready")
        ):
            return JSONResponse({"detail": "Invalid health target"}, 400)
    # Railway terminates TLS. Do not use a forwarding header for identity or origin.
    external = settings.railway and authority.split(":")[0] not in (
        "localhost",
        "127.0.0.1",
        "healthcheck.railway.app",
    )
    if external and authority not in (
        settings.public_host,
        settings.public_host + ":443",
    ):
        return JSONResponse({"detail": "Invalid host"}, 400)
    expected_origin = (
        "https://" + settings.public_host
        if external
        else f"{request.url.scheme}://{authority}"
    )
    if (
        (request.method not in {"GET", "HEAD", "OPTIONS"} or path.startswith("/mcp"))
        and "origin" in request.headers
        and request.headers["origin"] != expected_origin
    ):
        return JSONResponse({"detail": "Origin denied"}, 403)
    offline = request.headers.get("x-twiggy-offline-only") == "1"
    if (
        offline
        and path in ("/api/chat", "/health/ready")
        and settings.cloud_enabled
        and settings.provider != "deterministic"
    ):
        return JSONResponse({"detail": "Offline verification unavailable"}, 409)
    ip = request.client.host if request.client else "unknown"
    workload = {
        "/api/eval/token": "token",
        "/api/signup": "signup",
        "/api/login": "login",
    }.get(path)
    if request.method == "POST" and workload and (blocked := throttle(workload, ip)):
        return blocked
    if (
        path.startswith("/mcp")
        or path.startswith("/api/")
        and path not in ["/api/eval/token", "/api/signup", "/api/login"]
    ):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        row = await asyncio.to_thread(authenticated, token)
        if not row or not request.headers.get("authorization", "").startswith(
            "Bearer "
        ):
            if path.startswith("/mcp") and (blocked := throttle("mcp", ip)):
                return blocked
            return JSONResponse(
                {"detail": "Sign in again"}, 401, headers={"WWW-Authenticate": "Bearer"}
            )
        uid.set(row["u"])
        request.state.token = token
        co.session_digest.set(digest(token))
        if path.startswith("/mcp") and (blocked := throttle("mcp", uid.get())):
            return blocked
        op = (
            request.scope.get("twiggy.tool")
            if path.startswith("/mcp")
            else path.removeprefix("/api/")
        )
        work = (
            {
                "chat": "chat",
                "invite": "invite",
                "group": "group",
                "place_order": "checkout",
                "add_to_cart": "write",
                "cancel_order": "write",
                "preview_order": "write",
                "profile": "write",
                "revoke": "write",
            }.get(op)
            if isinstance(op, str)
            else None
        )
        if (
            work
            and request.method in ("POST", "PUT")
            and (blocked := throttle(work, uid.get()))
        ):
            return blocked
    response = await call_next(request)
    if offline and path == "/health/ready":
        response.headers["X-Twiggy-Offline-Only"] = "1"
    # Revalidate code on every load. Only public art has a short freshness window.
    public = path.startswith("/static/") and response.status_code in (200, 304)
    response.headers["Cache-Control"] = (
        "public, max-age=3600"
        if public and path.endswith((".webp", ".svg"))
        else "public, no-cache"
        if public
        else "no-store"
    )
    if path in ("/api/chat", "/mcp") or path.startswith("/api/events/"):
        response.headers["Cache-Control"] = "no-store, no-transform"
        response.headers["X-Accel-Buffering"] = "no"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    return response


app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["localhost", "127.0.0.1"]
    + ([] if settings.production else ["testserver"])
    + settings.public_host.split(",")
    + (["healthcheck.railway.app"] if settings.railway else []),
    www_redirect=False,
)
app.add_middleware(operations.Boundary, cfg=settings)


@app.exception_handler(RequestValidationError)
async def bad_input(request, e):
    return JSONResponse(
        {
            "detail": [
                {
                    "loc": list(err["loc"]) if not settings.production else [],
                    "msg": err["msg"]
                    if err["type"] != "extra_forbidden"
                    else "Unexpected field",
                }
                for err in e.errors()
            ]
        },
        422,
    )


@app.exception_handler(ValueError)
async def invalid(request, e):
    return JSONResponse(
        {"detail": str(e) if type(e) is ValueError else "Invalid request."}, 400
    )


@app.get("/")
def home():
    return FileResponse("index.html")


class Login(Strict):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)
    password: str = Field(min_length=10, max_length=128)


class Signup(Login):
    profile: Profile
    display_name: str = Field("", max_length=36)


hash_slots = BoundedSemaphore(3)


def password(s, salt):
    if not hash_slots.acquire(blocking=False):
        raise HTTPException(
            429, "Sign-in is busy. Please wait a moment.", headers={"Retry-After": "3"}
        )
    try:
        return hashlib.scrypt(
            s.encode(), salt=salt.encode(), n=32768, r=8, p=2, maxmem=67108864
        ).hex()
    finally:
        hash_slots.release()


def issue(c, i):
    t = secrets.token_urlsafe(32)
    c.execute("insert into sessions values(?,?,?)", (digest(t), i, time.time() + 86400))
    return {"token": t}


def create(p, email=None, pw=None, name=""):
    with db(True) as c:
        try:
            i = c.execute(
                "insert into users(profile,email,password) values(?,?,?)",
                (p.model_dump_json(), email, pw),
            ).lastrowid
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Email already registered")
        if email is None:
            c.execute("INSERT INTO activity VALUES (?,?)", (i, time.time()))
        if name.strip():
            c.execute("INSERT INTO display_names VALUES(?,?)", (i, name.strip()))
        return issue(c, i)


@app.post("/api/eval/token")
def evaluate(profile: Profile):
    return create(profile)


@app.post("/api/signup")
def signup(body: Signup):
    salt = secrets.token_hex(16)
    return create(
        body.profile,
        body.email.lower(),
        salt + ":" + password(body.password, salt),
        body.display_name,
    )


@app.post("/api/login")
def login(body: Login):
    with db() as c:
        r = c.execute(
            "select * from users where email=?", (body.email.lower(),)
        ).fetchone()
        salt, pw = r["password"].split(":") if r else ("0" * 32, "")
        if not secrets.compare_digest(password(body.password, salt), pw):
            raise HTTPException(401, "Invalid credentials")
        return issue(c, r["id"])


@app.post("/api/logout")
def logout(request: Request):
    with db(True) as c:
        c.execute("UPDATE activity SET seen=? WHERE u=?", (time.time(), uid.get()))
        c.execute("delete from sessions where token=?", (digest(request.state.token),))
    return {"ok": True}


@app.get("/api/profile")
def get_profile():
    with db() as c:
        return co.profile(co.user(c))


@app.put("/api/profile")
def save_profile(profile: Profile):
    with db(True) as c:
        c.execute(
            "update users set profile=?,cart='{}',rev=rev+1 where id=?",
            (profile.model_dump_json(), uid.get()),
        )
        c.execute("delete from invites where u=?", (uid.get(),))
        c.execute("delete from approvals where u=?", (uid.get(),))
        c.execute("delete from cart_limits where u=?", (uid.get(),))
        c.execute("delete from conversations where u=?", (uid.get(),))
    return profile


# Generate JSON request bodies and OpenAPI schemas from the same signatures.


def endpoint(fn):
    schema = create_model(
        fn.__name__ + "Input",
        __base__=Strict,
        **{
            k: (p.annotation, ... if p.default is Parameter.empty else p.default)
            for k, p in signature(fn).parameters.items()
        },
    )

    def run(body: schema):
        return fn(**dict(body))

    app.post(
        "/api/" + fn.__name__,
        name=fn.__name__,
        response_model=signature(fn).return_annotation,
    )(run)


for fn in [
    co.search_restaurants,
    co.get_menu,
    co.add_to_cart,
    co.view_cart,
    co.preview_order,
    co.place_order,
    co.track_order,
    co.cancel_order,
]:
    endpoint(fn)


class Turn(Strict):
    text: str = Field(min_length=1, max_length=settings.max_input_chars)
    conversation_id: str = Field("default", pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    step: str | None = Field(None, max_length=64)
    require_step: bool = False
    order_id: str | None = Field(None, pattern="^[a-f0-9]{20}$")
    expected_dish_id: str | None = Field(None, pattern="^D[0-9]{4}$")
    expected_revision: int | None = Field(None, ge=0)


@app.post("/api/chat")
async def stream(turn: Turn, request: Request):
    if memory.dialogue.lock(uid.get()).locked():
        raise HTTPException(
            409, "Another message is in progress. Check your bag before continuing."
        )
    return StreamingResponse(
        chat(
            turn.text,
            request.state.token,
            await asyncio.to_thread(get_profile),
            turn.conversation_id,
            turn.step,
            context=turn,
        ),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no"},
    )


@app.get("/api/events/{order_id}")
async def events(order_id: str, request: Request):
    co.track_order(order_id)

    async def feed():
        last = ""
        while True:
            with db() as c:
                if not c.execute(
                    "SELECT 1 FROM sessions WHERE token=? AND u=? AND expires>?",
                    (digest(request.state.token), uid.get(), time.time()),
                ).fetchone():
                    break
            status = co.track_order(order_id).status
            if last != status:
                yield (
                    "data: "
                    + json.dumps({"status": status, "server_time": time.time()})
                    + "\n\n"
                )
            last = status
            if status in ["DELIVERED", "CANCELLED"]:
                break
            await asyncio.sleep(1)

    return StreamingResponse(
        feed(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@app.post("/api/invite")
def invite():
    with db(True) as c:
        v = co.cart(co.user(c))
        co.check(v.items, "Start a bag first")
        code = secrets.token_urlsafe(24)
        expires = time.time() + 900
        c.execute(
            "insert or replace into invites values(?,?,?,?)",
            (uid.get(), digest(code), v.items[0].restaurant_id, expires),
        )
        return {"code": code, "expires": expires}


@app.post("/api/revoke")
def revoke():
    with db(True) as c:
        c.execute("delete from invites where u=?", (uid.get(),))
    return {"ok": True}


class Contribution(Strict):
    code: str
    dish_id: str | None = None


@app.post("/api/group")
def group(body: Contribution):
    # Capability grants only menu access and a one-unit append. No host profile or cart is returned.
    with db(True) as c:
        link = c.execute(
            "select * from invites where code=? and expires>?",
            (digest(body.code), time.time()),
        ).fetchone()
        co.check(link, "This group link is no longer active")
        guest = co.profile(co.user(c))
        marker = uid.set(link["u"])
        try:
            host = co.profile(co.user(c))
            r = co.restaurants[link["restaurant"]]
            co.check(
                r["is_open"] and r["city"] == host.city == guest.city,
                "Restaurant unavailable in your city",
            )
            bag = co.cart(co.user(c))

            def eligible(d):
                if (
                    not co.safe(guest, d)
                    or not co.safe(host, d)
                    or d["price"] > guest.budget
                ):
                    return False
                try:
                    quantities = {line.id: line.quantity for line in bag.items}
                    quantities[d["id"]] = quantities.get(d["id"], 0) + 1
                    co.cart(co.user(c), quantities)
                    return True
                except ValueError:
                    return False

            menu = [d for d in co.menus[r["id"]] if eligible(d)]
            if body.dish_id is None:
                return {"restaurant": r["name"], "city": r["city"], "items": menu}
            co.check(any(d["id"] == body.dish_id for d in menu), "Dish unavailable")
            try:
                co.mutate(c, body.dish_id, 1)
            except ValueError:
                raise ValueError("Cannot add this item. Check with your host.")
            return {"added": body.dish_id}
        finally:
            uid.reset(marker)


@app.get("/api/orders")
def orders():
    with db() as c:
        rows = c.execute(
            "SELECT id FROM orders WHERE u=? ORDER BY created DESC LIMIT 40",
            (uid.get(),),
        ).fetchall()
        return [co.read_order(c, row["id"]) for row in rows]


@app.get("/api/home")
def dashboard(request: Request, conversation_id: str = "default"):
    """Read-only discovery. Use the same menu eligibility and ranking as chat."""
    p = get_profile()
    scope = memory.Scope.create(uid.get(), request.state.token, conversation_id, p)
    state = scope.load()
    prefs = memory.Preferences.load(scope)
    cart = co.view_cart(include_history=True)
    rules = cart.limits.narrow(co.Limits(**state.constraints))
    learned = [
        o.model_dump()
        for o in cart.recent
        if not o.cancelled and o.created > prefs.since
    ]
    pool = ranking.flatten(co.search_restaurants(per_restaurant=25).model_dump())
    eligible = [
        d
        for d in pool
        if ranking.matches(d, rules)
        and not any(n in d["name"].lower() for n in state.avoided_names)
    ]
    ranked = ranking.rank(eligible, preferences=prefs, history=learned)
    # Ranking already breaks ties by verified dish ID. Artwork is presentation only.
    picks = ranking.diverse(ranked, 3, distinct_only=True)
    with db() as c:
        name = c.execute(
            "SELECT name FROM display_names WHERE u=?", (uid.get(),)
        ).fetchone()
    return dict(
        name=name[0] if name else "",
        picks=picks,
        limits=rules,
        revision=cart.revision,
        profile=p,
        preferences=[
            x
            for x in (
                prefs.spice,
                prefs.cuisine,
                co.dishes.get(prefs.liked, {}).get("name"),
            )
            if x
        ],
    )


app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/", remote)
