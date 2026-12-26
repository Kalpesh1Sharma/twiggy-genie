"""Backend-only controls and cart transactions over the same authenticated MCP tools."""

import time
from collections import Counter
from datetime import datetime, timedelta

from commerce import Limits

from . import ranking, response
from .memory import Preferences
from .schema import Plan


def dish_counts(history):
    return Counter(d["dish_id"] for order in history for d in order["items"])


async def read_cart(ex):
    ex.cart = await ex.call("view_cart", include_history=True)
    expected = getattr(ex.context, "expected_revision", None)
    if expected is not None and expected != ex.cart["revision"]:
        raise ValueError(
            "Your bag changed. Check the new quantities before continuing."
        )
    # Strip the optional projection before emitting cart events or comparing snapshots.
    ex.history = ex.cart.pop("recent", []) or []
    ex.learned = [
        o
        for o in ex.history
        if not o["cancelled"] and o["created"] > ex.preferences.since
    ]
    if ex.state.revision != ex.cart["revision"]:
        ex.state.last_dish = None
    ex.state.revision = ex.cart["revision"]


async def history(ex, command):
    prefs = ex.preferences
    if command.mode == "yesterday":
        day = datetime.now(ranking.IST).date() - timedelta(days=1)
        matches = [
            o
            for o in ex.history
            if datetime.fromtimestamp(o["created"], ranking.IST).date() == day
        ]
    elif command.mode == "latest":
        matches = ex.history[:1]
    else:
        counts = dish_counts(ex.learned)
        names = {
            d["dish_id"]: d["name"] for order in ex.learned for d in order["items"]
        }
        if command.mode == "liked":
            found = {k for k, v in names.items() if command.value in v.lower()}
            if len(found) != 1:
                return ex.ask(
                    "Which single dish from your previous orders did you mean?"
                )
            prefs.liked = next(iter(found))
            prefs.save(ex.scope)
            return f"Saved your preference for {names[prefs.liked]}."
        if not counts:
            if command.mode == "usual_info":
                return ex.ask(
                    "I don’t have a recent order to learn from yet. What would you like to try?"
                )
            return "I don’t have recent non-cancelled orders to learn from yet."
        return (
            "From your recent non-cancelled orders, "
            + ", ".join(f"{names[k]} ({v} orders)" for k, v in counts.most_common(3))
            + "."
        )
    if not matches:
        return "I found no matching orders in your recent history."
    return "\n".join(
        ("Cancelled · " if order["cancelled"] else "Ordered · ")
        + ", ".join(f"{d['quantity']} × {d['name']}" for d in order["items"])
        for order in matches[:5]
    )


async def reorder(ex, mode):
    if ex.cart["items"]:
        return ex.ask(
            "Your bag already contains food. Would you like to review it first?"
        )
    if mode == "specific":
        target = getattr(ex.context, "order_id", None)
        if not target:
            return ex.ask("Which order would you like to repeat?")
        order = await ex.call("track_order", order_id=target)
        if order["status"] == "CANCELLED":
            return ex.ask(
                "That order was cancelled. Would you like to browse the menu?"
            )
        lines = [dict(d, dish_id=d["id"]) for d in order["cart"]["items"]]
    elif mode == "usual":
        counts = dish_counts(ex.learned)
        if not counts:
            return ex.ask("I don’t know your usual yet. What would you like to try?")
        top = [key for key, v in counts.items() if v == max(counts.values())]
        if len(top) > 1:
            return ex.ask(
                "Several dishes are equally frequent. Which one should I repeat?"
            )
        lines = [
            next(d for o in ex.learned for d in o["items"] if d["dish_id"] == top[0])
        ]
    else:
        if not ex.history or ex.history[0]["cancelled"]:
            return ex.ask(
                "There’s no eligible latest order. What would you like instead?"
            )
        lines = ex.history[0]["items"]
    menu = await ex.call("get_menu", restaurant_id=lines[0]["restaurant_id"])
    current = {d["id"]: d for d in menu["dishes"]}
    if not menu["is_open"] or any(
        d["dish_id"] not in current
        or current[d["dish_id"]]["name"] != d["name"]
        or not ranking.matches(current[d["dish_id"]], ex.rules)
        or any(n in d["name"].lower() for n in ex.state.avoided_names)
        for d in lines
    ):
        return ex.ask(
            "That meal isn’t available under your current restrictions. Should I show alternatives?"
        )
    total = sum(current[d["dish_id"]]["price"] * d["quantity"] for d in lines)
    if total > min(ex.cart["budget"], ex.rules.budget or ex.cart["budget"]):
        return ex.ask(
            f"The current total is ₹{total}, over budget. Would you like a cheaper option?"
        )
    ex.metrics.update(
        authorization_decision="authorized", reference_method="history_" + mode
    )
    return await revise(
        ex, [dict(dish_id=d["dish_id"], quantity=d["quantity"]) for d in lines]
    )


