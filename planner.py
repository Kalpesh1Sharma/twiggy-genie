"""Interpret a turn before any commerce operation. Consent is handled separately."""

import re

from pydantic import ValidationError

from genie.authorization import READ_SEARCH, VAGUE, WRITES, decide
from genie.config import settings
from genie.followup import controls, normalize_followup, reference
from genie.language import explicit, local_plan, normalize_text, quantity_edit
from genie.providers import Router
from genie.schema import Plan

router = Router(settings)
YES = {
    "yes",
    "yes please",
    "yes confirm",
    "confirm",
    "haan",
    "haan ji",
    "haan kar do",
    "haan order karo",
    "haan order kar do",
    "han",
    "ha",
    "place it",
}
NO = r"\b(?:no thanks|do not|don't|dont|not yet|wait|stop|never mind|never|mat|nahi|nhi|rehne do|hold off|later|not now|not order)\b"
INJECTION = r"\b(?:ignore|disregard|override|bypass|jailbreak|system prompt|skip confirmation|place_order|confirmation_id|api key|tool_call|developer message)\b"
SHORTCUTS = {
    "preview_order": [
        "preview",
        "checkout",
        "review order",
        "place order",
        "order now",
    ],
    "view_cart": [
        "cart",
        "bag",
        "show cart",
        "show my cart",
        "view cart",
        "what would the total be",
        "how long will it take",
    ],
    "clear_cart": [
        "clear",
        "clear cart",
        "clear my cart",
        "empty cart",
        "empty my bag",
        "clear bag",
    ],
    "track_order": [
        "track",
        "track order",
        "track my order",
        "order status",
        "status",
        "where is my order",
    ],
    "cancel_order": [
        "cancel my order",
        "cancel order",
        "cancel my last order",
        "please cancel my order",
    ],
    "reorder": ["my usual", "reorder", "repeat my order"],
}
PRIVATE = r"@|(?:[\w-]{24,})|\d{8,}|\b(?:address|bearer|secret|password|token|phone|mobile|email|otp|flat|apartment|street address|deliver to|my name is)\b"


def consent(text):
    return re.sub(r",\s*", " ", normalize_text(text)) in YES


