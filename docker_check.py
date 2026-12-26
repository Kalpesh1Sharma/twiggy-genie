"""Opt-in local Docker verification. Never mounts host state or passes credentials."""

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

import httpx

from check_runtime import sdk
from preflight import verify


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def ready(client):
    for _ in range(100):
        try:
            if client.get("/health/ready").is_success:
                assert client.get("/health/live").json() == {"live": True}
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    raise RuntimeError("Local readiness failed")


def browser(url):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page()
        page.goto(url)
        page.locator("#picks button").first.click()
        page.locator("#content .primary").click()
        page.wait_for_selector("#chat #rail .bagLine")
        page.locator("#rail .primary").click()
        page.wait_for_selector("#review .bill .primary:enabled")
        page.locator(".bill .primary").click()
        page.wait_for_selector("#tracking .timeline")
        page.reload()
        page.wait_for_selector("#tracking .timeline")
        b.close()


def build(image, public_release=None):
    if public_release is None:
        docker("build", "-t", image, ".")
        return
    # CI has already hydrated the host test tree. Build from the exact, still
    # data-free publication archive so a broken ARG cannot pass unnoticed.
    if not os.environ.get("TWIGGY_DATASET_URL"):
        raise SystemExit("Set the public TWIGGY_DATASET_URL build variable")
    with ZipFile(public_release) as archive, tempfile.TemporaryDirectory() as temp:
        files = {n: archive.read(n) for n in archive.namelist()}
        if len(files) != len(archive.namelist()) or any(
            n.startswith("data/") and n != "data/.gitkeep" for n in files
        ):
            raise SystemExit("Expected a data-free public archive")
        verify(files)
        archive.extractall(temp)
        docker("build", "--build-arg", "TWIGGY_DATASET_URL", "-t", image, temp)


def run(public_release=None):
    name = "twiggy-audit-" + secrets.token_hex(8)
    image = name + ":local"
    build(image, public_release)
    print("Image bytes", docker("image", "inspect", "--format", "{{.Size}}", image))
    volume = container = None

    def launch():
        return docker(
            "run",
            "-d",
            "--name",
            name,
            "--cpus=1",
            "--memory=512m",
            "--memory-swap=512m",
            "-p",
            "127.0.0.1::8088",
            "-v",
            volume + ":/state",
            "-e",
            "PORT=8088",
            "-e",
            "GENIE_RAILWAY=true",
            "-e",
            "GENIE_PROVIDER=deterministic",
            "-e",
            "GENIE_CLOUD_ENABLED=false",
            image,
        )

    def endpoint(cid):
        port = int(docker("port", cid, "8088/tcp").split(":")[-1])
        return f"http://127.0.0.1:{port}"

    def stopped(cid):
        docker("stop", "--time", "35", cid)
        assert docker(
            "inspect", "--format", "{{.State.ExitCode}} {{.State.OOMKilled}}", cid
        ) in ("0 false", "143 false")

    try:
        volume = docker("volume", "create", name)
        container = launch()
        url = endpoint(container)
        with httpx.Client(base_url=url, trust_env=False, timeout=10) as c:
            ready(c)
            check = """from pathlib import Path
import os
status=Path('/proc/1/status').read_text().splitlines()
assert next(x for x in status if x.startswith('Uid:')).split()[1:]==['10001']*4
for p,m in [('/state',0o700),('/state/twiggy.db',0o600)]:
 s=os.stat(p)
 assert s.st_uid==10001 and s.st_mode&0o777==m
assert not any(os.getenv(k) for k in ('GROQ_API_KEY','GEMINI_API_KEY'))
assert not any(Path('/app').rglob('.env*')) and not any(Path('/app').rglob('*.db*'))
"""
            docker("exec", "--user", "genie", container, "python", "-c", check)
            assert c.get("/").is_success
            for f in Path("static").rglob("*"):
                if f.is_file():
                    assert c.get("/" + f.as_posix()).content == f.read_bytes()
            bearer, oid, _ = asyncio.run(sdk(url))
            c.headers["authorization"] = bearer
            c.post("/api/cancel_order", json={"order_id": oid}).raise_for_status()
            assert c.get("/api/orders").json()[0]["status"] == "CANCELLED"
            bearer, oid, _ = asyncio.run(sdk(url))
            browser(url)
            c.headers["authorization"] = bearer
            p = c.get("/api/profile").raise_for_status().json()
            print(
                "Running footprint",
                docker("stats", "--no-stream", "--format", "{{.MemUsage}}", container),
            )
            stopped(container)
            docker("rm", container)
            container = None
            container = launch()
        with httpx.Client(
            base_url=endpoint(container),
            trust_env=False,
            timeout=10,
            headers={"authorization": bearer},
        ) as c:
            ready(c)
            assert c.get("/api/profile").raise_for_status().json() == p
            assert c.get("/api/orders").raise_for_status().json()[0]["order_id"] == oid
            with c.stream("GET", "/api/events/" + oid) as r:
                assert next(r.iter_lines()).startswith("data: ")
            with c.stream("POST", "/api/chat", json={"text": "Show me dinner"}) as r:
                lines = [json.loads(line) for line in r.iter_lines()]
                assert (
                    lines[0]["progress"]
                    and lines[-1]["metrics"]["provider"] == "deterministic"
                )
            docker("restart", "--time", "35", container)
        with httpx.Client(
            base_url=endpoint(container),
            trust_env=False,
            timeout=10,
            headers={"authorization": bearer},
        ) as c:
            ready(c)
            assert c.get("/api/orders").json()[0]["order_id"] == oid
        stopped(container)
        print("Local container checks passed")
    finally:
        if container:
            docker("rm", "-f", container)
        if volume:
            docker("volume", "rm", volume)
        docker("image", "rm", image)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-release", type=Path)
    run(parser.parse_args().public_release)