async def revise(ex, lines):
    return await ex.change("", 0, "revise", revised_items=lines)


async def cart_control(ex, cmd):
    s = ex.state
    items = ex.cart["items"]
    m = ex.metrics
    m["authorization_decision"] = "denied"
    if cmd.mode == "restore":
        undo = s.undo
        if not undo or undo["revision"] != ex.cart["revision"]:
            s.undo = None
            return ex.ask(
                "There’s no unchanged cart edit to undo. Would you like to review the bag?"
            )
        ex.rules = ex.rules.narrow(Limits(**undo["limits"]))
        m.update(authorization_decision="authorized", reference_method="prior_revision")
        return await revise(ex, undo["lines"])
    if not items:
        return ex.ask("Your bag is empty. Which dish would you like?")
    if cmd.mode == "correct_amount":
        previous, amount = cmd.value
        if len(items) != 1 or items[0]["quantity"] != previous or not 1 <= amount <= 99:
            return ex.ask("Which dish and quantity should I change?")
        m.update(authorization_decision="authorized", reference_method="single_line")
        return await ex.change(items[0]["id"], amount, "set")
    if cmd.mode == "cart_line":
        index, amount = cmd.value
        if index > len(items) or getattr(ex.context, "expected_revision", None) is None:
            return ex.ask("Which item in your current bag should I change?")
        item = items[index - 1]
        if item["id"] != ex.context.expected_dish_id:
            return ex.ask("The selected item changed. Which dish should I edit?")
        m.update(authorization_decision="authorized", reference_method="cart_line")
        return await ex.change(item["id"], amount, "set")
    if cmd.mode in ("missing", "invalid"):
        s.followup = dict(mode="quantity", revision=ex.cart["revision"])
        return ex.ask("How many portions would you like, from 1 to 99?")
    if cmd.mode in ("target", "answer", "switch", "remove_target"):
        pending = s.followup
        s.followup = None
        if not pending or pending["revision"] != ex.cart["revision"]:
            return ex.ask("The bag changed. Which edit should I make now?")
        if cmd.mode == "remove_target":
            ex.plan = Plan(intent="remove_item", dish_name=cmd.value)
            return await ex.edit()
        if cmd.mode == "switch":
            old = next((d for d in items if d["id"] == pending["old"]), None)
            candidate = pending["candidate"]
            if not old or len(items) != 1 or not ranking.matches(candidate, ex.rules):
                return ex.ask(
                    "That swap is no longer valid. Should I find another option?"
                )
            m.update(
                authorization_decision="authorized", reference_method="approved_switch"
            )
            return await ex.change(
                candidate["id"],
                pending["amount"],
                "replace",
                replace_dish_id=old["id"],
                expected_dish=quote(candidate),
            )
        amount = cmd.value if cmd.mode == "answer" else pending["amount"]
        if not 1 <= amount <= 99:
            return ex.ask("How many portions between 1 and 99 would you like?")
        m.update(
            quantity_target="named" if cmd.mode == "target" else "single_line",
            quantity_mode=pending.get("kind", "set"),
        )
        ex.plan = Plan(
            intent="update_quantity",
            quantity=amount,
            dish_name=cmd.value if cmd.mode == "target" else None,
        )
        return await ex.update_quantity()
    if cmd.mode == "multiple":
        return ex.ask("Which replacement should I use for each item?")
    if cmd.mode == "compound":
        if len(items) != 2 or not 1 <= abs(cmd.value) <= 99:
            return ex.ask(
                "I need exactly two dishes and a valid quantity. Which lines should I change?"
            )
        keep = items[1 if cmd.value > 0 else 0]
        m.update(authorization_decision="authorized", reference_method="cart_pair")
        return await revise(ex, [dict(dish_id=keep["id"], quantity=abs(cmd.value))])
    if cmd.mode == "expensive":
        high = max(d["price"] for d in items)
        found = [d for d in items if d["price"] == high]
        if len(found) != 1:
            s.followup = dict(mode="remove", revision=ex.cart["revision"])
            return ex.ask(
                "Those dishes have the same unit price. Which should I remove?"
            )
        m.update(authorization_decision="authorized", reference_method="cart_max_price")
        return await ex.change(found[0]["id"], 0, "set")
    raise ValueError("Please review the bag before making a change.")


