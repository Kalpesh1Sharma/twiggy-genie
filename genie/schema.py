"""Only proposals. This vocabulary deliberately contains no purchase operation."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Intent = Literal[
    "greet",
    "browse",
    "search",
    "recommend",
    "compare",
    "filter_previous_results",
    "select",
    "add_item",
    "add_multiple_items",
    "update_quantity",
    "remove_item",
    "replace_item",
    "clear_cart",
    "view_cart",
    "preview_order",
    "track_order",
    "cancel_order",
    "reorder",
    "clarify",
    "general_food_question",
    "unsupported",
]
Criterion = Literal["price", "eta_minutes", "rating", "spice_level", "value"]
Label = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[\w .()'-]+$")]
Quantity = Annotated[int, Field(ge=1, le=99)]
Money = Annotated[int, Field(ge=1, le=100000)]
Spice = Annotated[int, Field(ge=1, le=5)]


class Proposal(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_strip_whitespace=True,
        hide_input_in_errors=True,
    )


class Item(Proposal):
    dish_name: Label
    quantity: Quantity | None = None


class Plan(Proposal):
    intent: Intent
    requested_items: list[Item] = Field(default_factory=list, max_length=6)
    dish_name: Label | None = None
    restaurant_reference: Label | None = None
    cuisine: Label | None = None
    city: Label | None = None
    dietary_preference: Literal["veg", "nonveg", "eggetarian", "jain"] | None = None
    excluded_allergens: list[Label] = Field(default_factory=list, max_length=10)
    excluded_ingredients: list[Label] = Field(default_factory=list, max_length=10)
    minimum_spice_level: Spice | None = None
    maximum_spice_level: Spice | None = None
    minimum_rating: float | None = Field(None, ge=0, le=5)
    maximum_price_per_item: Money | None = None
    maximum_total_budget: Money | None = None
    maximum_delivery_minutes: int | None = Field(None, ge=1, le=1440)
    quantity: Quantity | None = None
    result_count: int | None = Field(None, ge=1, le=10)
    number_of_people: Quantity | None = None
    previous_result_reference: (
        Literal["list", "selected", "different", "cheaper", "milder"] | None
    ) = None
    selected_option_index: int | None = Field(None, ge=1, le=10)
    comparison_criterion: Criterion | None = None
    sorting_preference: Criterion | None = None
    requested_modifications: list[Label] = Field(default_factory=list, max_length=4)
    clarification_requirement: bool = False
    unresolved_fields: list[Label] = Field(default_factory=list, max_length=5)
    language: Literal["en", "hinglish"] = "en"

    @model_validator(mode="after")
    def coherent(self):
        if (self.minimum_spice_level or 1) > (self.maximum_spice_level or 5):
            raise ValueError("Conflicting spice levels")
        if self.intent == "add_multiple_items" and (
            len(self.requested_items) < 2 or self.quantity or self.selected_option_index
        ):
            raise ValueError("Provide separate items with quantities")
        if self.intent == "add_item" and len(self.requested_items) > 1:
            raise ValueError("Ambiguous item")
        if self.intent == "update_quantity" and not self.quantity:
            raise ValueError("Missing quantity")
        if self.intent in {"clear_cart", "cancel_order", "reorder"} and (
            self.requested_items
            or self.dish_name
            or self.quantity
            or self.selected_option_index
        ):
            raise ValueError("Unexpected target")
        return self


def wire_schema(provider: str) -> dict:
    """Inline nested definitions. Groq strict requires every key. Validate bounds locally."""
    schema = Plan.model_json_schema()
    defs = schema.pop("$defs", {})

    def convert(node):
        if isinstance(node, list):
            return [convert(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return convert(defs[node["$ref"].split("/")[-1]])
        omit = {"default", "title", "pattern", "maxLength", "minLength"}
        if provider == "groq":
            omit.update({"minimum", "maximum", "maxItems"})
        out = {k: convert(v) for k, v in node.items() if k not in omit}
        if provider == "groq" and "properties" in out:
            out["required"] = list(out["properties"])
        return out

    return convert(schema)
