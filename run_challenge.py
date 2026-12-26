"""Launch the real server in a separate process. No external endpoints."""

import argparse, asyncio, json, sqlite3, time
from pathlib import Path
from genie.server import LocalServer
import mcp_challenge


def run():
    p = argparse.ArgumentParser()
    p.add_argument("suite", choices=["mcp", "dialogue"])
    p.add_argument("--output", type=Path, required=True)
    p.add_argument(
        "--provider",
        choices=["groq", "gemini", "deterministic"],
        default="deterministic",
    )
    p.add_argument("--delay-seconds", type=float, default=0)
    p.add_argument("--max-rate-limit-retries", type=int, default=0)
    p.add_argument("--max-rate-limit-wait", type=float, default=60)
    p.add_argument("--fixed-hour", type=int, choices=range(24), default=12)
    args = p.parse_args()
    if args.provider != "deterministic":
        from genie.config import settings

        if (
            args.suite != "dialogue"
            or not settings.key(args.provider)
            or args.delay_seconds < 3
        ):
            p.error(
                "Live runs need configured credentials, dialogue mode and pacing >=3"
            )
    if args.output.exists():
        p.error("Use a new output file")
    with LocalServer(
        args.provider,
        fixed_hour=args.fixed_hour,
        retries=args.max_rate_limit_retries,
        max_wait=args.max_rate_limit_wait,
    ) as server:
        if args.suite == "mcp":

            async def advance(which):
                # Only isolated server fixture timestamps change. No tool or policy patch.
                with sqlite3.connect(server.path) as c:
                    if which == "expiry":
                        c.execute("update approvals set expires=0")
                    elif which == "late":
                        c.execute(
                            "update orders set created=? where cancelled=0",
                            (time.time() - 31,),
                        )
                    else:
                        raise ValueError(which)

            report = asyncio.run(mcp_challenge.run(server.url, advance))
        else:
            import dialogue_challenge

            report = dialogue_challenge.run(server, args)
    with args.output.open("x", encoding="utf8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print(report["passed"], len(report["tasks"]))
    if report["passed"] != len(report["tasks"]) or report.get("stopped"):
        raise SystemExit(1)


if __name__ == "__main__":
    run()
