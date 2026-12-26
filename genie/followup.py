"""Finite, local dialogue controls. Only complete commands can grant edit authority."""

import re
from dataclasses import dataclass

from .language import CUISINES, FOOD, NUMBER, ORDINALS, number
from .schema import Plan


@dataclass(frozen=True)
class Command:
    """Internal controls that a model cannot propose."""

    intent: str
    mode: str
    value: str | int | list[int] | None = None
    language: str = "en"


def controls(t, state):
    q = t.rstrip(" ?!.")
    # An enquiry is read-only even if it quotes an imperative or lacks punctuation.
    enquiry = "?" in t or re.search(
        r"\b(how|what|where|can|could|would|should|if|when|possible|explain|help|tell me|instructions|steps|policy|kaise|kese|kaisa|kya|kab|sakta|sakti|batao|hoga|process|allowed|way to|window|guide)\b",
        q,
    )
    if re.search(r"\bcancel(?:ling|ing|lation|led|ed)?\b", q) and enquiry:
        return Command("track_order", "eligibility")
    if enquiry and re.search(r"\b(remove|delete|hata\w*|nikaal\w*)\b", q):
        return Command("general_food_question", "remove_help")
    if re.search(
        r"\b(usual|normally order|regular order|aksar|roz wala|hamesha)\b", q
    ) and (enquiry or re.search(r"\b(show|check|mera|meri|dikhao)\b", q)):
        return Command("history", "usual_info")
    if re.fullmatch(r"reorder this (?:meal|order)", t):
        return Command("reorder", "specific")
    if re.fullmatch(r"(?:mera )?order cancel kar do", t):
        return Command("cancel_order", "current")
    if m := re.fullmatch(r"set cart line ([1-9]\d?) to (\d{1,2})", t):
        return Command("update_quantity", "cart_line", [int(m[1]), int(m[2])])
    if m := re.fullmatch(
        rf"({NUMBER}) (?:nahi|nhi),? ({NUMBER}) hi (?:rakho|rakhna)", t
    ):
        return Command(
            "update_quantity", "correct_amount", [number(m[1]), number(m[2])]
        )
    if re.fullmatch(
        r"(?:start (?:a )?(?:fresh|new) search|reset (?:search|temporary (?:filters|preferences))|clear (?:my )?(?:search )?filters|start over)",
        t,
    ):
        return Command("reset_search", "reset")
    if re.fullmatch(
        r"(?:forget|clear) (?:my )?(?:saved |learned )?(?:food )?preferences", t
    ):
        return Command("preferences", "forget")
    if re.fullmatch(
        r"(?:what (?:are my preferences|do you remember about me)|show (?:my )?(?:saved )?(?:food )?preferences)",
        q,
    ):
        return Command("preferences", "inspect")
    if m := re.fullmatch(
        rf"(?:remember (?:that )?i (?:prefer|like)|save my preference for) (mild|spicy|{CUISINES})(?: food| cuisine)?",
        t,
    ):
        return Command("preferences", "save", m[1])
    if m := re.fullmatch(
        r"i (?:really )?liked (?:the )?(.+?) i ordered(?: earlier| last time)?", t
    ):
        if dish := FOOD.fullmatch(m[1]):
            return Command("preferences", "liked", dish[1])
    if re.fullmatch(
        r"(?:what do i usually (?:order|eat)|show (?:me )?my favou?rite (?:food|dishes|meals)|what are my favou?rite dishes)",
        q,
    ):
        return Command("history", "frequent")
    if re.fullmatch(
        r"(?:what did i (?:order|have)|show (?:me )?my orders?)(?: yesterday| last time)?",
        q,
    ):
        return Command("history", "yesterday" if "yesterday" in t else "latest")
    if re.fullmatch(r"(?:order (?:my )?usual(?: meal| order)?|my usual)", t):
        return Command("reorder", "usual")
    if re.fullmatch(
        r"(?:same as last time|reorder (?:my )?(?:last|previous) (?:order|meal)|repeat (?:my )?(?:last )?order|reorder|pich[lch]+i baar wala order karna hai)",
        t,
    ):
        return Command("reorder", "latest")
    if re.fullmatch(
        r"(?:where(?:'s| is) my order|track (?:my |the )?(?:latest|last) order|has (?:the restaurant|it) accepted (?:it|my order)|mera order kah+a+n? hai|can i (?:still )?cancel(?: my order)?)",
        q,
    ) or (q == "how long will it take" and state.last_order and not state.last_dish):
        return Command("track_order", "eligibility" if "cancel" in q else "latest")
    if re.fullmatch(r"(?:please )?cancel (?:the |my )?(?:latest|last) order", t):
        return Command("cancel_order", "latest")
    if re.fullmatch(
        r"(?:how much (?:will|does) (?:it|this|my bag) cost(?: now)?|what(?:'s| is) (?:the |my )?(?:cart |bag )?total(?: now)?|kitne ka padega|pehle total batao|total batao)",
        q,
    ):
        return Plan(
            intent="view_cart",
            language="hinglish" if "batao" in t or "padega" in t else "en",
        )
    if re.fullmatch(
        r"(?:undo(?: (?:my |the )?last (?:cart )?(?:edit|change|addition))?|undo that)",
        t,
    ):
        return Command("undo", "restore")
    if re.fullmatch(r"(?:keep|use|stick (?:to|with)) (?:the )?same restaurant", t):
        return Command("refine", "restaurant")
    if re.fullmatch(
        r"(?:forget|remove|drop) (?:the |my )?cuisine(?: restriction| filter)?", t
    ):
        return Command("refine", "forget_cuisine")
    if m := re.fullmatch(r"(?:exclude|leave out|skip|avoid) (.+)", t):
        if dish := FOOD.fullmatch(m[1]):
            if dish[1] in (
                "paneer",
                "dosa",
                "biryani",
                "idli",
                "chicken",
                "rice",
                "noodles",
            ):
                return Command("refine", "exclude", dish[1])
    if re.fullmatch(r"keep (?:everything else|the rest) unchanged", t):
        return Command("view_cart", "unchanged")
    if m := re.fullmatch(
        rf"remove (?:the )?(first|second) (?:dish|item) and make (?:the )?other(?: one)? ({NUMBER})",
        t,
    ):
        return Command(
            "edit_cart", "compound", number(m[2]) if m[1] == "first" else -number(m[2])
        )
    if re.fullmatch(
        r"(?:swap|replace) (?:both|all)(?: of)?(?: these| items| dishes)?", t
    ):
        return Command("replace_item", "multiple")
    if re.fullmatch(r"(?:remove|delete) (?:the )?(?:most )?expensive (?:dish|item)", t):
        return Command("remove_item", "expensive")
    if re.fullmatch(
        r"(?:set|change|adjust)(?: the)? quantity(?: to)?|make (?:it|that)", t
    ):
        return Command("update_quantity", "missing")
    if re.fullmatch(
        r"(?:make (?:it|that)|(?:set|change)(?: the quantity)? to) (?:zero|-\d+|0|\d{3,})",
        t,
    ):
        return Command("update_quantity", "invalid")
    if re.fullmatch(r"i (?:don't|do not|dont) want (?:this|it)(?: anymore)?", t):
        return Command("clarify", "unwanted")
    if state.pending and state.followup:
        if state.followup.get("mode") == "quantity" and re.fullmatch(NUMBER, t):
            return Command("update_quantity", "answer", number(t))
        if state.followup.get("mode") == "remove" and (dish := FOOD.fullmatch(t)):
            return Command("remove_item", "remove_target", dish[1])
        if state.followup.get("mode") == "target" and (dish := FOOD.fullmatch(t)):
            return Command("update_quantity", "target", dish[1])
        if state.followup.get("mode") == "switch" and re.fullmatch(
            r"(?:yes[, ]+)?switch (?:the )?restaurant(?:s)?", t
        ):
            return Command("replace_item", "switch")
    return None


