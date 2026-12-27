"""Small deterministic food grammar, also used to cross-check explicit constraints."""

import re
from dataclasses import dataclass

from .schema import Item, Plan

NUMBERS = {
    w: i
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten".split()
    )
}
NUMBERS.update(ek=1, do=2, teen=3, chaar=4, paanch=5, dus=10)
NUMBER = r"(?:\d+|" + "|".join(NUMBERS) + ")"
ORDINALS = {
    w: i
    for i, w in enumerate(
        "first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1
    )
}
ORDINALS.update(pehla=1, dusra=2, doosra=2, teesra=3)
DISHES = r"""hyderabadi chicken biryani|paneer butter masala|chicken biryani|paneer biryani|egg biryani|mutton biryani|veg dum biryani|egg fried rice|schezwan fried rice|fried rice|prawn curry|butter chicken|kadai paneer|chilli paneer|paneer tikka salad|paneer tikka|mysore masala dosa|masala dosa|peanut chikki|dal makhani|gulab jamun|pani puri|bhel puri|pav bhaji|chole bhature|aloo paratha|kung pao chicken|veg thali|vada pav|lemon rice|jeera rice|fish fry|chicken kathi roll|rogan josh|millet khichdi|chettinad chicken|grilled chicken bowl|quinoa salad|fruit custard|sprouts chaat|idli sambar|medu vada|rava upma|crab masala|hakka noodles|chocolate brownie|biryani|paneer|chicken|prawn|crab|dosa|idli|vada|salad|khichdi|rice|noodles|manchurian|brownie|rasmalai|custard|chaat|thali|fish|roll|upma|paratha|dabeli|mutton|pizza|burger|sushi|pasta|dal|egg|chikki|sambar|d\d{4}"""
FOOD = re.compile(r"\b(" + DISHES + r")s?\b")
CUISINES = "north indian|south indian|street food|chinese|dessert|healthy|seafood"
METRICS = {
    "price": r"cheapest|least expensive|lowest price|sasta|sasti|cheap",
    "rating": r"highest[ -]rated|best rated|top rated",
    "eta_minutes": r"fastest|quickest|soonest|jaldi",
    "spice_level": r"spiciest",
    "value": r"best value",
}
ACTION = r"\b(?:add|order|get me|bring me|put|i want|i'd like|mujhe|daal|mangao|bhej)\b"
INFO = r"\b(?:show|list|suggest|(?<!they )recommend|search|find|browse|options|choices|suggestions|recommendations|how|what|which|when|where|why|would|could i|can i|can we|do you|is there|is it|tell me|price|cost|dikhao|batao|kitne|kaunsa|milega|if|maybe|might|thinking|considering)\b"
EXCLUSION = r"(?:\b(?:no|without|allergic to|avoid|free of|exclude|allergy to)\s+)([a-z_]+(?:[ -]nuts?)?)|\b([a-z_]+(?:[ -]nuts?)?)[ -]free\b|\b([a-z_]+) se allergy\b"
TAGS = r"peanuts?|groundnuts?|tree[ -]nuts?|nuts?|gluten|dairy|eggs?|shellfish|soy|milk|wheat|fish|almonds?|cashews?"


def number(word):
    return int(word) if word.isdigit() else NUMBERS[word]


@dataclass(frozen=True)
class QuantityEdit:
    amount: int
    dish: str | None = None
    multiply: bool = False


def quantity_edit(t):
    """Parse a complete cart edit. An explicit dish must be recognized in full."""
    t = re.sub(r"^(?:please |can you |could you )", "", t).removesuffix(" please")
    if re.fullmatch(r"double (?:it|that|(?:the )?quantity)", t):
        return QuantityEdit(2, multiply=True)
    if m := re.fullmatch(rf"(?:isko )?({NUMBER}) (?:kar|bana) do", t):
        return QuantityEdit(number(m[1]))
    m = re.fullmatch(
        rf"(?:make (?:it|that)|isko|(?:set|change)(?: (?:it|(?:the )?quantity))? to) "
        rf"({NUMBER})(?: (?:portions?|servings?))?(?: (?:of |for )?(?:the )?(.+))?",
        t,
    )
    if m:
        amount, target = m.groups()
    elif m := re.fullmatch(
        rf"(?:set|change) (?:(?:the )?quantity of )?(?:the )?(.+?) to ({NUMBER})", t
    ):
        target, amount = m.groups()
    else:
        return None
    if not target:
        return QuantityEdit(number(amount))
    if dish := FOOD.fullmatch(target):
        return QuantityEdit(number(amount), dish[1])
    return None


