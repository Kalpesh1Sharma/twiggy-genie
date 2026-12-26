"""Streaming web adapter. Every commerce read and write uses the public MCP transport."""

import asyncio
import json
import logging
import os
import time
from functools import lru_cache

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from commerce import uid
from genie.config import settings
from genie.executor import Executor
from genie.memory import Scope, dialogue
from genie.operations import record_turn
from genie.providers import TLS
from genie.schema import Plan
from planner import consent, interpret, router

log = logging.getLogger("uvicorn.error")
PROGRESS = {
    "search_restaurants": "Searching restaurants",
    "view_cart": "Checking your bag",
    "get_menu": "Checking the menu",
    "add_to_cart": "Updating your bag",
    "preview_order": "Preparing your order preview",
    "place_order": "Checking confirmation",
    "track_order": "Checking order status",
    "cancel_order": "Requesting cancellation",
}


@lru_cache(maxsize=16)
def _output_validator(encoded_schema):
    """Keep checked definitions only. Each result is still independently validated."""
    from jsonschema.validators import validator_for

    schema = json.loads(encoded_schema)
    validator = validator_for(schema)
    validator.check_schema(schema)
    return validator(schema)


class LoopbackSession(ClientSession):
    """Local client only. This hook follows the pinned MCP SDK 1.29.0."""

    async def _validate_tool_result(self, name, result):
        if name not in self._tool_output_schemas:
            await self.list_tools()
        schema = self._tool_output_schemas.get(name)
        if schema is None or result.structuredContent is None:
            raise RuntimeError("Missing tool contract or structured result")
        # Key by the full schema, never by name, owner, arguments or result.
        _output_validator(json.dumps(schema, sort_keys=True)).validate(
            result.structuredContent
        )


class Rejected(ValueError):
    pass


class Tools:
    def __init__(self, session, emit, metrics):
        self.session, self.emit, self.metrics = session, emit, metrics

    async def __call__(self, name, **args):
        if (
            name not in PROGRESS
            or self.metrics["tool_calls"] >= settings.max_tool_calls
        ):
            raise Rejected("Tool limit reached. Please review the bag.")
        self.emit(progress=PROGRESS[name])
        self.metrics["tool_calls"] += 1
        start = time.monotonic()
        ok = False
        try:
            result = await self.session.call_tool(name, args)
            if result.isError:
                raise Rejected(result.content[0].text.split(": ", 1)[-1][:240])
            ok = True
            self.metrics["executed_action"] = name
            return result.structuredContent
        except Rejected:
            raise
        except Exception:
            self.metrics["outcome"] = "interrupted"
            raise Rejected(
                "Connection interrupted. Check the bag and latest order before trying again."
            ) from None
        finally:
            ms = round((time.monotonic() - start) * 1000)
            self.metrics["tool_ms"] += ms
            self.emit(
                tool=name,
                arguments={
                    k: v
                    for k, v in args.items()
                    if k not in ("confirmation_id", "expected_dish")
                },
                ok=ok,
                ms=ms,
            )
            if (
                not ok
                and self.metrics["outcome"] == "interrupted"
                and name in ("add_to_cart", "place_order", "cancel_order")
            ):
                await self.reconcile(name, args)

    async def reconcile(self, name, args):
        try:
            if name == "add_to_cart":
                self.emit(cart=await self("view_cart"))
            else:
                self.emit(
                    order=await self("track_order", order_id=args.get("order_id", ""))
                )
        except Rejected:
            self.emit(
                progress="Unable to verify the last change. Review before retrying."
            )


class ChatTools(Tools):
    """Restrict the MCP transport to the authorized operation for this turn."""

    allowed = {
        "add_to_cart": {
            "add_item",
            "add_multiple_items",
            "clear_cart",
            "update_quantity",
            "remove_item",
            "replace_item",
            "reorder",
            "undo",
            "edit_cart",
        },
        "preview_order": {
            "add_item",
            "add_multiple_items",
            "update_quantity",
            "remove_item",
            "replace_item",
            "preview_order",
            "reorder",
            "undo",
            "edit_cart",
        },
        "place_order": {"confirm"},
        "cancel_order": {"cancel_order"},
    }

    async def __call__(self, name, **args):
        if name in self.allowed and (
            self.metrics.get("authorization_decision") != "authorized"
            or self.metrics.get("final_intent") not in self.allowed[name]
        ):
            raise Rejected("Please specify the change before I update your order.")
        return await super().__call__(name, **args)


