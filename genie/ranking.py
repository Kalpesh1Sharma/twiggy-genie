"""Rank only verified candidates, after eligibility checks."""

import re
from collections import Counter
from datetime import datetime, timedelta, timezone

from commerce import Limits, allowed, normalize

from .language import explicit

IST = timezone(timedelta(hours=5, minutes=30), "Asia/Kolkata")
evaluation_hour = None
MEALS = {
    "breakfast": r"idli|dosa|upma|vada",
    "lunch": r"rice|biryani|thali|paneer|dal",
    "snack": r"chaat|puri|roll|dabeli|vada pav",
    "dinner": r"rice|biryani|thali|paneer|dal",
    "late-night": r"khichdi|dal|soup|idli|upma|rice",
}


def meal_period(text="", hour=None):
    for label, pattern in (
        ("breakfast", "breakfast|nashta"),
        ("snack", "snack|evening"),
        ("late-night", "late[ -]night"),
        ("lunch", "lunch"),
        ("dinner", "dinner"),
    ):
        if re.search(pattern, text):
            return label
    if hour is None:
        hour = evaluation_hour
    if hour is None:
        hour = datetime.now(IST).hour
    return (
        "breakfast"
        if 5 <= hour < 11
        else "lunch"
        if 11 <= hour < 16
        else "snack"
        if 16 <= hour < 19
        else "dinner"
        if 19 <= hour < 23
        else "late-night"
    )


def constraints(state, plan, profile, text=""):
    tags = normalize(plan.excluded_allergens + plan.excluded_ingredients)
    diet = plan.dietary_preference
    if plan.city and plan.city.title() != profile.city:
        raise ValueError(
            f"Delivery is set to {profile.city}. Which city should I search after you update your profile?"
        )
    if diet == "nonveg" and profile.diet != "nonveg":
        raise ValueError(
            "Non-vegetarian dishes conflict with your saved diet. What else would you like?"
        )
    rules = Limits(**state.constraints)
    if diet == "nonveg" and rules.diet in ("veg", "jain", "eggetarian"):
        raise ValueError(
            "That conflicts with your earlier diet restriction. Which diet should I use?"
        )
    for key, field in (
        ("budget", "maximum_total_budget"),
        ("max_eta_minutes", "maximum_delivery_minutes"),
        ("max_price", "maximum_price_per_item"),
    ):
        value = getattr(plan, field)
        if value:
            prior = getattr(rules, key)
            if prior and value > prior and explicit(text).get(field) != value:
                continue
            setattr(rules, key, value)
    rules = rules.narrow(Limits(diet=diet, exclude_allergens=tags))
    state.constraints = rules.model_dump(exclude_defaults=True)
    return rules


def matches(d, rules):
    return (
        (not rules.diet or allowed(d, rules.diet))
        and not set(d["allergens"]).intersection(rules.exclude_allergens)
        and (not rules.max_eta_minutes or d["eta_minutes"] <= rules.max_eta_minutes)
        and (not rules.max_price or d["price"] <= rules.max_price)
        and (not rules.budget or d["price"] <= rules.budget)
    )


def filters(plan, t):
    result = dict(
        query=plan.dish_name,
        restaurant=plan.restaurant_reference,
        cuisine=plan.cuisine,
        min_spice=plan.minimum_spice_level,
        max_spice=plan.maximum_spice_level,
        min_rating=plan.minimum_rating,
        max_price=plan.maximum_price_per_item,
        meal=True if re.search(r"\b(lunch|dinner|breakfast|meal)\b", t) else None,
        veg_type="nonveg" if plan.dietary_preference == "nonveg" else None,
    )
    return {
        k: v.lower() if isinstance(v, str) else v
        for k, v in result.items()
        if v is not None
    }


def eligible(d, f):
    query = f.get("query", "")
    return (
        (query in d["name"].lower() or query == d["id"].lower())
        and (
            not f.get("restaurant")
            or f["restaurant"] in (d["restaurant"].lower(), d["restaurant_id"].lower())
        )
        and (
            f.get("cuisine", "") in d["cuisine"].lower()
            and f.get("min_spice", 1) <= d["spice_level"] <= f.get("max_spice", 5)
            and d["price"] <= f.get("max_price", 100000)
            and d["rating"] >= f.get("min_rating", 0)
            and (not f.get("meal") or d["cuisine"] != "Desserts")
            and (not f.get("veg_type") or d["veg_type"] == f["veg_type"])
        )
    )


def flatten(results):
    return [
        dict(
            d, restaurant=r["name"], restaurant_rating=r["rating"], cuisine=r["cuisine"]
        )
        for r in results["restaurants"]
        if r["is_open"]
        for d in r["dishes"]
    ]


def rank(
    options,
    criterion=None,
    favorite=None,
    query=None,
    *,
    preferences=None,
    history=(),
    meal=None,
    hour=None,
):
    preference = MEALS[meal or meal_period(hour=hour)]
    frequency = Counter(d["dish_id"] for order in history for d in order["items"])
    cuisines = Counter(d["cuisine"] for order in history for d in order["items"])

    def score(d):
        quality = d["rating"] + 0.3 * d["restaurant_rating"]
        if d["name"].split(" (")[0].lower() == query:
            quality += 0.5
        if d["name"] == favorite:
            quality += 0.25
        if not query and re.search(preference, d["name"], re.I):
            quality += 0.3
        if preferences:
            if (
                preferences.spice == "mild"
                and d["spice_level"] <= 2
                or preferences.spice == "spicy"
                and d["spice_level"] >= 4
            ):
                quality += 0.55
            if preferences.cuisine and preferences.cuisine in d["cuisine"].lower():
                quality += 0.55
            if preferences.liked == d["id"]:
                quality += 0.75
        quality += min(0.45, 0.15 * frequency[d["id"]]) + min(
            0.2, 0.05 * cuisines[d["cuisine"]]
        )
        quality -= 0.003 * d["eta_minutes"] + 0.0004 * d["price"]
        primary = {
            "price": -d["price"],
            "eta_minutes": -d["eta_minutes"],
            "rating": d["rating"],
            "value": d["rating"] / d["price"],
            "spice_level": d["spice_level"],
        }.get(criterion, quality)
        return -primary, -quality, d["id"]

    return sorted(options, key=score)


def diverse(ranked, count, *, distinct_only=False):
    unique, extras = [], []
    names = set()
    for d in ranked:
        name = re.sub(
            r"(?: \((?:Coastal|Large|Combo|Regular|Special)\))+$", "", d["name"]
        )
        (extras if name in names else unique).append(d)
        names.add(name)
    return (unique if distinct_only else unique + extras)[:count]


def batch(pool, items, remaining):
    """Find a feasible same-restaurant basket before the single atomic mutation."""
    best = None
    for rid in sorted({d["restaurant_id"] for d in pool}):
        menu = [d for d in pool if d["restaurant_id"] == rid]
        lines = []
        for item in items:
            matches = [
                d for d in menu if eligible(d, {"query": item.dish_name.lower()})
            ]
            if not matches:
                break
            lines.append(
                (
                    min(matches, key=lambda d: (d["price"], -d["rating"])),
                    item.quantity or 1,
                )
            )
        if len(lines) == len(items):
            total = sum(d["price"] * q for d, q in lines)
            if total <= remaining and (not best or total < best[0]):
                best = (total, lines)
    return best[1] if best else []