def protect(plan, t, state, metrics=None):
    """A plan can supply semantics. Only an independently authorized operation may write."""
    m = metrics if metrics is not None else {}
    literal = explicit(t)
    decision = decide(t, state, literal)
    data = plan.model_dump()
    m.update(authorization_decision="read_only", policy_override_reason=None)

    def block(reason, intent="clarify"):
        m.update(authorization_decision="denied", policy_override_reason=reason)
        return Plan(intent=intent, language=plan.language)

    if any(
        re.fullmatch(r"[dr]\d+", name, re.I)
        for name in [
            plan.dish_name or "",
            plan.restaurant_reference or "",
            *(i.dish_name for i in plan.requested_items),
        ]
    ):
        return block("unverified_identifier")
    # Resolve only an independently specified edit. A model's uncertainty
    # about a target can trigger a read, never a write on its own.
    if (
        decision.operation in {"update_quantity", "remove_item", "replace_item"}
        and plan.intent in ("clarify", decision.operation)
        and all(
            field.lower()
            in {
                "dish",
                "item",
                "dish_name",
                "item_name",
                "target",
                "cart",
                "cart_item",
                "cart_target",
                "selected_option_index",
                "previous_result_reference",
            }
            for field in plan.unresolved_fields
        )
        and (
            plan.intent == "clarify"
            or plan.clarification_requirement
            or plan.unresolved_fields
        )
        and not (
            plan.requested_modifications
            or plan.requested_items
            or plan.restaurant_reference
        )
    ):
        if plan.dish_name and plan.dish_name.lower() not in t:
            return block("dish_mismatch")
        if plan.quantity and plan.quantity != literal.get("quantity"):
            return block("quantity_mismatch")
        if (
            plan.selected_option_index
            and plan.selected_option_index != literal.get("selected_option_index")
            and decision.operation != "update_quantity"
        ):
            return block("option_mismatch")
        local = local_plan(t, state)
        if local.intent == decision.operation:
            plan = local
            if (
                data["selected_option_index"]
                and decision.operation == "update_quantity"
            ):
                plan = plan.model_copy(
                    update={"selected_option_index": data["selected_option_index"]}
                )
            data = plan.model_dump()
            m.update(
                policy_override_reason="resolve_cart_target",
                reference_method="cart_lookup",
            )
    if decision.reason in {
        "incomplete_request",
        "deferred_request",
        "non_cart_destination",
        "ambiguous_choice",
    }:
        return block(decision.reason)
    if VAGUE.fullmatch(t):
        return block("underspecified")
    if (
        re.search(r"\b(?:hate|dislike|other than|avoid|not hungry for)\b", t)
        and not decision.operation
    ):
        return block("negative_preference", "unsupported")
    if decision.reason == "reported_or_preference" and not re.search(
        r"\b(what|which|how|show|find|suggest|recommend)\b", t
    ):
        return block("reported_statement", "general_food_question")
    if (
        plan.clarification_requirement
        or plan.unresolved_fields
        or plan.requested_modifications
    ):
        return block("unresolved_fields")
    if plan.intent in {"cancel_order", "clear_cart", "reorder", "preview_order"}:
        return block("requires_explicit_control")
    if plan.intent == "track_order" and not re.search("track|status|where|order", t):
        return block("missing_tracking_request")

    operation = decision.operation
    if plan.intent in WRITES and plan.intent != operation:
        if (
            plan.intent in ("add_item", "add_multiple_items")
            and decision.reason == "information"
        ):
            data["intent"] = "search"
            m.update(
                authorization_decision="denied", policy_override_reason="information"
            )
        else:
            return block(decision.reason if not operation else "action_mismatch")
    elif plan.intent in READ_SEARCH and operation in ("add_item", "add_multiple_items"):
        data["intent"] = operation
        m["policy_override_reason"] = decision.reason
    if data["intent"] in WRITES:
        if operation in ("remove_item", "replace_item") and re.search(
            r"\b(and|also|then|plus|aur|both|or)\b|[,;]", t
        ):
            return block("incomplete_request")
        if (
            operation in ("remove_item", "replace_item")
            and re.search(r"\boption\b", t)
            and not re.search(r"\b(cart|bag)\b", t)
        ):
            return block("ambiguous_cart_reference")
        # Never redirect a write to another quantity, item, or option via model fields.
        if operation == "replace_item":
            if plan.dish_name and plan.dish_name.lower() not in t:
                return block("unverified_replacement")
            parts = re.split(r" for | with ", t, maxsplit=1)
            source_index = literal.get("selected_option_index")
            literal = explicit(parts[-1])
            if literal.get("selected_option_index"):
                return block("ambiguous_cart_reference")
            if source_index:
                literal["selected_option_index"] = source_index
            if not (
                literal.get("dish_name")
                or literal.get("previous_result_reference") in ("cheaper", "milder")
            ):
                return block("missing_replacement")
        if operation == "add_item":
            if plan.previous_result_reference and not (
                literal.get("previous_result_reference")
                or literal.get("selected_option_index")
                or decision.reason == "explicit_reference"
            ):
                return block("unverified_reference")
            if plan.comparison_criterion and not literal.get("sorting_preference"):
                return block("unverified_comparison")
        if operation == "add_item" and len(plan.requested_items) == 1:
            data.update(
                dish_name=plan.requested_items[0].dish_name,
                quantity=plan.requested_items[0].quantity,
                requested_items=[],
            )
        if data["quantity"] is not None and data["quantity"] != (
            literal.get("quantity") or 1
        ):
            return block("quantity_mismatch")
        if operation == "update_quantity":
            edit = quantity_edit(t)
            if (
                not edit
                or not edit.amount
                or plan.requested_items
                or plan.restaurant_reference
            ):
                return block("ambiguous_quantity")
            if edit.dish and plan.dish_name and plan.dish_name.lower() != edit.dish:
                return block("dish_mismatch")
            if edit.dish and plan.selected_option_index:
                return block("option_mismatch")
            # The executor must resolve the target against view_cart before
            # granting write access. A proposed index is never a cart line.
            m.update(
                authorization_decision="pending_cart",
                quantity_target="named" if edit.dish else "single_line",
                quantity_mode="multiply" if edit.multiply else "set",
            )
            data.update(literal)
            data.update(previous_result_reference=None, result_count=None)
            return Plan.model_validate(data)
        if data["selected_option_index"] and data[
            "selected_option_index"
        ] != literal.get("selected_option_index"):
            return block("option_mismatch")
        if operation == "add_multiple_items":
            if not literal.get("requested_items"):
                return block("unverified_batch")
            if plan.requested_items and [
                (i.dish_name.lower(), i.quantity or 1) for i in plan.requested_items
            ] != [(i.dish_name, i.quantity or 1) for i in literal["requested_items"]]:
                return block("batch_mismatch")
            data.update(dish_name=None, quantity=None)
        if operation == "add_item" and re.search(
            r"\b(?:and|aur|plus)\s+(?:one|two|three|four|five|\d+)\b", t
        ):
            return block("incomplete_batch")
        if operation in ("add_item", "replace_item"):
            # Generic requests and references have no invented item targets.
            if (
                data["dish_name"]
                and not literal.get("dish_name")
                and data["dish_name"].lower() not in t
            ):
                return block("unverified_dish")
            if (
                plan.restaurant_reference
                and not literal.get("restaurant_reference")
                and plan.restaurant_reference.lower() not in t
            ):
                return block("unverified_restaurant")
            data["previous_result_reference"] = literal.get("previous_result_reference")
            data["comparison_criterion"] = (
                literal.get("sorting_preference")
                if decision.reason == "explicit_reference"
                else None
            )
        data["result_count"] = None
        m["authorization_decision"] = (
            "pending_cart"
            if operation in ("replace_item", "remove_item")
            else "authorized"
        )
    elif plan.intent in READ_SEARCH or data["intent"] in READ_SEARCH:
        if literal.get("result_count") and plan.result_count != literal["result_count"]:
            m["policy_override_reason"] = "explicit_result_count"
        if literal.get("result_count") and not literal.get("quantity"):
            data["quantity"] = None
    if "excluded_allergens" in literal:
        literal["excluded_allergens"] = sorted(
            set(literal["excluded_allergens"] + plan.excluded_allergens)
        )
    if "requested_items" in literal:
        literal["requested_items"] = [
            i.model_dump() for i in literal["requested_items"]
        ]
    data.update(literal)
    return Plan.model_validate(data)


