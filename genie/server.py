"""Isolated local Uvicorn harness for evaluations and tests."""

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx


class LocalServer:
    def __init__(
        self,
        provider="deterministic",
        *,
        retries=0,
        max_wait=60,
        fixed_hour=None,
        factory=None,
    ):
        self.factory = factory
        self.fixed_hour = fixed_hour
        self.provider = provider
        self.retries = retries
        self.max_wait = max_wait
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name, "test.db"))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = str(sock.getsockname()[1])
        self.url = f"http://127.0.0.1:{self.port}"

    def start(self):
        env = {**os.environ, "DB": self.path, "PORT": self.port, "GENIE_DEBUG": "false"}
        if self.provider != "auto":
            env.update(
                GENIE_PROVIDER=self.provider,
                GENIE_ENABLE_PROVIDER_FALLBACK="false",
                GENIE_ENABLE_DETERMINISTIC_FALLBACK=str(
                    self.provider == "deterministic"
                ),
            )
        else:
            env.update(
                GENIE_PROVIDER="auto",
                GENIE_FALLBACK_PROVIDER="gemini",
                GENIE_ENABLE_PROVIDER_FALLBACK="true",
                GENIE_ENABLE_DETERMINISTIC_FALLBACK="true",
            )
        target = ["app:app"]
        if self.retries or self.fixed_hour is not None:
            env["TWIGGY_EVAL_HOUR"] = (
                "" if self.fixed_hour is None else str(self.fixed_hour)
            )
            env.update(
                TWIGGY_EVAL_RETRIES=str(self.retries),
                TWIGGY_EVAL_MAX_WAIT=str(self.max_wait),
            )
            target = ["genie.eval_router:create_app", "--factory"]
        if self.factory:
            target = [self.factory, "--factory"]
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "genie.server",
                *target,
            ],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
        )
        with httpx.Client(trust_env=False, timeout=0.5) as client:
            for _ in range(120):
                if self.process.poll() is not None:
                    break
                try:
                    if client.get(self.url).is_success:
                        return self
                except httpx.HTTPError:
                    time.sleep(0.1)
        self.stop()
        raise RuntimeError("Local test server did not start")

    def stop(self):
        # Signal the interpreter itself, including through the Windows venv launcher.
        self.process.stdin.close()
        try:
            if self.process.wait(timeout=15):
                raise RuntimeError("Local test server exited abnormally")
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=10)
            raise

    __enter__ = start

    def __exit__(self, *args):
        self.stop()
        self.tmp.cleanup()


if __name__ == "__main__":
    import threading
    import uvicorn

    server = uvicorn.Server(
        uvicorn.Config(
            sys.argv[1],
            factory="--factory" in sys.argv,
            host="127.0.0.1",
            port=int(os.environ["PORT"]),
            log_level="error",
            access_log=False,
            proxy_headers=False,
            timeout_graceful_shutdown=8,
        )
    )

    def stop_on_eof():
        sys.stdin.buffer.read()
        server.should_exit = True

    threading.Thread(target=stop_on_eof, daemon=True).start()
    server.run()
