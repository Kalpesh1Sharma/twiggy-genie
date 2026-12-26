"""Positive evidence for a specific operation, independent of any proposed plan."""

import re
from dataclasses import dataclass

from .language import FOOD, NUMBER, TAGS, info, quantity_edit

WRITES = {
    "add_item",
    "add_multiple_items",
    "replace_item",
    "remove_item",
    "update_quantity",
    "clear_cart",
    "cancel_order",
    "reorder",
}
READ_SEARCH = {"search", "recommend", "browse"}
DIRECT = re.compile(
    r"^(?:(?:please|kindly|can you|could you|would you) )*"
    r"(?P<verb>order|add|put|bring me|get me|send me|i (?:want|would like)(?: to order)?|"
    r"i'd like(?: to order)?|remove|delete|replace|swap|make (?:it|that)|"
    r"set(?: it)? to|change (?:it )?to|isko)\s+(?P<target>.+)$"
)
CONDITIONAL = re.compile(
    r"\b(if|unless|whether|before|after|might|maybe|perhaps|later|tomorrow|someday|instead of|assuming|suppose|imagine|thinking|considering|provided|only when|as long as|would happen)\b"
)
NEGATIVE = re.compile(
    r"\b(?:don't|dont|do not|never|avoid|except|without ordering|no thanks|mat|nahi|nhi|not(?! spicy)|hate|dislike|stop|wait)\b"
)
REPORTED = re.compile(
    r"\b(?:yesterday|ago|last (?:night|week|time)|used to|ordered|added|ate|had|wanted|was|were|said|says|told|reading|likes?|prefers?)\b"
)
# A terse meal ticket needs a portion, politeness marker, or explicit constraints.
# Full matches intentionally exclude subjects, predicates and surrounding narrative.
MEAL = re.compile(
    r"(?:(?:a|an|one) )?(?:(?:vegetarian|veg|jain|eggetarian|nonveg|light|spicy|mild|"
    r"healthy|chinese|south indian|north indian) )*(?:lunch|dinner|breakfast|food|meal|dessert|something spicy|kuch teekha)"
    r"(?P<limits>(?:(?:,? )(?:without [a-z]+|[a-z]+[ -]free|i am allergic to [a-z]+|"
    r"(?:under |below |within |in )?₹?\d+(?: ke andar| min(?:utes?)?(?: mein)?)?|please))+)$"
)
REFERENCE = re.compile(r"\b(?:it|that|this|isko|one|wala|option|number|selected)\b")
HINDI_ADD = re.compile(r"(?:[\w ]+ )?(?:add|daal) (?:kar )?do")
VAGUE = re.compile(
    r"(?:(?:get|give|show|bring) me |i want )?(?:something|anything|kuch)(?: (?:nice|good|great|tasty|delicious|accha|acha))?[?]?"
)


@dataclass(frozen=True)
class Decision:
    operation: str | None
    reason: str


def ticket(t):
    if MEAL.fullmatch(t):
        return True
    for name in FOOD.finditer(t):
        before = t[: name.start()].strip()
        after = t[name.end() :].strip()
        if not before and re.fullmatch(rf"(?:for {NUMBER}(?: please)?|please)", after):
            return True
        if re.fullmatch(NUMBER, before) and after == "please":
            return True
    return False


# Distinguish a cart operation from support requests and other destinations.
NON_CART = re.compile(
    r"\b(?:wish[ -]?lists?|favou?rites?|bookmarks?|reminders?|saved items|"
    r"shopping list|watchlist|refunds?|reimbursements?|complaints?|receipts?|"
    r"invoices?|order history|order record|order confirmation)\b"
)
DEFER = re.compile(
    r"\b(?:once|until|upon|pending|subject to|provided that|unless|"
    r"only (?:when|on|with)|ask me|check with me|hold off|"
    r"confirm (?:with me|first)|let me confirm|jab tak)\b"
)
# Never silently drop an item simply because the catalogue parser did not
# recognize it. Exclusions and ordinary filter clauses do not name items.
JOIN = re.compile(r"\s+(?:and|aur|plus|with|or|ya)\s+|,\s*(?!\d)|\s*[+&;]\s*")
FILTER_CLAUSE = re.compile(
    r"^(?:no|without|exclude|avoid|under|below|within|max|up to|"
    r"i am|i'm|my budget|budget|please|in \d+|rated|less than|"
    r"that arrives|arrives|deliver in|only|mild|spicy|light|veg|jain)\b"
)