def quote(d):
    from commerce import Dish

    return Dish.model_validate(d).model_dump()


async def execute(ex, cmd):
    s, prefs = ex.state, ex.preferences
    if cmd.mode == "remove_help":
        return "Open your bag and use the minus button until the quantity reaches zero. Your bag is unchanged."
    if cmd.intent == "reset_search":
        s.reset_search()
        return "Search reset. Your saved profile, preferences and bag are unchanged."
    if cmd.mode == "unwanted":
        return ex.ask(
            "Do you mean a suggestion, an item in your bag or a placed order?"
        )
    if cmd.mode == "reference":
        return ex.ask(
            "Which displayed option number do you mean?"
            if s.options
            else "I don’t have a current list. What should I search for?"
        )
    if cmd.mode == "unchanged":
        return "I left the bag unchanged."
    if cmd.mode in ("tie", "pair"):
        indices = s.compared if cmd.mode == "pair" else cmd.value
        choices = [s.options[i - 1] for i in indices]
        if cmd.mode == "tie":
            # Expose a representative for existing comparison clients, never select it for a subsequent write.
            ex.emit(selection=indices[0], tied_options=indices)
        return ("These options are tied. " if cmd.mode == "tie" else "") + "\n".join(
            f"Option {d['option']} · {response.describe(d)}" for d in choices
        )
    if cmd.mode == "forget":
        Preferences(since=time.time()).save(ex.scope)
        s.favorite = None
        return "Forgot saved food preferences. Earlier orders won’t affect new suggestions. Your order records and profile are unchanged."
    if cmd.mode == "save":
        if cmd.value in ("mild", "spicy"):
            prefs.spice = cmd.value
        else:
            prefs.cuisine = cmd.value
        prefs.save(ex.scope)
        return f"I’ll remember your preference for {cmd.value} food."
    if cmd.intent in ("track_order", "cancel_order"):
        return await ex.order(ex.text, cmd.intent)
    await read_cart(ex)
    if cmd.mode == "inspect":
        liked = next(
            (
                d["name"]
                for o in ex.history
                for d in o["items"]
                if d["dish_id"] == prefs.liked
            ),
            None,
        )
        saved = ", ".join(v for v in [prefs.spice, prefs.cuisine, liked] if v)
        return (
            "Saved preferences · " + (saved or "none") + ". " + await history(ex, cmd)
        )
    if cmd.intent in ("history", "preferences"):
        return await history(ex, cmd)
    ex.rules = Limits(**s.constraints).narrow(Limits(**ex.cart["limits"]))
    if cmd.intent == "reorder":
        return await reorder(ex, cmd.mode)
    if cmd.intent == "refine":
        if cmd.mode == "restaurant":
            rid = (
                ex.cart["items"][0]["restaurant_id"]
                if ex.cart["items"]
                else (
                    s.options[s.selected - 1]["restaurant_id"] if s.selected else None
                )
            )
            if not rid:
                return ex.ask("Which restaurant or option should I keep?")
            s.filters["restaurant"] = rid.lower()
            s.same_restaurant = True
        elif cmd.mode == "exclude":
            s.avoided_names = list(dict.fromkeys(s.avoided_names + [cmd.value]))[-10:]
            if cmd.value in s.filters.get("query", ""):
                s.filters.pop("query")
        else:
            s.filters.pop("cuisine", None)
        ex.plan = Plan(intent="search")
        return await ex.search()
    return await cart_control(ex, cmd)
