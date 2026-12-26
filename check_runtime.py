"""Exercise a temporary Docker COPY-equivalent tree and graceful Uvicorn restart."""

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import AsyncExitStack, contextmanager
from pathlib import Path

import httpx

from mcp_challenge import connect, profile

BOOT = """
import os,threading,sys,uvicorn
server=uvicorn.Server(uvicorn.Config("app:app",host="127.0.0.1",port=int(os.environ["PORT"]),log_level="error",access_log=False))
def finish():
 sys.stdin.readline()
 server.should_exit=True
threading.Thread(target=finish,daemon=True).start()
server.run()
"""


@contextmanager
def start(base, root, env):
    process = subprocess.Popen(
        [sys.executable, "-B", "-c", BOOT], cwd=root, env=env, stdin=subprocess.PIPE
    )
    try:
        with httpx.Client(base_url=base, trust_env=False, timeout=10) as c:
            for _ in range(160):
                if process.poll() is not None:
                    raise RuntimeError("startup")
                try:
                    if c.get("/").status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("health")
            yield c
    finally:
        if process.poll() is None:
            process.stdin.write(b"stop\n")
            process.stdin.flush()
        try:
            assert process.wait(15) == 0
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait()
            raise


async def sdk(base):
    trace = []
    async with AsyncExitStack() as stack:
        peer = await connect(stack, base, profile(), trace)
        d = next(iter(sorted(await peer.search(veg=True, max_price=400))))
        await peer.call("add_to_cart", dish_id=d)
        oid = await peer.place(await peer.preview())
        assert (await peer.call("track_order", order_id=oid))["status"] == "PLACED"
        return peer.c.headers["authorization"], oid, trace


def check(out):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in (
            "app.py",
            "commerce.py",
            "agent.py",
            "planner.py",
            "index.html",
            "requirements.lock",
        ):
            shutil.copy2(name, root / name)
        for name in ("data", "genie", "static"):
            shutil.copytree(
                name, root / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
            )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = str(sock.getsockname()[1])
        base = "http://127.0.0.1:" + port
        env = dict(
            os.environ,
            PORT=port,
            GENIE_PROVIDER="deterministic",
            DB=str(root / "test.db"),
            GROQ_API_KEY="",
            GEMINI_API_KEY="",
            PYTHONDONTWRITEBYTECODE="1",
        )
        with start(base, root, env) as client:
            assets = [p for p in (root / "static").rglob("*") if p.is_file()]
            for f in assets:
                assert (
                    client.get("/" + f.relative_to(root).as_posix()).content
                    == f.read_bytes()
                )
            auth, oid, trace = asyncio.run(sdk(base))
        with start(base, root, env) as client:
            client.headers["Authorization"] = auth
            records = client.get("/api/orders").raise_for_status().json()
            assert len(records) == 1 and records[0]["order_id"] == oid
            with client.stream("GET", "/api/events/" + oid) as events:
                assert json.loads(next(events.iter_lines())[6:])["status"] in (
                    "PLACED",
                    "ACCEPTED",
                    "PREPARING",
                    "OUT_FOR_DELIVERY",
                    "DELIVERED",
                )
            assert not client.post("/api/view_cart", json={}).json()["items"]
        # The harness runs externally. No test files or fixtures are copied into runtime.
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                Path("verify_phase3.py").read_text(encoding="utf8"),
            ],
            cwd=root,
            env=env,
            check=True,
        )
        report = dict(
            docker_build="unverified",
            workers=1,
            static_files=len(assets),
            health=True,
            graceful_restart=True,
            sqlite_persistence=True,
            authenticated_sse=True,
            browser_checkout=True,
            sdk_trace=trace,
        )
        with out.open("x") as f:
            json.dump(report, f, indent=2)
        print("Runtime checks passed", len(assets), "assets")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    check(parser.parse_args().output)
