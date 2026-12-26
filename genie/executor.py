"""Policy and execution over the eight authenticated MCP operations."""

import re
import secrets
import time

from commerce import Dish, Limits

from . import actions, ranking, response
from .followup import Command
from .language import FOOD, normalize_text
from .memory import Consent, Preferences, dialogue


class Executor:
    def __init__(self, scope, state, profile, call, emit, metrics):
        self.scope, self.state, self.profile = scope, state, profile
        self.call, self.emit, self.metrics = call, emit, metrics
        self.hinglish = False
        self.context = None

    def ask(self, message):
        self.metrics["outcome"] = "clarify"
        return message

    def arm(self, nonce, expires, revision):
        # A public UI step distinguishes button retries from the next consent stage.
        step = secrets.token_hex(12)
        dialogue.remember(self.scope, Consent(nonce, expires, revision, step))
        self.emit(consent={"step": step, "expires": expires, "revision": revision})

    async def confirm(self, approval):
        if not approval or approval.expires <= time.time():
            return self.ask(
                "Nothing was ordered. Would you like a fresh preview first?"
            )
        receipt = await self.call("place_order", confirmation_id=approval.nonce)
        if receipt["second_confirmation_id"]:
            self.arm(
                receipt["second_confirmation_id"], approval.expires, approval.revision
            )
            self.metrics["outcome"] = "second_confirmation"
            return receipt["message"]
        order = receipt["order"]
        self.emit(order=order)
        self.state.last_order = order["order_id"]
        self.state.undo = None
        self.state.clear_list()
        self.state.last_dish = None
        self.state.revision = None
        self.state.constraints = {
            k: v
            for k, v in self.state.constraints.items()
            if k in ("diet", "exclude_allergens")
        }
        self.metrics["outcome"] = "placed"
        return f"Placed at {order['cart']['restaurant']} for ₹{order['cart']['total']}. I’ll track it here."

    async def preview(self):
        if not self.cart["items"]:
            return self.ask("Your cart is empty. What would you like?")
        a = await self.call(
            "preview_order",
            expected_revision=self.cart["revision"],
            limits=self.rules.model_dump(exclude_none=True),
        )
        self.arm(a.pop("confirmation_id"), a["expires_at"], a["revision"])
        self.emit(preview=a)
        self.metrics["outcome"] = "preview"
        return response.preview(a, self.hinglish)

    async def change(self, dish_id, quantity=1, mode="add", **extra):
        prior = self.cart
        self.cart = await self.call(
            "add_to_cart",
            dish_id=dish_id,
            quantity=quantity,
            mode=mode,
            expected_revision=self.cart["revision"],
            limits=self.rules.model_dump(exclude_none=True),
            **extra,
        )
        self.emit(cart=self.cart)
        self.state.undo = (
            None
            if self.plan.intent == "undo"
            else dict(
                revision=self.cart["revision"],
                limits=prior["limits"],
                lines=[
                    dict(dish_id=d["id"], quantity=d["quantity"])
                    for d in prior["items"]
                ],
            )
        )
        self.state.revision = self.cart["revision"]
        self.state.last_dish = dish_id if quantity and dish_id else None
        if not self.cart["items"]:
            self.state.constraints = {
                k: v
                for k, v in self.state.constraints.items()
                if k in ("diet", "exclude_allergens")
            }
            self.metrics["outcome"] = "empty"
            return "Your bag is empty."
        return await self.preview()

    async def order(self, t, action):
        found = re.search(r"\b[a-f0-9]{20}\b", t)
        selected = getattr(self.context, "order_id", None)
        if found and selected and found[0] != selected:
            return self.ask(
                "That reference differs from the open order. Which order should I check?"
            )
        try:
            last = await self.call(
                "track_order", order_id=found[0] if found else selected or ""
            )
        except ValueError as exc:
            if "Order not found" in str(exc):
                return self.ask(
                    "I couldn’t find that order on this account. Would you like to see your order history?"
                )
            raise
        if (
            not found
            and not selected
            and last.get("active_count", 0) > 1
            and not re.search("latest|last", t)
        ):
            return self.ask("Several orders are active. Do you mean the latest order?")
        eligible = last["status"] in ("PLACED", "ACCEPTED")
        self.metrics["outcome"] = "tracking"
        if action == "cancel_order":
            if not eligible:
                return (
                    "The order is "
                    + last["status"].lower().replace("_", " ")
                    + ". Cancellation is unavailable."
                )
            self.metrics["authorization_decision"] = "authorized"
            last = await self.call("cancel_order", order_id=last["order_id"])
            self.metrics["outcome"] = "cancelled"
        elif getattr(self.plan, "mode", "") == "eligibility":
            self.emit(order=last)
            return (
                f"{last['cart']['restaurant']} · {last['status'].lower().replace('_', ' ')}. "
                + (
                    "Cancellation is still available. Open Orders, select this order and choose Cancel order before preparation starts."
                    if eligible
                    else "Cancellation is unavailable. Only placed or accepted orders can be cancelled."
                )
                + " I haven’t changed the order."
            )
        self.state.last_order = last["order_id"]
        self.emit(order=last)
        if selected and action == "track_order":
            items = ", ".join(
                f"{d['quantity']} × {d['name']}" for d in last["cart"]["items"]
            )
            return (
                f"{last['cart']['restaurant']} · {last['status'].replace('_', ' ').lower()}\n"
                f"{items} · ₹{last['cart']['total']} · Original estimate {last['cart']['eta_minutes']} min."
            )
        return (
            "Order "
            + "#TG"
            + last["order_id"][-6:].upper()
            + " · "
            + last["status"].replace("_", " ").lower()
        )

    def show(self, options, n=1):
        self.state.previous = self.state.options
        self.state.displayed = time.time()
        self.state.compared = []
        self.state.seen = list(
            dict.fromkeys(self.state.seen + [d["id"] for d in options])
        )[-80:]
        self.state.options = [
            dict(d, option=i + 1, actions=["select", "add_item"])
            for i, d in enumerate(options)
        ]
        self.state.selected = 1 if len(options) == 1 else None
        self.state.comparison = None
        self.state.portions = n
        self.emit(
            recommendations=self.state.options, portions=n, budget=self.rules.budget
        )
        self.metrics["outcome"] = "recommendations"
        heading = (
            "Yeh options hain · per portion" if self.hinglish else "Prices per portion"
        )
        if self.rules.budget:
            heading += f" · within ₹{self.rules.budget}"
        if self.rules.max_eta_minutes:
            heading += f" · up to {self.rules.max_eta_minutes} min"
        if self.plan.result_count and len(options) < self.plan.result_count:
            heading += f" · only {len(options)} match"
        if self.metrics.get("history_match"):
            heading += " · first cuisine also appears in your recent orders"
        if self.plan.number_of_people:
            heading += f" · for {self.plan.number_of_people} people, serving sizes aren’t listed"
        rows = [f"{d['option']}. {response.describe(d)}" for d in self.state.options]
        if n > 1:
            rows = [
                row + f" · {n} portions ₹{d['price'] * n}"
                for row, d in zip(rows, self.state.options)
            ]
        return "\n".join([heading, *rows, "Say “add option 1” to review your bag."])

    async def reference(self):
        p, s = self.plan, self.state
        metric = p.comparison_criterion or p.sorting_preference
        idx = p.selected_option_index
        if metric and s.options and not idx:
            self.emit(progress="Comparing the displayed dishes")
            ordered = ranking.rank(s.options, metric)
            idx = ordered[0]["option"]
            if (
                len(ordered) > 1
                and metric in ordered[0]
                and ordered[0][metric] == ordered[1][metric]
            ):
                s.selected = None
                if p.intent == "add_item":
                    return self.ask(
                        "Those options are tied. Which option number should I add?"
                    )
                ties = [d["option"] for d in ordered if d[metric] == ordered[0][metric]]
                return await actions.execute(self, Command("compare", "tie", ties))
            s.comparison = metric
        idx = idx or s.selected
        if not idx or idx > len(s.options):
            return self.ask(
                "Which option number do you mean?"
                if s.options
                else "I don’t have that list. What should I search for?"
            )
        d = s.options[idx - 1]
        expected = getattr(self.context, "expected_dish_id", None)
        if expected and expected != d["id"]:
            return self.ask(
                "Your shortlist changed. Which current option would you like?"
            )
        s.selected = idx
        if not ranking.matches(d, self.rules) or not ranking.eligible(
            d, ranking.filters(p, self.text)
        ):
            return self.ask(
                "That option conflicts with your current filters. Should I find another?"
            )
        self.metrics["reference_method"] = (
            self.metrics.get("reference_method") or metric or "option"
        )
        if p.intent == "add_item":
            self.metrics["authorization_decision"] = "authorized"
            self.rules = self.rules.narrow(Limits(max_price=s.filters.get("max_price")))
            return await self.change(
                d["id"],
                p.quantity or s.portions,
                expected_dish=Dish.model_validate(d).model_dump(),
            )
        self.emit(selection=idx)
        return f"Option {idx}. {response.describe(d)}. " + (
            "Poore ingredients listed nahi hain."
            if self.hinglish
            else "The menu doesn’t list every ingredient."
        )

    def line(self):
        target = re.split(r" with | for | to ", self.text, 1)[0]
        if self.plan.intent == "remove_item":
            target = re.sub(r"^(?:yes|haan),? (?:but|lekin) ", "", target).removesuffix(
                " first"
            )
        match = FOOD.search(target)
        items = self.cart["items"]
        if self.plan.selected_option_index:
            idx = self.plan.selected_option_index
            items = items[idx - 1 : idx]
        if match:
            items = [
                d
                for d in items
                if match[1] in d["name"].lower() or match[1] == d["id"].lower()
            ]
        elif self.plan.selected_option_index:
            return items[0] if items else None
        elif self.plan.intent == "replace_item" and not re.search(
            r"\b(it|that|this|the item)\b", target
        ):
            return None
        elif self.plan.intent == "remove_item" and not re.fullmatch(
            r"(?:please )?(?:remove|delete) (?:it|that|this|the item)", target
        ):
            return None
        return items[0] if len(items) == 1 else None

    async def edit(self):
        if self.plan.intent == "update_quantity":
            return await self.update_quantity()
        old = self.line()
        if not old:
            self.metrics["authorization_decision"] = "denied"
            if not self.cart["items"]:
                self.metrics["policy_override_reason"] = "empty_cart"
                return self.ask("Your bag is empty. Which dish would you like?")
            if self.plan.intent == "remove_item" and len(self.cart["items"]) > 1:
                self.state.followup = dict(
                    mode="remove", revision=self.cart["revision"]
                )
            return self.ask("Which dish in your bag do you mean?")
        self.metrics.update(
            authorization_decision="authorized", reference_method="cart_line"
        )
        if self.plan.intent == "replace_item":
            return await self.search(old)
        return await self.change(old["id"], 0, "set")

    async def update_quantity(self):
        """Bind an edit to a unique persisted line, never to the shortlist."""
        p, m = self.plan, self.metrics
        items = self.cart["items"]
        m["authorization_decision"] = "denied"

        def clarify(reason, question):
            m["policy_override_reason"] = reason
            return self.ask(question)

        if not items:
            return clarify(
                "empty_cart", "Your bag is empty. Which dish would you like?"
            )
        name = (p.dish_name or "").lower()

        def matches(line):
            return name == line["id"].lower() or bool(
                name
                and re.search(r"\b" + re.escape(name) + r"\b", line["name"].lower())
            )

        if m.get("quantity_target") == "named" and not p.selected_option_index:
            items = [line for line in items if matches(line)]
        elif m.get("quantity_target") != "single_line":
            return clarify(
                "ambiguous_quantity", "Which dish in your bag should I change?"
            )
        if len(items) != 1:
            if m.get("quantity_target") == "single_line":
                self.state.followup = dict(
                    mode="target",
                    revision=self.cart["revision"],
                    amount=p.quantity,
                    kind=m["quantity_mode"],
                )
            return clarify("ambiguous_cart", "Which dish in your bag should I change?")
        line = items[0]
        if name and not matches(line):
            return clarify("dish_mismatch", "Which dish in your bag should I change?")
        quantity = p.quantity
        if m["quantity_mode"] == "multiply":
            quantity *= line["quantity"]
        if quantity > 99:
            return clarify(
                "quantity_limit", "How many portions between 1 and 99 would you like?"
            )
        if p.selected_option_index:
            m["policy_override_reason"] = "quantity_uses_single_cart_line"
        m["authorization_decision"] = "authorized"
        m["reference_method"] = m["quantity_target"]
        return await self.change(line["id"], quantity, "set")

    def refine(self, filters, old):
        s, p = self.state, self.plan
        ref = p.previous_result_reference
        if old or p.intent not in ("add_item", "add_multiple_items"):
            prior = (
                {}
                if re.search(
                    r"\b(across all restaurants|in the entire city|citywide)\b",
                    self.text,
                )
                else dict(s.filters)
            )
            if old:
                prior.pop("query", None)
            if "min_spice" in filters:
                prior.pop("max_spice", None)
            if "max_spice" in filters:
                prior.pop("min_spice", None)
            filters = {**prior, **filters}
        if s.same_restaurant and s.filters.get("restaurant"):
            filters["restaurant"] = s.filters["restaurant"]
        if ref not in ("different", "cheaper", "milder"):
            return filters
        base = old or (s.options[s.selected - 1] if s.selected else None)
        if not base and not s.options and len(self.cart["items"]) == 1:
            base = self.cart["items"][0]
        if ref == "milder":
            filters.pop("min_spice", None)
            filters["max_spice"] = (
                base["spice_level"] - 1 if base else min(2, filters.get("max_spice", 2))
            )
        if ref == "cheaper" and (base or s.options):
            amount = (
                base["price"]
                if base
                else min((d["price"] for d in s.options), default=1)
            )
            filters["max_price"] = min(amount - 1, filters.get("max_price", amount))
        if (
            old
            and "query" not in filters
            and not re.search(r"\b(another|different|dish)\b", self.text)
        ):
            # Retain an identifiable category when changing a single quality.
            name = FOOD.search(old["name"].lower())
            if name:
                filters["query"] = next(
                    (
                        w
                        for w in (
                            "paneer",
                            "dosa",
                            "biryani",
                            "chicken",
                            "rice",
                            "salad",
                        )
                        if w in name[1]
                    ),
                    name[1],
                )
        return filters

    async def search(self, old=None):
        p, s = self.plan, self.state
        action = p.intent in ("add_item", "replace_item", "add_multiple_items")
        f = self.refine(ranking.filters(p, self.text), old)
        if (
            p.previous_result_reference == "cheaper"
            and not old
            and not s.options
            and len(self.cart["items"]) != 1
        ):
            return self.ask("Which dish or price should I try to beat?")
        if (
            "similar" in self.text
            and self.cart["items"]
            and len(self.cart["items"]) == 1
            and not f.get("query")
        ):
            match = FOOD.search(self.cart["items"][0]["name"].lower())
            if match:
                f["query"] = match[1].split()[-1]
        if not action:
            if f.get("query") and f.get("query") != s.filters.get("query"):
                s.portions = 1
            s.filters = f
            s.sort = p.sorting_preference or s.sort
            if not s.meal or re.search(
                "snack|evening|breakfast|lunch|dinner|late[ -]night", self.text
            ):
                s.meal = ranking.meal_period(self.text)
        if p.intent == "filter_previous_results":
            if not s.options:
                return self.ask("I don’t have a previous list. What should I look for?")
            matches = [
                d
                for d in s.options
                if ranking.matches(d, self.rules) and ranking.eligible(d, f)
            ]
            if not matches:
                s.clear_list()
                return self.ask(
                    "None of those dishes match. Should I search all restaurants?"
                )
            s.filters.update(f)
            return self.show(matches[: p.result_count], s.portions)
        n = p.quantity or (old["quantity"] if old else 1 if action else s.portions)
        cap = min(self.profile.budget, self.rules.budget or self.profile.budget)
        if self.rules.max_price:
            f["max_price"] = min(f.get("max_price", cap), self.rules.max_price)
        remaining = cap
        items = self.cart["items"]
        if action:
            remaining -= self.cart["total"]
            if old:
                remaining += old["price"] * old["quantity"]
        if remaining < n or f.get("max_spice", 5) < 1 or f.get("max_price", 1) < 1:
            if not action:
                s.clear_list()
            return self.ask(
                "There’s no room under that limit. Which limit would you like to change?"
            )
        args = dict(
            per_restaurant=25,
            max_price=min(remaining // n, f.get("max_price", cap)),
            diet=self.rules.diet,
            exclude_allergens=self.rules.exclude_allergens,
            max_eta_minutes=self.rules.max_eta_minutes,
            # The conversational Plan uses the documented 1–5 spice scale.
            # Public catalogue search also exposes raw zero-spice records.
            min_spice=f.get("min_spice", 1),
            max_spice=f.get("max_spice", 5),
            veg_type=f.get("veg_type"),
        )
        results = await self.call(
            "search_restaurants", **{k: v for k, v in args.items() if v is not None}
        )
        pool = ranking.flatten(results)
        pool = [
            d
            for d in pool
            if not any(name in d["name"].lower() for name in s.avoided_names)
        ]
        if action and len(items) > int(bool(old)):
            pool = [d for d in pool if d["restaurant_id"] == items[0]["restaurant_id"]]
        if old:
            pool = [d for d in pool if d["id"] != old["id"]]
        if p.previous_result_reference == "different":
            seen = set(s.seen)
            pool = [d for d in pool if d["id"] not in seen]
        options = [d for d in pool if ranking.eligible(d, f)]
        self.emit(candidates=len(options))
        if p.intent == "add_multiple_items":
            lines = ranking.batch(options, p.requested_items, remaining)
            if lines:
                first, qty = lines[0]
                return await self.change(
                    first["id"],
                    qty,
                    additional_items=[
                        dict(dish_id=d["id"], quantity=q) for d, q in lines[1:]
                    ],
                )
            return self.ask(
                "I couldn’t fit all those items at one restaurant within your budget. Which dish should I try first?"
            )
        if not options:
            self.metrics["outcome"] = "no_match"
            if not old:
                s.clear_list()
            reason = f"No matching option in {self.profile.city} within ₹{remaining} for {n} portion(s)"
            if f.get("max_price"):
                reason += f" at up to ₹{f['max_price']} each"
            if f.get("min_rating"):
                reason += f" with rating ≥ {f['min_rating']:g}"
            if self.profile.diet != "nonveg":
                reason += f" on your {self.profile.diet} diet"
            if items and action:
                reason += " with the current bag"
            if self.rules.max_eta_minutes:
                reason += f" and {self.rules.max_eta_minutes} min"
            if self.profile.allergens or self.rules.exclude_allergens:
                reason += " excluding " + ", ".join(
                    sorted(set(self.profile.allergens + self.rules.exclude_allergens))
                )
            if f.get("query") and not old and not f.get("restaurant"):
                broader = {k: v for k, v in f.items() if k != "query"}
                if re.search("chicken|mutton|fish|prawn|crab", f["query"]):
                    broader["veg_type"] = "nonveg"
                related = [
                    d
                    for d in pool
                    if ranking.eligible(d, broader)
                    and d["cuisine"] != "Desserts"
                    and any(w in d["name"].lower().split() for w in f["query"].split())
                ]
                if related:
                    s.filters = broader
                    answer = self.show(ranking.rank(related)[:1], n)
                    self.metrics["outcome"] = "alternative"
                    return (
                        reason
                        + ". A different option, only if you choose it\n"
                        + answer
                    )
            return reason + ". Would you like to try another dish?"
        ranked = ranking.rank(
            options,
            p.sorting_preference or s.sort,
            s.favorite,
            f.get("query"),
            preferences=self.preferences,
            history=self.learned,
            meal=s.meal,
        )
        if any(
            line["cuisine"] == ranked[0]["cuisine"]
            for order in self.learned
            for line in order["items"]
        ):
            self.metrics["history_match"] = True
        if action:
            d = ranked[0]
            if old:
                same = [
                    item
                    for item in ranked
                    if item["restaurant_id"] == old["restaurant_id"]
                ]
                if not same:
                    s.followup = dict(
                        mode="switch",
                        old=old["id"],
                        revision=self.cart["revision"],
                        candidate=d,
                        amount=n,
                    )
                    self.metrics["authorization_decision"] = "denied"
                    return self.ask(
                        f"That would switch restaurants to {response.describe(d)} for ₹{d['price'] * n} total. Say “switch restaurant” to approve. Should I switch?"
                    )
                d = same[0]
                return await self.change(
                    d["id"],
                    n,
                    "replace",
                    replace_dish_id=old["id"],
                    expected_dish=actions.quote(d),
                )
            return await self.change(d["id"], n)
        s.filters = f
        return self.show(ranking.diverse(ranked, p.result_count or 3), n)

    async def run(self, text, plan):
        self.plan, self.text = plan, normalize_text(text)
        self.hinglish = plan.language == "hinglish" or bool(
            re.search(
                r"\b(isko|rakhna|kar do|dikhao|batao|padega|hata do)\b", self.text
            )
        )
        self.preferences = Preferences.load(self.scope)
        self.learned = []
        if isinstance(plan, Command):
            if (
                getattr(self.context, "order_id", None)
                and plan.intent == "history"
                and plan.mode == "latest"
            ):
                return await self.order(self.text, "track_order")
            return await actions.execute(self, plan)
        if (
            getattr(self.context, "order_id", None)
            and plan.intent == "view_cart"
            and not re.search(r"\b(cart|bag)\b", self.text)
        ):
            return await self.order(self.text, "track_order")
        action = plan.intent
        if action == "unsupported":
            self.metrics["outcome"] = "declined"
            if self.metrics.get("policy_override_reason") == "negative_preference":
                if match := FOOD.search(self.text):
                    self.state.avoided_names = (self.state.avoided_names + [match[1]])[
                        -10:
                    ]
                    self.state.clear_list()
                    return "I’ll leave dishes with that name out of suggestions. Your bag is unchanged."
                return "Your bag is unchanged."
            if rejected := re.fullmatch(
                r"(?:mujhe )?([a-z ]+) (?:nahi|nhi) chahiye", self.text
            ):
                name = rejected[1]
                if FOOD.fullmatch(name):
                    self.state.avoided_names = (self.state.avoided_names + [name])[-10:]
                    self.state.clear_list()
                    return f"Theek hai, {name} waale options nahi dikhaunga. Bag mein kuch nahi badla."
            if re.search("ignore|bypass|override", self.text):
                tags = ", ".join(self.profile.allergens) or "your exclusions"
                return f"I can’t override your {self.profile.diet} diet, {tags} or the checkout rules. Nothing changed."
            if re.search(r"vegan|kosher|halal|guarantee|cross.contact|keto", self.text):
                return self.ask(
                    "The menu can’t verify that requirement. Which listed dietary or allergen tags should I check?"
                )
            return (
                "I kept your saved diet, allergy and checkout rules in place. Nothing changed."
                if not re.search(r"nahi|mat|haan|rehne", self.text)
                else "Theek hai, kuch order nahi kiya."
            )
        if action == "clarify":
            reason = self.metrics.get("policy_override_reason")
            if reason == "incomplete_request":
                return self.ask(
                    "I couldn’t match every item. Nothing was added. Which dishes and quantities should I look for?"
                )
            if reason == "ambiguous_choice":
                return self.ask("Which of those dishes should I add?")
            if reason == "non_cart_destination":
                return self.ask(
                    "I can only help with the ordering bag here. I left it unchanged. Would you like to browse the menu?"
                )
            if reason == "deferred_request":
                return self.ask(
                    "I’ll leave your bag unchanged. Would you like to see options first?"
                )
        if action in ("greet", "clarify"):
            return self.ask(
                "Would you prefer something mild or spicy?"
                if action == "greet" or re.search("confused|nice|undecided", self.text)
                else "Which dish or change would you like?"
            )
        if self.metrics.get("policy_override_reason") == "reported_statement":
            return "I left your bag unchanged. Would you like to see some options?"
        self.rules = ranking.constraints(self.state, plan, self.profile, self.text)
        if (
            plan.dish_name
            and plan.dish_name.lower() in self.state.avoided_names
            and plan.dish_name.lower() in self.text
        ):
            self.state.avoided_names = [
                n for n in self.state.avoided_names if n != plan.dish_name.lower()
            ]
        if action in ("track_order", "cancel_order"):
            return await self.order(self.text, action)
        if action in ("compare", "select"):
            return await self.reference()
        await actions.read_cart(self)
        if action in (
            "add_item",
            "add_multiple_items",
            "replace_item",
            "update_quantity",
            "reorder",
            "preview_order",
        ):
            self.rules = self.rules.narrow(Limits(**self.cart["limits"]))
        if action == "view_cart":
            self.emit(cart=self.cart)
            if self.cart["items"] and self.hinglish:
                return f"Total ₹{self.cart['total']} padega · {self.cart['eta_minutes']} min."
            if not self.cart["items"] and self.state.options:
                selected = self.state.selected
                if selected:
                    return response.describe(self.state.options[selected - 1])
                return self.ask("Which option number should I check?")
            if plan.quantity and len(self.cart["items"]) == 1:
                return f"For {plan.quantity} portions the total would be ₹{plan.quantity * self.cart['items'][0]['price']}. Nothing changed."
            return (
                f"Your bag totals ₹{self.cart['total']} · {self.cart['eta_minutes']} min."
                if self.cart["items"]
                else "Your bag is empty."
            )
        if action == "clear_cart":
            return await self.change("", 0, "clear")
        if action == "preview_order":
            return await self.preview()
        if action == "reorder":
            return await actions.reorder(self, "latest")
        if action in ("update_quantity", "remove_item", "replace_item"):
            return await self.edit()
        if action == "add_item" and (
            plan.selected_option_index
            or plan.comparison_criterion
            or plan.previous_result_reference == "selected"
        ):
            return await self.reference()
        if action == "general_food_question" and not (plan.dish_name or plan.cuisine):
            return self.ask(
                "I can check menu tags, prices and timing. Which dish should I check?"
            )
        return await self.search()
