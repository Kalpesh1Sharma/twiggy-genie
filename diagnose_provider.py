"""One synthetic plan, no commerce, no failover. Defaults to offline construction."""

import argparse
import asyncio
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from genie.config import settings
from genie.diagnostics import CONFIG_VERSION
from genie.providers import Provider, Router
from genie.schema import wire_schema

SYNTHETIC = "order something spicy under 300 that arrives in 30 minutes, no peanuts, i am vegetarian"
EMPTY_CONTEXT = dict(
    turns=[],
    selected=None,
    comparison=None,
    pending=None,
    avoided_names=[],
    filters={},
    constraints={},
    options=[],
)


async def diagnose(name, live=False, cfg=settings, transport=None):
    isolated = cfg.model_copy(
        update=dict(
            provider=name,
            enable_provider_fallback=False,
            enable_deterministic_fallback=False,
            max_model_calls=1,
        )
    )
    provider = Provider(name, isolated)
    schema = wire_schema(name)
    Draft202012Validator.check_schema(schema)
    request = provider.request(
        json.dumps({"context": EMPTY_CONTEXT, "message": SYNTHETIC})
    )
    if request.url.scheme != "https" or not request.content:
        raise ValueError("Invalid configuration")
    metrics = {"models": []}
    if live:
        await Router(isolated, transport).plan(SYNTHETIC, EMPTY_CONTEXT, metrics)
    attempt = next(iter(metrics["models"] or metrics.get("skipped", [])), {})
    status = attempt.get("http_status")
    valid = "validated_intent" in attempt
    rejected_schema = bool(
        set(attempt.get("fields", []))
        & {"schema", "json_schema", "response_format", "responseJsonSchema", "anyOf"}
    )
    return dict(
        provider=name,
        model=provider.model,
        config_version=CONFIG_VERSION,
        key_configured=bool(cfg.key(name)),
        mode="live" if live else "dry_run",
        request_constructed=True,
        endpoint_reachable=True
        if status
        else False
        if attempt.get("attempted")
        else None,
        schema_compatible=True
        if valid
        else False
        if rejected_schema and attempt.get("error") == "parameters"
        else None,
        structured_output_valid=valid
        if status and 200 <= status < 300 or attempt.get("error") == "invalid_output"
        else None,
        **{
            **dict(
                attempted=False,
                http_status=None,
                ms=None,
                circuit="closed",
                cooldown_seconds=0,
            ),
            **{
                k: v
                for k, v in attempt.items()
                if k not in ("provider", "model", "config_version", "mode")
            },
        },
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--provider", choices=["groq", "gemini"], required=True)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    report = asyncio.run(diagnose(a.provider, a.live))
    result = json.dumps(report, indent=2)
    print(result)
    if a.output:
        with a.output.open("x", encoding="utf8") as f:
            f.write(result + "\n")
    if a.live and not report["structured_output_valid"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