def normalize_followup(t, state):
    """Map bounded variants to existing grammar without turning consent into a command."""
    q = t.rstrip("?")
    if re.fullmatch(r"(?:actually[,]? )?(?:just|only) " + NUMBER, t):
        return "make it " + t.split()[-1]
    if m := re.fullmatch(rf"({NUMBER}) hi (?:rakhna|rakho)", t):
        return "isko " + m[1] + " kar do"
    if re.fullmatch(
        r"(?:isko|ise) (?:cart|bag) (?:mein|me) (?:daal|dal|add)(?: kar)? do", t
    ):
        return "add it"
    if m := re.fullmatch(r"(.+?) (?:hata|hataa|nikal) do", t):
        if FOOD.fullmatch(m[1]):
            return "remove " + m[1]
    if m := re.fullmatch(
        r"(peanuts?|groundnuts?|milk|dairy|gluten|soy|eggs?|nuts?) (?:bilkul )?(?:nahi|nhi) hona chahiye",
        t,
    ):
        return "dikhao without " + m[1]
    if re.fullmatch(r"(?:kuch aur|aur|doosre) dikhao", t):
        return "different dikhao"
    if re.fullmatch(r"(?:thoda )?kam (?:spicy|teekha)", t):
        return "kam spicy dikhao"
    if re.fullmatch(
        r"(?:i want )?(?:something|anything) similar(?: but)? (?:without|with no) .+", q
    ):
        return "show " + q.removeprefix("i want ").replace("with no ", "without ")
    if re.fullmatch(r"(?:make (?:it|that)|something) cheaper", q):
        return "show something cheaper"
    if (
        re.fullmatch(r"(?:mild|spicy|light|vegetarian|jain)(?: please)?", q)
        and state.pending
    ):
        return "show " + q + " food"
    if re.fullmatch(r"jaldi (?:aane|ane) wala dikhao", q):
        return "which is fastest" if state.options else "jaldi dikhao"
    if re.fullmatch(r"(?:sirf|only) (?:veg|jain|vegetarian) options dikhao", q):
        return t.replace("sirf ", "").replace("only ", "")
    if m := re.fullmatch(r"change (.+?) to (?:an? )?(.+)", t):
        if FOOD.fullmatch(m[1].removeprefix("the ")) and FOOD.fullmatch(m[2]):
            return "replace " + m[1] + " with " + m[2]
    if re.fullmatch(
        r"(?:i am|i'm) (?:very )?hungry|what can i order (?:right )?now", q
    ):
        return "suggest food"
    return t


