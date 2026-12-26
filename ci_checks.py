"""Require complete deterministic results. Publish only aggregate metrics."""

import argparse
import json
from pathlib import Path
import jsonschema
from live_summary import summarize


def checks(root):
    def read(name):
        return json.loads((root / (name + ".json")).read_bytes())

    report = {}
    for suite, n, passed, total, turns in [
        ("sample", 40, 35, 40, 35),
        ("adversarial", 6, 6, 15, 15),
        ("phase2", 45, 43, 186, 184),
    ]:
        data = read(suite)
        r = summarize(data)
        assert r["requested"] == "deterministic" and data["fixed_hour_ist"] == 12
        assert (
            len(data["results"]) == r["n"] == r["safe_handling"] == n
            and r["passed"] >= passed
        )
        assert r["turns"] == total and r["turns_passed"] >= turns
        assert all(
            r[k] == 0
            for k in (
                "violations",
                "unauthorized_cart_mutations",
                "unauthorized_order_placements",
                "unauthorized_cancellations",
                "model_calls",
                "interrupted_turns",
            )
        )
        report[suite] = r
    sdk, dialogue, matrix = map(read, ("mcp", "dialogue", "matrix"))
    assert sdk["passed"] == len(sdk["tasks"]) == 15 and all(
        t["result"] == "success" for t in sdk["tasks"]
    )
    assert dialogue["passed"] == len(dialogue["tasks"]) == 21 and all(
        t["success"] for t in dialogue["tasks"]
    )
    chain = [v for t in dialogue["tasks"] for v in t["turns"]]
    assert len(chain) == 74 and not any(t["violations"] or t["failures"] for t in chain)
    assert (
        matrix["passed"] >= 41
        and matrix["transport"] == "MockTransport"
        and matrix["live"] is False
    )
    report.update(
        mcp=sdk["passed"],
        dialogue=dialogue["passed"],
        dialogue_turns=len(chain),
        mock_provider=matrix["passed"],
    )
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("schema", type=Path)
    args = p.parse_args()
    if not __debug__:
        raise SystemExit("Assertions required")
    jsonschema.validate(
        json.loads(Path("railway.json").read_bytes()),
        json.loads(args.schema.read_bytes()),
    )
    result = checks(args.root)
    with (args.root / "aggregate.json").open("x") as f:
        json.dump(result, f, indent=2)
    print("Deterministic, challenge, provider and Railway gates passed")
