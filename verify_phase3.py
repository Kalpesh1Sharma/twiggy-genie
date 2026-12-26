"""Offline acceptance check for an extracted review folder or runtime copy.

Run from its root. Uses real localhost commerce and fresh, temporary test data.
"""

import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from genie.server import LocalServer

manifest = Path("REVIEW-MANIFEST.json")
if manifest.exists():
    for name, digest in json.loads(manifest.read_bytes())["sha256"].items():
        path = Path(name).resolve()
        assert (
            path.is_relative_to(Path.cwd())
            and hashlib.sha256(path.read_bytes()).hexdigest() == digest
        ), name
    print("PASS packaged file hashes")
with LocalServer(fixed_hour=12) as srv, sync_playwright() as pw:
    b = pw.chromium.launch()
    page = b.new_page()
    page.set_default_timeout(12000)
    errors = []
    page.on("pageerror", lambda e: errors.append("JS error"))
    page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)

    def guard(route):
        if urlsplit(route.request.url).netloc == urlsplit(srv.url).netloc:
            route.continue_()
        else:
            errors.append("external")
            route.abort()

    page.route("**/*", guard)
    page.goto(srv.url)
    page.wait_for_selector("#welcome #picks button")
    assets = [p for p in Path("static").rglob("*") if p.is_file()]
    for path in assets:
        r = page.request.get(srv.url + "/" + path.as_posix())
        assert r.status == 200 and r.body() == path.read_bytes(), path
    print("PASS welcome and", len(assets), "static files via HTTP")
    page.locator("#picks button").first.click()
    page.locator("#content .primary").click()
    page.wait_for_selector("#chat #rail .bagLine")
    page.locator("#rail .primary").click()
    page.wait_for_selector("#review .bill .primary:enabled")
    assert "Confirm order" in page.inner_text(".bill"), page.inner_text(".bill")
    assert not page.evaluate(
        "async()=> (await (await import('/static/transport.js')).api('orders')).length"
    )
    page.locator(".bill .primary").click()
    page.wait_for_selector("#tracking .timeline")
    page.reload()
    page.wait_for_selector("#tracking .timeline")
    assert (
        page.evaluate(
            "async()=> (await (await import('/static/transport.js')).api('orders')).length"
        )
        == 1
    )
    assert page.url == srv.url + "/#tracking" and not errors, errors
    print(
        "PASS home details Add, chat, review, explicit approval, one order, tracking, refresh"
    )
    page.click(".brand")
    page.wait_for_selector("#welcomeText:visible")

    def say(text):
        box = page.locator("section:not([hidden]) .composer input")
        box.fill(text)
        with page.expect_response("**/api/chat"):
            box.press("Enter")
        page.wait_for_selector('#log[aria-busy="false"]', state="attached")

    say("Order paneer")
    page.wait_for_selector("#consentActions")

    def truncate(route):
        result = route.fetch()
        route.fulfill(response=result, body="\n".join(result.text().splitlines()[:-1]))

    page.route("**/api/chat", truncate, times=1)
    say("Yes")
    assert (
        page.evaluate(
            "async()=> (await (await import('/static/transport.js')).api('orders')).length"
        )
        == 2
    )
    assert page.locator(
        "#consentActions"
    ).count() == 0 and "No automatic retry" in page.inner_text("#log")
    say("Yes")
    assert (
        page.evaluate(
            "async()=> (await (await import('/static/transport.js')).api('orders')).length"
        )
        == 2
    )
    assert not errors, errors
    print("PASS lost placement response, refreshed state, typed replay prevented")
    gallery = Path("phase3-evidence/gallery.html")
    if gallery.exists():
        g = b.new_page()
        g.goto(gallery.resolve().as_uri())
        g.evaluate(
            "Promise.all([...document.images].map(i=>{i.loading='eager';return i.decode()}))"
        )
        g.wait_for_function("document.querySelector('video').readyState>=1")
        assert g.locator("img").count() == 16
        print(
            "PASS local gallery, 16 PNGs and video metadata",
            g.evaluate("document.querySelector('video').videoWidth"),
        )
    b.close()