def incomplete_request(target, fields):
    parts = JOIN.split(target)
    if len(parts) < 2 or not FOOD.search(target):
        return False
    parsed_items = len(fields.get("requested_items", [])) or int(
        bool(fields.get("dish_name"))
    )
    dish_parts = 0
    for i, part in enumerate(parts):
        part = part.strip(" ?.")
        if not part or part == "please":
            continue
        if FILTER_CLAUSE.match(part) and not FOOD.search(part):
            continue
        if re.match(r"^(?:no|without|exclude|avoid|i am allergic to)\b", part):
            continue
        if fields.get("excluded_allergens") and re.fullmatch(TAGS, part):
            continue
        if FOOD.search(part):
            dish_parts += 1
        elif i or any(FOOD.search(p) for p in parts[1:]):
            return True
    return dish_parts > parsed_items


def decide(t, state, fields):
    """Read only the user's words, independently extracted slots and local references."""
    if NON_CART.search(t):
        return Decision(None, "non_cart_destination")
    if DEFER.search(t):
        return Decision(None, "deferred_request")
    if (
        NEGATIVE.search(t)
        or CONDITIONAL.search(t)
        or re.search(
            r"\b(?:should|could|might|can|would) (?!you )",
            t.replace("i would like", ""),
        )
    ):
        return Decision(None, "negative_or_conditional")
    if REPORTED.search(re.sub(r"^i(?: would|'d) like ", "", t)):
        return Decision(None, "reported_or_preference")
    if VAGUE.fullmatch(t):
        return Decision(None, "underspecified")
    request = re.sub(r"^(?:i would like|would you) ", "", t)
    if info(request) or re.search(
        r"\b(?:can i|how|what|price|cost|afford|know|is there|suggest|about|recommendations?|recipes?|menus?|ideas?|ingredients?|reviews?|calories|nutrition|opinions?|details|instructions?|photos?|pictures?|examples?|advice)\b",
        t,
    ):
        return Decision(None, "information")
    if quantity_edit(t):
        return Decision("update_quantity", "explicit_quantity")
    command = DIRECT.fullmatch(t)
    if command:
        verb, target = command["verb"], command["target"]
        if re.match(r"(?:to |no |neither |anything but )", target):
            return Decision(None, "unverified_target")
        if verb in ("remove", "delete"):
            return Decision("remove_item", "explicit_removal")
        if (
            verb in ("replace", "swap")
            or verb.startswith("make ")
            and fields.get("previous_result_reference") == "milder"
        ):
            return Decision("replace_item", "explicit_replacement")
        if verb.startswith(("make ", "set", "change", "isko")):
            return Decision(None, "ambiguous_quantity")
        if re.match(
            r"(?:status|history|details|tracking|summary|number|was|is|has|of|to know|to see|information|a recommendation)\b",
            target,
        ):
            return Decision(None, "information")
        # An exclusion such as "no peanuts" does not settle a dish choice.
        if re.search(r"\b(?:or|ya)\b", target) and (
            len(FOOD.findall(target)) > 1 or not fields.get("excluded_allergens")
        ):
            return Decision(None, "ambiguous_choice")
        if fields.get("selected_option_index") and any(
            not FILTER_CLAUSE.match(part)
            and not (fields.get("excluded_allergens") and re.fullmatch(TAGS, part))
            for part in JOIN.split(target)[1:]
        ):
            return Decision(None, "incomplete_request")
        if incomplete_request(target, fields):
            return Decision(None, "incomplete_request")
        if fields.get("requested_items"):
            return Decision("add_multiple_items", "explicit_batch")
    elif HINDI_ADD.fullmatch(t):
        if incomplete_request(t, fields):
            return Decision(None, "incomplete_request")
    elif ticket(t):
        return Decision("add_item", "constrained_meal_request")
    else:
        return Decision(
            None, "pending_clarification" if state.pending else "no_action_request"
        )

    if (
        fields.get("selected_option_index")
        or fields.get("previous_result_reference") == "selected"
        or (fields.get("sorting_preference") and REFERENCE.search(t))
    ):
        if not state.options:
            return Decision(None, "missing_list")
        index = fields.get("selected_option_index")
        if index and index > len(state.options):
            return Decision(None, "unknown_option")
        if not (index or fields.get("sorting_preference") or state.selected):
            return Decision(None, "ambiguous_reference")
        return Decision("add_item", "explicit_reference")
    if (
        any(
            fields.get(k)
            for k in (
                "dish_name",
                "restaurant_reference",
                "cuisine",
                "minimum_spice_level",
                "maximum_spice_level",
            )
        )
        or re.search(r"\b(meal|lunch|breakfast|dinner|food|items)\b", t)
        or (
            fields.get("dietary_preference")
            and re.search(r"\b(something|anything)\b", t)
        )
    ):
        return Decision("add_item", "explicit_order")
    return Decision(None, "missing_target")
