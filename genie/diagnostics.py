"""Provider errors are untrusted. Only fixed vocabulary may cross this boundary."""

import re

from .schema import Item, Plan

CONFIG_VERSION = "phase5b-v1"
CODES = frozenset(
    """insufficient_quota quota_exceeded billing_hard_limit_reached invalid_request_error invalid_request invalid_argument invalid_api_key
authentication_error permission_denied invalid_parameter unsupported_parameter model_not_found
model_decommissioned model_not_supported invalid_model rate_limit_exceeded rate_limit_error
json_validate_failed failed_generation invalid_json_schema schema_validation_error
invalid_response_format invalid_schema invalid_value bad_request request_too_large
resource_exhausted service_unavailable unavailable internal server_error api_error
unauthenticated not_found invalid_request_body invalid_parameters""".split()
)
FIELDS = """response_format response_format.json_schema json_schema schema reasoning_effort reasoning_format
include_reasoning max_tokens max_completion_tokens temperature model messages stream tools
responseJsonSchema responseMimeType generationConfig maxOutputTokens type required
properties additionalProperties enum anyOf oneOf allOf nullable null items minimum maximum
maxLength minLength pattern maxItems minItems default title description strict""".split()
PARAMETERS = frozenset(FIELDS[: FIELDS.index("type")] + ["strict"])
FIELDS += list(Plan.model_fields) + list(Item.model_fields)
WORDS = """unsupported invalid required expected failed validation validate limit complexity
too large long deep exceeded incompatible allowed permitted must missing disabled
deprecated decommissioned available access denied free tier billing restricted
grammar compile generation json object array string integer number boolean union
nested optional constraints parameter format property decoding timeout parsing""".split()


def known(value):
    if isinstance(value, str) and value.lower() in CODES:
        return value.lower()
    return None


def safe_error(response):
    try:
        obj = response.json()
        err = obj.get("error") if isinstance(obj, dict) else None
    except (ValueError, RecursionError):
        err = None
    if not isinstance(err, dict):
        err = {}
    code = known(err.get("code")) or known(err.get("status"))
    kind = known(err.get("type"))
    text = str(err.get("message", ""))[:4096]
    param = err.get("param")
    mentions = [
        k
        for k in dict.fromkeys(FIELDS)
        if re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", text, re.I)
    ]
    evidence = [w for w in WORDS if re.search(r"\b" + w + r"\b", text, re.I)]
    status = response.status_code
    quota = code in {
        "insufficient_quota",
        "quota_exceeded",
        "billing_hard_limit_reached",
    } or bool(
        status == 429
        and re.search(r"billing|daily quota|quota exhausted|per day", text, re.I)
    )
    if quota:
        category = "rate_limit"
    elif status in (401, 403) or code in {
        "invalid_api_key",
        "unauthenticated",
        "permission_denied",
    }:
        category = "auth"
    elif status == 429 or code == "resource_exhausted":
        category = "rate_limit"
    elif status in (408, 504):
        category = "timeout"
    elif status >= 500:
        category = "server"
    elif code in ("json_validate_failed", "failed_generation"):
        category = "invalid_output"
    elif (
        status == 404
        or code
        in (
            "model_not_found",
            "model_decommissioned",
            "invalid_model",
            "model_not_supported",
        )
        or (
            "model" in mentions
            and re.search(
                r"model .{0,80}(not found|does not exist|decommissioned)", text, re.I
            )
        )
    ):
        category = "invalid_model"
    elif status in (400, 422):
        category = "parameters"
    else:
        category = "http"
    explanations = {
        "auth": "Provider denied authentication or access.",
        "rate_limit": "Provider rate limit reached.",
        "timeout": "Provider timed out.",
        "server": "Temporary provider failure.",
        "invalid_output": "Provider could not generate valid structured output.",
        "invalid_model": "Model not available for this configuration.",
        "parameters": "Request configuration rejected.",
        "http": "Unexpected HTTP response.",
    }
    if (
        category == "invalid_output"
        and {"requested_items", "dish_name", "null"}.issubset(mentions)
        and "string" in evidence
    ):
        explanations[category] = (
            "Structured validation failed at requested_items[].dish_name (string/null mismatch)."
        )
    elif (
        category == "invalid_output"
        and "missing" in evidence
        and "minimum_rating" in mentions
    ):
        explanations[category] = (
            "Generated plan omitted the required minimum_rating field."
        )
    candidates = [k for k in mentions if k in PARAMETERS]
    parameter = param if isinstance(param, str) and param in PARAMETERS else None
    if not parameter and category == "parameters" and len(candidates) == 1:
        parameter = candidates[0]
    return dict(
        error=category,
        category="quota"
        if quota
        else (
            "permission"
            if status == 403 or code == "permission_denied"
            else "credentials"
        )
        if category == "auth"
        else "generation"
        if category == "invalid_output"
        else {
            500: "internal",
            502: "bad_gateway",
            503: "unavailable",
            504: "gateway_timeout",
        }.get(status, category),
        http_status=status,
        error_type=kind,
        error_code=code,
        parameter=parameter,
        fields=mentions[:12],
        signals=evidence[:12],
        explanation=explanations[category],
    )