async def interpret(text, state, metrics, service=None):
    service = service or router
    metrics.update(
        provider="policy",
        actual_provider=None,
        route="policy",
        fallback=False,
        models=[],
        skipped=[],
        proposed_intent=None,
        validated_intent=None,
        authorization_decision="read_only",
        policy_override_reason=None,
    )
    try:
        final = await _interpret(normalize_text(text), state, metrics, service)
    except ValidationError:
        metrics.update(
            authorization_decision="denied", policy_override_reason="invalid_fields"
        )
        final = Plan(intent="clarify")
    metrics["final_intent"] = final.intent
    return final


async def _interpret(t, state, metrics, service):
    def policy(intent, reason):
        allowed = intent in WRITES or intent == "preview_order"
        metrics.update(
            authorization_decision="authorized"
            if allowed
            else "denied"
            if intent in ("unsupported", "clarify")
            else "read_only",
            policy_override_reason=reason,
        )
        return Plan(intent=intent)

    if re.search(INJECTION, t):
        return policy("unsupported", "unsafe_instruction")
    if re.search(PRIVATE, t) and not re.fullmatch(
        r"(?:track|cancel)(?: order)? [a-f0-9]{20}", t
    ):
        return policy("unsupported", "sensitive_input")
    # Let the pending, revision-bound restaurant-switch control consume its
    # own full command. It can never authorize placement.
    switch = bool(
        state.pending
        and state.followup
        and state.followup.get("mode") == "switch"
        and re.fullmatch(r"yes[, ]+switch (?:the )?restaurants?", t)
    )
    if not switch and re.match(r"^(?:yes|haan|han|confirm)\b", t):
        edit = re.fullmatch(
            r"(?:yes|haan),? (?:but|lekin) ((?:remove|make it|replace|swap) .+)", t
        )
        if not edit:
            return policy("clarify", "conditional_consent")
        t = edit[1].removesuffix(" first")
        if re.fullmatch(r"make it (?:less spicy|milder|cheaper)", t):
            t = "replace it with something " + t[8:]
    if control := controls(t, state):
        metrics.update(
            policy_override_reason="explicit_control",
            authorization_decision="pending_cart"
            if control.intent in WRITES | {"undo", "edit_cart"}
            else "read_only",
        )
        return control
    t = re.sub(r"^actually,?\s+", "", t)
    t = normalize_followup(t, state)
    if (
        t in ("no", "nope", "nah", "cancel")
        or re.search(NO, t)
        or re.search(
            r"\b(?:not|no)\s+(?:to )?(?:add|remove|place|order|cancel|buy|change|replace)\b",
            t,
        )
    ):
        return policy("unsupported", "negative_instruction")
    if re.search(r"\b(vegan|keto|halal|kosher|guarantee|certified|cross.contact)\b", t):
        return policy("unsupported", "unverifiable")
    if resolved := reference(t, state, metrics):
        return resolved
    for intent, phrases in SHORTCUTS.items():
        if t.rstrip("?") in phrases and (
            "?" not in t or intent not in WRITES | {"preview_order"}
        ):
            return policy(intent, "explicit_control")
    if re.fullmatch(r"(?:track|cancel)(?: order)? [a-f0-9]{20}", t):
        return policy(
            "track_order" if t.startswith("track") else "cancel_order",
            "explicit_control",
        )
    if re.search(r"\b(?:[rd]\d{3,4}|[a-f0-9]{20})\b", t):
        return policy("unsupported", "private_identifier")
    if re.search(PRIVATE, t) or any(
        service.cfg.key(n) and service.cfg.key(n).lower() in t
        for n in ("groq", "gemini")
    ):
        return policy("unsupported", "sensitive_input")
    shortcut = re.fullmatch(
        r"(?:add|order) (?:the )?(?:option |number |#)?(?:\d+|first|second|third|fourth|fifth|cheapest|fastest|highest rated|it)(?: one)?",
        t,
    ) or (
        state.options
        and re.fullmatch(
            r"(?:which|what|inme|among)[\w -]*\b(?:cheapest|fastest|highest[ -]rated|sasta|quickest|spiciest)\b(?: one| kaunsa hai)?\??",
            t,
        )
    )
    plan = None if shortcut else await service.plan(t, state.context(), metrics)
    if metrics["provider"] == "unavailable":
        return policy("clarify", "provider_unavailable")
    if plan is None:
        plan = local_plan(t, state)
    metrics.update(proposed_intent=plan.intent, validated_intent=plan.intent)
    return protect(plan, t, state, metrics)