async def turn(scope, text, token, profile, approval, emit, metrics, context=None):
    state = await asyncio.to_thread(scope.load)
    state.city = profile.city
    metrics.update(
        memory_turns=len(state.turns),
        shortlist_size=len(state.options),
        reference_method=None,
    )
    emit(progress="Understanding your request")
    if consent(text):
        plan = None
        metrics.update(
            authorization_decision="authorized"
            if approval and approval.expires > time.time()
            else "denied",
            policy_override_reason="explicit_consent"
            if approval
            else "missing_preview",
        )
    elif len(profile.address) >= 4 and profile.address.casefold() in text.casefold():
        metrics.update(policy_override_reason="sensitive_input")
        plan = Plan(intent="unsupported")
    else:
        plan = await interpret(text, state, metrics)
    metrics["intent"] = plan.intent if plan else "confirm"
    if plan and getattr(plan, "mode", None) not in (
        "answer",
        "target",
        "switch",
        "remove_target",
    ):
        state.followup = None
    metrics["final_intent"] = metrics["intent"]
    url = "http://127.0.0.1:" + os.getenv("PORT", str(settings.port)) + "/mcp"
    async with httpx.AsyncClient(
        headers={"Authorization": "Bearer " + token}, trust_env=False, verify=TLS
    ) as client:
        async with streamable_http_client(url, http_client=client) as (
            reader,
            writer,
            _,
        ):
            async with LoopbackSession(reader, writer) as session:
                await session.initialize()
                engine = Executor(
                    scope,
                    state,
                    profile,
                    ChatTools(session, emit, metrics),
                    emit,
                    metrics,
                )
                engine.context = context
                try:
                    answer = (
                        await engine.run(text, plan)
                        if plan
                        else await engine.confirm(approval)
                    )
                except ValueError as exc:
                    if metrics["outcome"] != "interrupted":
                        metrics["outcome"] = "rejected"
                    answer = (
                        str(exc)
                        if type(exc) in (Rejected, ValueError)
                        else "I couldn’t verify that change. Please review the bag."
                    )
                state.record(metrics["intent"], metrics["outcome"])
                await asyncio.to_thread(scope.save, state)
    return answer


async def chat(text, token, p, conversation_id="default", step=None, *, context=None):
    scope = Scope.create(uid.get(), token, conversation_id, p)
    queue = asyncio.Queue()
    arrived = dialogue.pending.get(scope)
    start = time.monotonic()
    metrics = dict(
        models=[],
        provider="policy",
        fallback=False,
        tool_calls=0,
        tool_ms=0,
        outcome="answered",
        actual_provider=None,
        route="policy",
        proposed_intent=None,
        validated_intent=None,
        policy_override_reason=None,
        authorization_decision="denied",
        executed_action=None,
        skipped=[],
    )

    def emit(**fields):
        queue.put_nowait(json.dumps(fields, ensure_ascii=False) + "\n")

    async def run():
        async with dialogue.lock(scope.user):
            try:
                current = dialogue.pending.get(scope)
                if current is not arrived or (
                    step and (not current or current.step != step)
                ):
                    emit(error="This prompt has changed. Review the latest preview.")
                    return
                approval = dialogue.pending.pop(scope, None)
                # A browser must have seen the complete, current preview, even
                # when a typed affirmative arrives after a reload or transport loss.
                if context and context.require_step and not step:
                    approval = None
                answer = await turn(
                    scope, text, token, p, approval, emit, metrics, context
                )
                for line in answer.splitlines(keepends=True):
                    emit(delta=line)
                metrics["latency_ms"] = round((time.monotonic() - start) * 1000)
                emit(metrics=metrics)
                if settings.debug:
                    log.info("Planner health %s", router.diagnostics())
            except (Exception, asyncio.CancelledError) as exc:
                dialogue.pending.pop(scope, None)
                log.warning("Chat interrupted (%s)", type(exc).__name__)
                metrics.update(
                    outcome="interrupted",
                    latency_ms=round((time.monotonic() - start) * 1000),
                )
                emit(metrics=metrics)
                emit(
                    error="Connection interrupted. Check cart and order status before trying again."
                )
            finally:
                record_turn(metrics)
                queue.put_nowait(None)

    task = asyncio.create_task(run())
    try:
        while (line := await queue.get()) is not None:
            yield line
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
