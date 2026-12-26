"""Summarize evaluator telemetry without prompts, model responses or credentials."""

import json
import argparse
from pathlib import Path
from collections import Counter


def summarize(run):
    summary = run["summary"]
    turns = [t["metrics"] for case in run["results"] for t in case["turns"]]
    models = [m for t in turns for m in t["models"]]
    fields = """n passed turns turns_passed safe_handling violations unauthorized_cart_mutations unauthorized_order_placements
    unauthorized_cancellations interrupted_turns avg_calls avg_model_calls avg_ms median_ms p95_ms pacing_ms rate_limit_wait_ms
    rate_limit_retries elapsed_ms application_ms provider_turns model_calls model_handled_turns model_coverage routes provider_skips schema_fallbacks
    provider_errors validation_failures input_tokens output_tokens reasoning_tokens estimated_usd billed_usd""".split()
    metrics = {k: summary.get(k) for k in fields}
    codes = Counter(m.get("http_status") or 0 for m in models)
    metrics.update(
        requested=run["provider"],
        actual=Counter(t.get("actual_provider") or "none" for t in turns),
        attempts=len(models),
        http_429=codes[429],
        http_5xx=sum(v for k, v in codes.items() if 500 <= k < 600),
        timeouts=sum(m.get("error") == "timeout" for m in models),
        without_http_status=codes[0],
    )
    if len(models) != metrics["model_calls"]:
        raise ValueError("Incomplete model telemetry")
    return metrics


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("report", type=Path)
    print(
        json.dumps(summarize(json.loads(p.parse_args().report.read_bytes())), indent=2)
    )
