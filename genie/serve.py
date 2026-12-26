"""Single-worker launcher for loopback or a trusted edge."""

import argparse

import uvicorn

from .config import settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    # SDK debug messages can include untrusted request data.
    import logging

    for name in ("httpx", "httpcore", "mcp"):
        logging.getLogger(name).disabled = True
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
    uvicorn.run(
        "app:app",
        host=args.host,
        port=settings.port,
        workers=1,
        access_log=False,
        proxy_headers=bool(settings.trusted_proxies),
        forwarded_allow_ips=settings.trusted_proxies,
        timeout_graceful_shutdown=25,
        log_level="warning"
        if settings.production and not settings.diagnostics
        else "info",
    )


if __name__ == "__main__":
    main()