def normalize_text(text):
    return (
        re.sub(r"\s+", " ", text.lower().strip(" .!"))
        .replace("’", "'")
        .replace("biryanis", "biryani")
    )


def info(t):
    if re.search(
        r"\b(?:i (?:love|like|prefer)|curious|just looking|tell me about|thinking about|is there|do you|would you recommend)\b",
        t,
    ):
        return True
    return bool(
        re.search(INFO, t)
        or "?" in t
        and not re.match(r"(?:can you |please )?(add|replace|remove|make it|swap)\b", t)
    )


def explicit(t):
    """Extract literal evidence independent of the planner. Never treat result ordinals as portions."""
    values = {}
    if re.search(
        r"\b(kuch|bhai|dikhao|batao|chahiye|sasta|isko|kar do|andar|jaldi|logo|wala|inme|mujhe|pehle|spicy hai)\b",
        t,
    ):
        values["language"] = "hinglish"
    if edit := quantity_edit(t):
        values["quantity"] = edit.amount
        if edit.dish:
            values["dish_name"] = edit.dish
        return values
    if m := re.search(
        r"\b(eggetarian|jain|non[ -]?veg(?:etarian)?|veg(?:etarian)?|shakahari|meat)\b",
        t,
    ):
        values["dietary_preference"] = (
            "nonveg"
            if m[1].startswith(("non", "meat"))
            else m[1]
            if m[1] in ("jain", "eggetarian")
            else "veg"
        )
    if m := re.search(
        r"\b(bengaluru|bangalore|pune|chennai|hyderabad|mumbai|delhi)\b", t
    ):
        values["city"] = "Bengaluru" if m[1] == "bangalore" else m[1].title()
    elif m := re.search(r"\b(?:in|deliver to) ([a-z]{3,})[?.!]*$", t):
        if m[1] not in (
            "cart",
            "bag",
            "total",
            "budget",
            "minutes",
            "time",
            "advance",
            "mind",
            "today",
        ):
            values["city"] = m[1].title()
    if m := re.search(r"\b(" + CUISINES + r"|healthier)s?\b", t):
        values["cuisine"] = "healthy" if m[1] == "healthier" else m[1]
    if re.search(r"\b(mild|not spicy|light|no spice|non.spicy)\b", t):
        values["maximum_spice_level"] = 2
    elif re.search(r"less spicy|kam (?:spicy|teekha)|milder", t):
        values["previous_result_reference"] = "milder"
    elif re.search(r"\b(spicy|teekha|tikha|teekhi)\b", t):
        values["minimum_spice_level"] = 4
    if m := re.search(r"(\d+)\s*(?:minutes?|mins?)\b", t):
        values["maximum_delivery_minutes"] = int(m[1])
        t = t.replace(m[0], " ")
    if m := re.search(
        r"(?:rated|rating|above)\s*(\d(?:\.\d)?)|(\d(?:\.\d)?)\+?\s*stars?", t
    ):
        values["minimum_rating"] = float(m[1] or m[2]) + (
            0.000001 if "above" in m[0] else 0
        )
        t = t.replace(m[0], " ")
    money_text = t
    for m in re.finditer(
        r"(?:under|below|within|budget(?: of| to)?|up to|max|₹|rs\.?|less than)\s*₹?\s*(\d[\d,]*)|(\d+)\s*(?:ke andar|se kam|rupees|rs)",
        t,
    ):
        each = re.match(
            r"\s*(?:rupees?\s+|rs\.?\s+)?(each|per (?:dish|item|portion)|apiece)\b", money_text[m.end() :]
        )
        values["maximum_price_per_item" if each else "maximum_total_budget"] = int(
            (m[1] or m[2]).replace(",", "")
        )
        t = t.replace(m[0], " ")
    if m := re.search(r"\bfrom ([a-z ]+\d+)|\b(r\d{3})\b", t):
        values["restaurant_reference"] = (m[1] or m[2]).strip()
        t = t.replace(m[0], " ")
    elif m := re.search(
        r"\bfrom ([a-z][a-z ]{1,60}?)(?= under | within | for | in |,|$)", t
    ):
        values["restaurant_reference"] = m[1].strip()
        t = t.replace(m[0], " ")
    excluded = [a or b or c for a, b, c in re.findall(EXCLUSION, t) if a != "spice"]
    if re.search(r"\b(?:allerg(?:y|ic|ies)|intolerant)\b", t) and not excluded:
        excluded = ["unverified"]
    if excluded:
        excluded.extend(re.findall(r"(?:,|and|or)\s*(" + TAGS + r")\b", t))
        for match in re.finditer(EXCLUSION, t):
            suffix = t[match.end() :]
            for more in re.finditer(r"^\s*(?:and|or)\s+([a-z_]+(?: nuts?)?)\b", suffix):
                if more[1] not in (
                    "under",
                    "within",
                    "below",
                    "in",
                    "make",
                    "add",
                    "with",
                ):
                    excluded.append(more[1])
        values["excluded_allergens"] = excluded
        t = re.sub(EXCLUSION, "", t)
        t = re.sub(r"(?:,|and|or)\s*(?:" + TAGS + r")\b", "", t)
    if m := re.search(
        rf"\b({NUMBER})\s+(?:people|persons?|diners?|logo[n]?|friends)\b", t
    ):
        values["number_of_people"] = number(m[1])
        t = t.replace(m[0], " ")
    if m := re.search(
        r"\b("
        + "|".join(ORDINALS)
        + rf")\b|\b(?:option |number )({NUMBER})\b|#(\d+)\b|^(?:add|choose|pick) (\d+)$",
        t,
    ):
        values["selected_option_index"] = (
            ORDINALS[m[1]] if m[1] else number(m[2] or m[3] or m[4])
        )
        if portions := re.search(
            rf"\b({NUMBER})(?: portions?)? of (?:the )?$", t[: m.start()]
        ):
            values["quantity"] = number(portions[1])
        t = t.replace(m[0], " ")
    if m := re.search(
        rf"\b({NUMBER})\b(?=(?:\s+[\w-]+){{0,5}}\s+(?:options?|choices|suggestions|recommendations|dishes|combinations?|items)\b)",
        t,
    ):
        if info(t) and m[1] != "do":
            values["result_count"] = number(m[1])
            t = t.replace(m[0], " ", 1)
    elif m := re.search(
        rf"(?:show|give|suggest|recommend|find|list|top)(?: me)? ({NUMBER})\b(?!\s*(?:portions|servings|minutes|min|people))",
        t,
    ):
        values["result_count"] = number(m[1])
        t = t.replace(m[0], " ", 1)
    if m := re.search(
        rf"(?:make (?:it|that)|set(?: it)? to|change (?:it )?to|isko|order|add|get me|for)\s+({NUMBER})\b(?!\s+(?:one|option|wala|the))|^({NUMBER}) (?:kar do|bana do)$",
        t,
    ):
        if not values.get("selected_option_index"):
            values["quantity"] = number(m[1] or m[2])
    names = []
    for part in re.split(r"\s+(?:and|aur|plus|with)\s+|,\s*", t):
        if food := FOOD.search(part):
            qty = re.search(
                rf"\b({NUMBER})\s+(?:portions? of )?$", part[: food.start()]
            )
            names.append(
                Item(dish_name=food[1], quantity=number(qty[1]) if qty else None)
            )
    if len(names) == 1:
        values["dish_name"] = names[0].dish_name
        if names[0].quantity:
            values["quantity"] = names[0].quantity
    elif names:
        values["requested_items"] = names
        values.pop("quantity", None)
    metric = next(
        (k for k, v in METRICS.items() if re.search(r"\b(?:" + v + r")\b", t)), None
    )
    if metric:
        values["sorting_preference"] = metric
    if re.search(r"\b(different|more(?: options)?|something else|other options)\b", t):
        values["previous_result_reference"] = "different"
    elif re.search(r"cheaper|isse bhi sasta", t):
        values["previous_result_reference"] = "cheaper"
    elif re.search(
        r"\b(it(?! cost)|that(?! arrives| gets| can| is| will)|this|isko|selected)\b", t
    ) and not values.get("previous_result_reference"):
        values["previous_result_reference"] = "selected"
    return values


