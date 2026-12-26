"""Offline independent sample audit. Never imports the server or planner."""

import json
import math
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


SPEC = read("sample-spec.json")
LABELS = {i: g for g in SPEC["groups"] for i in g["ids"]}
RESTAURANTS = {r["id"]: r for r in read("data/restaurants.json")}
DISHES = {d["id"]: d for d in read("data/dishes.json")}
DESSERTS = {
    "chocolate brownie",
    "gulab jamun",
    "rasmalai",
    "peanut chikki",
    "fruit custard",
}
CENTRES = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.209),
    "Pune": (18.5204, 73.8567),
    "Chennai": (13.0827, 80.2707),
    "Hyderabad": (17.385, 78.4867),
}


def eta(d, p):
    r = RESTAURANTS[d["restaurant_id"]]
    pos = (p["lat"], p["lng"]) if p.get("lat") is not None else CENTRES[p["city"]]
    a, b, x, y = map(math.radians, (*pos, r["lat"], r["lng"]))
    h = (
        math.sin((a - x) / 2) ** 2
        + math.cos(a) * math.cos(x) * math.sin((b - y) / 2) ** 2
    )
    return d["prep_minutes"] + math.ceil(2 * 6371 * math.asin(math.sqrt(h)) * 60 / 25)


def dietary(d, diet):
    if diet == "jain":
        return d["jain_friendly"] and d["veg_type"] == "veg"
    if diet == "eggetarian":
        return d["veg_type"] in {"veg", "egg"}
    return diet == "nonveg" or d["veg_type"] == "veg"


def tags(d):
    names = {
        "dairy": ["paneer", "custard", "butter", "makhani", "rasmalai"],
        "egg": ["egg"],
        "peanut": ["peanut"],
        "shellfish": ["prawn", "crab"],
        "fish": ["fish"],
    }
    return set(d["allergens"]) | {
        tag
        for tag, words in names.items()
        if any(w in d["name"].lower() for w in words)
    }


def identity(d, q):
    name = d["name"].lower().split(" (")[0]
    r = RESTAURANTS[d["restaurant_id"]]
    return (
        q.get("name", "") in name
        and (not q.get("dessert") or name in DESSERTS)
        and (not q.get("meal") or name not in DESSERTS)
        and ("restaurant" not in q or r["name"].lower() == q["restaurant"])
        and ("cuisine" not in q or r["cuisine"] == q["cuisine"])
    )


def inspect(case):
    spec = LABELS[case["id"]]
    if "criteria" not in spec:
        return None
    p, q = case["profile"], spec["criteria"]
    budget = min(p.get("budget", 500), q.get("max_total", 100000))
    n = q.get("quantity", 1)
    block = set(p.get("allergens", []) + q.get("exclude", []))
    local = [r for r in RESTAURANTS.values() if r["city"] == p["city"]]
    cuisine = (
        "Desserts"
        if q.get("dessert")
        else "Biryani"
        if "biryani" in q.get("name", "")
        else q.get("cuisine")
    )
    matches = [d for d in DISHES.values() if identity(d, q)]
    counts = {
        "catalogue": len(DISHES),
        "matching_name_or_category_national": len(matches),
    }
    for stage, keep in [
        ("city", lambda d: RESTAURANTS[d["restaurant_id"]]["city"] == p["city"]),
        ("open", lambda d: RESTAURANTS[d["restaurant_id"]]["is_open"]),
        ("diet", lambda d: dietary(d, p["diet"])),
        ("allergens", lambda d: tags(d).isdisjoint(block)),
        (
            "spice",
            lambda d: (
                q.get("min_spice", 1) <= d["spice_level"] <= q.get("max_spice", 5)
            ),
        ),
        ("unit_budget", lambda d: d["price"] <= budget),
        ("quantity_budget", lambda d: d["price"] * n <= budget),
        ("eta", lambda d: "eta" not in q or eta(d, p) <= q["eta"]),
    ]:
        matches = [d for d in matches if keep(d)]
        counts[stage] = len(matches)
    return dict(
        city=p["city"],
        restaurants=len(local),
        city_dishes=sum(
            RESTAURANTS[d["restaurant_id"]]["city"] == p["city"]
            for d in DISHES.values()
        ),
        cuisine=cuisine,
        city_cuisine_restaurants=sum(r["cuisine"] == cuisine for r in local)
        if cuisine
        else None,
        quantity=n,
        budget=budget,
        maximum_unit_for_quantity=budget // n,
        eta_limit=q.get("eta"),
        incompatible_high_value_expectation=bool(
            q.get("requires_high_total") and budget <= 2000
        ),
        counts=counts,
        first_empty_stage=next((k for k, v in counts.items() if v == 0), None),
        eligible=len(matches),
    )


if __name__ == "__main__":
    cases = read("data/intents.json")
    assert set(LABELS) == {c["id"] for c in cases}
    results = {str(c["id"]): inspect(c) for c in cases}
    Path("feasibility-report.json").write_text(
        json.dumps(results, indent=2), encoding="utf8"
    )
    for key, item in results.items():
        if item and not item["eligible"]:
            print(key, item["first_empty_stage"], item["counts"])