def reference(t, s, m):
    """Resolve exact local references independently of cloud slots."""
    question = t.endswith("?")
    q = t.rstrip("?")
    words = "|".join(ORDINALS)
    token = rf"(?:{words}|last|{NUMBER})"

    def index(x):
        if x == "last":
            return len(s.options)
        return ORDINALS[x] if x in ORDINALS else number(x)

    def valid(x):
        return 1 <= x <= len(s.options)

    def unclear(method):
        s.selected = None
        s.compared = []
        m.update(
            authorization_decision="denied",
            reference_method=method,
            policy_override_reason="ambiguous_reference",
        )
        return Command("clarify", "reference")

    if pair := re.fullmatch(
        rf"compare (?:the )?(?:option )?({token})(?: one)? (?:and|with|vs) (?:the )?(?:option )?({token})(?: one)?",
        q,
    ):
        a, b = map(index, pair.groups())
        if a == b or not valid(a) or not valid(b):
            return unclear("pair")
        s.compared = [a, b]
        s.selected = None
        m["reference_method"] = "pair"
        return Command("compare", "pair")
    add = re.match(r"^(?:please )?(?:add|order) ", q)
    if add and question:
        return None
    body = q[add.end() :] if add else q
    if not add:
        body = re.sub(
            r"^(?:which (?:one )?is |show me |pick |select |choose )", "", body
        )
    amount = None
    if portions := re.fullmatch(
        rf"({NUMBER}) of (?:the )?({words}|last)(?: option| one)", body
    ):
        amount = number(portions[1])
        body = portions[2]
    body = body.removeprefix("the ")
    method = "ordinal"
    idx = None
    if ref := re.fullmatch(
        rf"(?:option number |number )?({words}|last)(?: one| option)?|option number ({NUMBER})",
        body,
    ):
        idx = index(ref[1] or ref[2])
    elif re.fullmatch(
        r"(?:that one|this one|same as before|one you (?:suggested|showed) earlier|it)",
        body,
    ):
        if not s.options:
            return unclear("selected")
        idx = s.selected
        method = "selected"
        if "earlier" in body or "before" in body:
            if len(s.previous) == 1:
                idx = next(
                    (i["option"] for i in s.options if i["id"] == s.previous[0]["id"]),
                    None,
                )
            elif s.previous:
                idx = None
    elif ref := re.fullmatch(
        r"(cheaper|faster|least spicy|mildest|spiciest|cheapest|fastest|highest[ -]rated)(?: (?:one|option))?(?: of (?:those two|these|them))?",
        body,
    ):
        method = {
            "cheaper": "price",
            "cheapest": "price",
            "faster": "eta_minutes",
            "fastest": "eta_minutes",
            "highest rated": "rating",
            "highest-rated": "rating",
        }.get(ref[1], "spice_level")
        options = s.options
        if "those two" in body or ref[1] in ("cheaper", "faster") and s.compared:
            if len(s.compared) != 2:
                return unclear("pair")
            options = [s.options[i - 1] for i in s.compared]
        if not options:
            return unclear(method)
        best = (
            max if ref[1] in ("spiciest", "highest-rated", "highest rated") else min
        )(d[method] for d in options)
        winners = [d["option"] for d in options if d[method] == best]
        if len(winners) > 1:
            if add:
                return unclear("tie")
            s.selected = None
            m["reference_method"] = "tie"
            return Command("compare", "tie", winners)
        idx = winners[0]
    elif named := re.fullmatch(r"(other )?(.+?)(?: one| option)", body) or re.fullmatch(
        r"(other )(.+)", body
    ):
        if not FOOD.fullmatch(named[2]):
            return None
        if named[1] and not s.selected:
            return unclear("other")
        choices = [
            d["option"]
            for d in s.options
            if named[2] in d["name"].lower()
            and (not named[1] or d["option"] != s.selected)
        ]
        if len(choices) != 1:
            return unclear("name")
        idx = choices[0]
        method = "name"
    else:
        return None
    if not idx or not valid(idx):
        return unclear(method)
    m["reference_method"] = method
    if add:
        m["authorization_decision"] = "pending_cart"
    return Plan(
        intent="add_item"
        if add
        else "select"
        if method in ("ordinal", "selected", "name")
        else "compare",
        selected_option_index=idx,
        quantity=amount,
    )