def local_plan(t, state):
    v = explicit(t)
    metric = v.get("sorting_preference")
    index = v.get("selected_option_index")
    ref = v.get("previous_result_reference")
    named = v.get("dish_name") or v.get("cuisine") or v.get("restaurant_reference")
    action = bool(re.search(ACTION, t)) and not info(t)
    restricted = bool(
        re.search(
            r"\b(those|these|inme|them|only|among|ones|pehle dikhaya|same list|again|previous)\b",
            t,
        )
    )
    if re.search(r"\b(confused|undecided|can't decide|not sure)\b", t) or (
        re.search(r"\bor\b", t)
        and len(FOOD.findall(t)) > 1
        and not v.get("excluded_allergens")
    ):
        intent = "clarify"
    elif re.fullmatch(r"hi|hello|hey|namaste|hey genie", t):
        intent = "greet"
    elif re.match(r"(?:please )?(?:remove|delete)\b", t):
        intent = "remove_item"
    elif (
        re.match(r"(?:please |can you )?(swap|replace)\b", t)
        or ref == "milder"
        and state.last_dish
        and not re.search(r"show|find|dikhao|what if|would", t)
    ):
        v = explicit(re.split(r" for | with ", t, maxsplit=1)[-1])
        intent = "replace_item"
    elif quantity_edit(t) or re.search(
        r"^(?:please |can you )?(make (it|that)|set|change|isko|do kar do|do bana do)",
        t,
    ):
        intent = "update_quantity" if v.get("quantity") else "clarify"
    elif (
        re.search(r"\b(total|how long|eta|what if|pehle price|cart|bag)\b", t)
        and not named
        and not index
        and (not action or "what if" in t)
    ):
        intent = "view_cart"
    elif re.search(r"\b(usual|reorder|repeat my order)\b", t) and not info(t):
        intent = "reorder"
    elif ref in ("different", "milder", "cheaper") or re.search(
        r"what if|would|can i|could i", t
    ):
        intent = "search"
    elif (
        metric
        and not named
        and not v.get("result_count")
        and not re.search(
            r"across|anywhere|all restaurants|in town|in the city|available|dish|under|within|show|dikhao|batao",
            t,
        )
        and (state.options or re.search(r"one|which|inme|among|of them", t))
    ):
        v["comparison_criterion"] = metric
        intent = "add_item" if action else "compare"
    elif re.search(r"\b(?:previous|past|earlier) orders?\b", t) and info(t):
        intent = "recommend"
    elif (
        restricted
        and (state.options or "previous" in t or "pehle dikhaya" in t)
        and not (v.get("cuisine") or v.get("dietary_preference"))
    ):
        intent = "filter_previous_results"
    elif (
        index
        or ref == "selected"
        and not re.search(r"\b(find|show|suggest|recommend|search)\b", t)
    ) and not named:
        intent = "add_item" if action else "select"
    elif (
        info(t)
        or metric
        or v.get("excluded_allergens")
        or v.get("maximum_total_budget")
        or v.get("minimum_rating")
        or v.get("cuisine")
        or v.get("maximum_delivery_minutes")
        or (not action and v.get("dietary_preference"))
        or re.search(r"\b(snacks?|breakfast|late[ -]night)\b", t)
        or v.get("number_of_people")
        or re.search(r"chahiye|allergy hai", t)
    ) and not action:
        intent = "recommend" if re.search(r"suggest|recommend|batao", t) else "search"
    elif v.get("requested_items") and action:
        intent = "add_multiple_items"
    elif (
        named
        or (action and v.get("quantity") and "items" in t)
        or re.search(
            r"\b(lunch|dinner|breakfast|food|kuch|something spicy|something mild|surprise me)\b",
            t,
        )
    ):
        intent = "add_item" if action else "search"
    else:
        intent = "clarify"
    return Plan(intent=intent, **v)
