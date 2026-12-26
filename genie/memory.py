"""Conversation metadata only. The checkout capability never enters this store."""

import asyncio
import json
import time
from dataclasses import dataclass, field
from weakref import WeakValueDictionary

from commerce import db, digest

from .config import settings


def initialize():
    with db(True) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS conversations(
            u INTEGER NOT NULL, scope TEXT NOT NULL, updated REAL NOT NULL,
            expires REAL NOT NULL, body TEXT NOT NULL, PRIMARY KEY(u,scope))""")
        c.execute("CREATE INDEX IF NOT EXISTS memory_expiry ON conversations(expires)")
        c.execute("""CREATE TABLE IF NOT EXISTS food_preferences(
            u INTEGER PRIMARY KEY REFERENCES users, spice TEXT, cuisine TEXT,
            liked TEXT, since REAL NOT NULL DEFAULT 0)""")


@dataclass
class Preferences:
    spice: str | None = None
    cuisine: str | None = None
    liked: str | None = None
    since: float = 0

    @classmethod
    def load(cls, scope):
        with db() as c:
            row = c.execute(
                "SELECT spice,cuisine,liked,since FROM food_preferences WHERE u=?",
                (scope.user,),
            ).fetchone()
        return cls(**dict(row)) if row else cls()

    def save(self, scope):
        with db(True) as c:
            c.execute(
                "INSERT OR REPLACE INTO food_preferences(u,spice,cuisine,liked,since) VALUES(?,?,?,?,?)",
                (scope.user, self.spice, self.cuisine, self.liked, self.since),
            )


@dataclass
class Memory:
    revision: int | None = None
    constraints: dict = field(default_factory=dict)
    filters: dict = field(default_factory=dict)
    options: list[dict] = field(default_factory=list)
    selected: int | None = None
    comparison: str | None = None
    last_dish: str | None = None
    last_order: str | None = None
    favorite: str | None = None
    avoided_names: list[str] = field(default_factory=list)
    pending: str | None = None
    turns: list = field(default_factory=list)
    portions: int = 1
    previous: list[dict] = field(default_factory=list)
    compared: list[int] = field(default_factory=list)
    seen: list[str] = field(default_factory=list)
    displayed: float = 0
    meal: str | None = None
    sort: str | None = None
    undo: dict | None = None
    followup: dict | None = None
    same_restaurant: bool = False
    city: str | None = None

    def clear_list(self):
        self.previous = []
        self.options = []
        self.compared = []
        self.selected = self.comparison = None
        self.seen = []
        self.displayed = 0

    def reset_search(self):
        self.clear_list()
        self.constraints = {}
        self.filters = {}
        self.portions = 1
        self.avoided_names = []
        self.meal = self.sort = self.pending = self.followup = None
        self.same_restaurant = False
        self.turns = []

    def context(self):
        # Intents and numeric references suffice. Avoid raw chat, addresses, order IDs, and descriptions.
        return dict(
            turns=self.turns[-4:],
            selected=self.selected,
            comparison=self.comparison,
            pending=self.pending,
            avoided_names=self.avoided_names,
            filters={k: v for k, v in self.filters.items() if not isinstance(v, str)},
            constraints=self.constraints,
            options=[
                [
                    d[k]
                    for k in (
                        "option",
                        "price",
                        "eta_minutes",
                        "rating",
                        "spice_level",
                    )
                ]
                for d in self.options
            ],
        )

    def record(self, intent, outcome):
        self.turns = (self.turns + [[intent, outcome, self.selected]])[-6:]
        self.pending = intent if outcome == "clarify" else None
        if not self.pending:
            self.followup = None


@dataclass(frozen=True)
class Scope:
    user: int
    key: str

    @classmethod
    def create(cls, user, token, conversation, profile):
        return cls(
            user, digest(token + "|" + conversation + "|" + profile.model_dump_json())
        )

    def load(self):
        with db() as c:
            row = c.execute(
                "SELECT body FROM conversations WHERE u=? AND scope=? AND expires>?",
                (self.user, self.key, time.time()),
            ).fetchone()
        state = Memory(**json.loads(row["body"])) if row else Memory()
        if state.options and time.time() - state.displayed > min(
            settings.memory_ttl_minutes * 60, 900
        ):
            state.clear_list()
        return state

    def save(self, state):
        now = time.time()
        with db(True) as c:
            c.execute(
                "DELETE FROM conversations WHERE rowid IN (SELECT rowid FROM conversations WHERE expires<=? ORDER BY expires LIMIT ?)",
                (now, settings.cleanup_batch),
            )
            c.execute(
                "INSERT OR REPLACE INTO conversations VALUES(?,?,?,?,?)",
                (
                    self.user,
                    self.key,
                    now,
                    now + settings.memory_ttl_minutes * 60,
                    json.dumps(vars(state)),
                ),
            )
            c.execute(
                """DELETE FROM conversations WHERE u=? AND scope IN
                (SELECT scope FROM conversations WHERE u=? ORDER BY updated DESC LIMIT -1 OFFSET 16)""",
                (self.user, self.user),
            )


@dataclass
class Consent:
    nonce: str = field(repr=False)
    expires: int
    revision: int
    step: str


class Dialogue:
    """One worker. Serialize a user's turns and reject overlapping approvals."""

    def __init__(self):
        self.locks = WeakValueDictionary()
        self.pending = {}

    def lock(self, user):
        return self.locks.setdefault(user, asyncio.Lock())

    def remember(self, scope, consent):
        self.pending = {
            k: v
            for k, v in self.pending.items()
            if k.user != scope.user and v.expires > time.time()
        }
        if len(self.pending) >= 4096:
            self.pending.pop(next(iter(self.pending)))
        self.pending[scope] = consent


dialogue = Dialogue()
