"""Optional isolated evaluation runner. Production app:app never installs this router."""

import asyncio
import os
import time

from .providers import Router


class EvaluationRouter(Router):
    def __init__(self, cfg, retries, max_wait, transport=None):
        super().__init__(cfg, transport)
        self.retries = retries
        self.max_wait = max_wait

    async def plan(self, text, context, metrics):
        # Only an exhausted, isolated provider can be retried. This method runs
        # inside one chat turn, before the executor or any MCP session exists.
        cfg = self.cfg
        if (
            not self.retries
            or cfg.provider == "deterministic"
            or cfg.enable_provider_fallback
            or cfg.enable_deterministic_fallback
        ):
            return await super().plan(text, context, metrics)

        calls = metrics["models"]
        skipped = metrics.setdefault("skipped", [])
        health = self.health[cfg.provider]
        limit = cfg.max_model_calls
        waited = 0.0
        metrics.update(rate_limit_retries=0, rate_limit_wait_ms=0)
        while True:
            count, skips = len(calls), len(skipped)
            proposal = await self._plan(text, context, metrics, limit)
            if metrics["provider"] != "unavailable":
                if metrics["rate_limit_retries"]:
                    metrics["rate_limit_result"] = "recovered"
                return proposal
            limited = len(calls) > count and calls[-1].get("error") == "rate_limit"
            cooling = (
                len(skipped) > skips
                and skipped[-1].get("reason") == "circuit_open"
                and skipped[-1].get("last_error") == "rate_limit"
            )
            if not (limited or cooling) or health.probing or metrics.get("tool_calls"):
                if metrics["rate_limit_retries"]:
                    metrics["rate_limit_result"] = "unavailable"
                return proposal
            if metrics["rate_limit_retries"] >= self.retries:
                metrics["rate_limit_result"] = "retry_limit"
                return proposal
            # Use the same monotonic deadline as the production circuit, including
            # Retry-After and backoff. Never shorten a cooldown to fit the budget.
            start = time.monotonic()
            delay = max(0, health.until - start)
            if delay > self.max_wait - waited:
                metrics["rate_limit_result"] = "wait_limit"
                return proposal
            await asyncio.sleep(delay)
            waited += time.monotonic() - start
            metrics["rate_limit_wait_ms"] = round(waited * 1000)
            metrics["rate_limit_retries"] += 1
            limit = len(calls) + 1


def create_app():
    """Uvicorn factory selected only by the offline/local evaluation harness."""
    import planner

    from . import ranking

    if hour := os.getenv("TWIGGY_EVAL_HOUR"):
        ranking.evaluation_hour = int(hour)

    planner.router = EvaluationRouter(
        planner.settings,
        int(os.environ["TWIGGY_EVAL_RETRIES"]),
        float(os.environ["TWIGGY_EVAL_MAX_WAIT"]),
    )
    from app import app

    return app
