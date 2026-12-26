"""Offline Playwright acceptance run. Starts a private server and fresh test accounts."""

import argparse
import json
import os
import secrets
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from genie.server import LocalServer


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    checks = []
    errors = []
    captures = []
    expected = []
    sizes = set()

    def passed(label):
        checks.append(label)
        print("PASS", label, flush=True)

    def snap(p, label):
        p.wait_for_timeout(330)
        p.evaluate(
            "Promise.all([...document.images].filter(i=>i.src && i.getClientRects().length).map(i=>i.decode().catch(()=>{})))"
        )
        p.screenshot(path=out / (label + ".png"), animations="disabled")
        captures.append(label)

    def fit(p, w, h):
        p.set_viewport_size(dict(width=w, height=h))
        p.wait_for_timeout(230)
        sizes.add((w, h))
        overflow = p.evaluate(
            """() => [document.documentElement,...document.querySelectorAll('nav,.screen:not([hidden]),#rail,#log,.bill,.bagLine,.card,.stepper,.reviewLine,.metadata,.composer')].filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+2).map(e=>[e.id||e.className,e.clientWidth,e.scrollWidth])"""
        )
        assert not overflow, (w, h, overflow)

    def capture_screen(p, label):
        for w, h in [
            (320, 568),
            (768, 1024),
            (1366, 768),
            (844, 390),
            (390, 844),
            (1440, 900),
        ]:
            fit(p, w, h)
            if w in (390, 1440):
                snap(p, f"{label}-{w}")

    def idle(p):
        p.wait_for_selector('#log[aria-busy="false"]', state="attached")

    def say(p, text):
        box = p.locator("section:not([hidden]) .composer input")
        box.fill(text)
        with p.expect_response("**/api/chat"):
            box.press("Enter")
        idle(p)

    def click(p, selector):
        with p.expect_response("**/api/chat"):
            p.locator(selector).first.click()
        idle(p)

    def button(p, name):
        p.get_by_role("button", name=name, exact=True).first.click()

    def orders(p):
        return p.evaluate(
            """async()=> (await (await import('/static/transport.js')).api('orders')).map(o=>o.status)"""
        )

    def bag(p):
        return p.evaluate(
            """async()=> (await import('/static/transport.js')).api('view_cart',{})"""
        )

    def start(p, url):
        p.goto(url)
        p.wait_for_selector("#picks button")

    def review(p):
        p.locator("#rail .primary").click()
        p.wait_for_selector(".bill .primary:enabled")

    def account(p, budget=5000):
        p.click("#account")
        button(p, "Create an account")
        email = secrets.token_hex(8) + "@example.invalid"
        password = secrets.token_urlsafe(16)
        p.fill("input[type=email]", email)
        p.fill("input[type=password]", password)
        p.get_by_label("Display name").fill("Asha")
        p.get_by_label("Total budget").fill(str(budget))
        button(p, "Create account")
        p.wait_for_selector("#greeting i")
        return email, password

    with (
        tempfile.TemporaryDirectory() as temp,
        LocalServer(fixed_hour=12) as server,
        sync_playwright() as pw,
    ):
        b = pw.chromium.launch(executable_path=os.getenv("CHROME"))

        def page(width=1440, height=900, video=False):
            cfg = dict(viewport=dict(width=width, height=height))
            if video:
                cfg.update(
                    record_video_dir=temp,
                    record_video_size=dict(width=1080, height=675),
                )
            ctx = b.new_context(**cfg)
            p = ctx.new_page()
            p.set_default_timeout(10000)
            p.on("pageerror", lambda e: errors.append("JavaScript " + str(e)[:64]))
            p.on(
                "requestfailed",
                lambda r: (
                    expected.append("cancelled read")
                    if "ABORTED" in (r.failure or "")
                    or ("ERR_FAILED" in (r.failure or "") and "/api/events/" in r.url)
                    else errors.append("failed request " + r.resource_type)
                ),
            )
            p.on(
                "console",
                lambda m: (
                    errors.append("console " + m.type)
                    if m.type == "error" and "Failed to load resource" not in m.text
                    else None
                ),
            )
            p.on(
                "response",
                lambda r: (
                    errors.append("HTTP " + str(r.status))
                    if r.status >= 400
                    and not (
                        r.status in (400, 409) and urlsplit(r.url).path == "/api/group"
                    )
                    else None
                ),
            )

            def guard(route):
                if urlsplit(route.request.url).netloc == urlsplit(server.url).netloc:
                    route.continue_()
                else:
                    errors.append("Blocked external request")
                    route.abort()

            ctx.route("**/*", guard)
            return p

        cache = Path(pw.chromium.executable_path).parent.parent.parent
        p = page(video=any(cache.glob("ffmpeg-*/ffmpeg*")))
        start(p, server.url)
        assert not p.evaluate(
            "performance.getEntriesByType('resource').some(r=>r.name.endsWith('map.webp'))"
        )
        capture_screen(p, "01-welcome")
        p.locator("#picks button").first.click()
        assert not bag(p)["items"]
        p.keyboard.press("Escape")
        say(p, "Show me spicy veg under ₹300, no soy")
        p.wait_for_selector(".option:enabled")
        assert p.locator(".option").count() == 3
        snap(p, "empty-bag")
        p.locator(".trace summary").first.click()
        assert "search_restaurants" in p.locator(".trace").first.inner_text()
        p.locator(".trace summary").first.click()
        click(p, ".option")
        p.evaluate("document.getElementById('log').scrollTop=0")
        capture_screen(p, "02-chat")
        review(p)
        assert not orders(p)
        capture_screen(p, "03-review")
        p.go_back()
        p.wait_for_selector("#chat:visible")
        review(p)
        p.reload()
        p.wait_for_selector("#checkout .primary")
        assert "Refresh preview" in p.inner_text(".bill")
        click(p, ".bill .primary")
        assert "Confirm order" in p.inner_text(".bill")
        reconnect = []

        def cut(route):
            reconnect.append(True)
            route.fulfill(content_type="text/event-stream", body="")

        p.route("**/api/events/*", cut, times=1)
        with p.expect_response("**/api/chat"):
            p.locator(".bill .primary").dblclick()
        p.wait_for_selector("#tracking .timeline")
        assert len(orders(p)) == 1
        p.wait_for_timeout(2100)
        assert reconnect and "Reconnecting" not in p.inner_text("#progress")
        passed(
            "Real shortlist, trace, exact Add, review, Back, refresh, explicit double-click protection and SSE reconnect"
        )
        # Wait for actual server transitions while other users work independently.
        host = page()
        start(host, server.url)
        say(host, "Order a dessert under 150")
        host.wait_for_selector("#consentActions")
        button(host, "Clear")
        button(host, "Clear bag")
        idle(host)
        assert not bag(host)["items"]
        say(host, "Order a dessert under 500")
        host.wait_for_selector("#consentActions")
        button(host, "Invite friends")
        link = host.locator("#shareUrl").input_value()
        host.click("#close")
        review(host)
        guest = page(390, 844)
        guest.goto(link)
        guest.wait_for_selector("#menu button")
        assert "group=" not in guest.url
        guest.locator("#menu button").first.click()
        guest.get_by_text("Added to host bag").wait_for()
        snap(guest, "group-guest")
        host.get_by_text("Refresh preview", exact=True).wait_for()
        assert sum(d["quantity"] for d in bag(host)["items"]) == 2
        assert not bag(guest)["items"]
        snap(host, "group-host")
        click(host, ".bill .primary")
        click(host, ".bill .primary")
        host.wait_for_selector(".timeline")
        assert len(orders(host)) == 1
        button(host, "Cancel order")
        button(host, "Confirm cancellation")
        host.wait_for_selector('#headline:has-text("cancelled")')
        assert orders(host) == ["CANCELLED"]
        snap(host, "cancelled")
        passed(
            "Two-context group contribution, preview invalidation, refreshed checkout and explicit cancellation"
        )
        host.click(".brand")
        say(host, "Show me five spicy vegetarian options")
        host.get_by_role("button", name="Add 5", exact=True).wait_for()
        click(host, 'button[aria-label="Add 2"]')
        click(host, "#consentActions .outline")
        assert not host.locator("#consentActions").count()
        passed("Five options and negative consent")
        a = page()
        start(a, server.url)
        say(a, "Order paneer")
        a.click(".brand")
        email, password = account(a)
        assert not bag(a)["items"]
        say(a, "Remember I prefer mild food")
        a.click("#account")
        assert "mild" in a.inner_text("#content")
        button(a, "Log out")
        a.wait_for_selector("#picks button")
        assert not a.locator("#greeting i").count()
        a.click("#account")
        assert "No saved preferences" in a.inner_text("#content")
        button(a, "Sign in")
        a.fill("input[type=email]", email)
        a.fill("input[type=password]", password)
        a.locator("#content form button").click()
        a.wait_for_selector("#greeting i")
        a.click("#account")
        assert "mild" in a.inner_text("#content")
        a.keyboard.press("Escape")
        passed(
            "Signup, logout, login, separate guest and signed-in bags and preferences"
        )
        say(a, "Add two masala dosas and one idli")
        review(a)
        assert a.locator(".reviewLine").count() == 2
        snap(a, "multi-review")
        click(a, ".reviewLine .stepper button:last-child")
        assert bag(a)["items"][0]["quantity"] == 3
        a.click(".back")
        button(a, "Clear")
        button(a, "Clear bag")
        idle(a)
        say(a, "Order 10 dosas")
        assert bag(a)["total"] > 2000
        review(a)
        click(a, ".bill .primary")
        assert not orders(a) and "Confirm again" in a.inner_text(".bill")
        snap(a, "second-confirmation")
        click(a, ".bill .primary")
        a.wait_for_selector(".timeline")
        assert len(orders(a)) == 1
        passed(
            "Multi-item review, revision-bound stepper and two independent high-value confirmations"
        )
        p.wait_for_selector('#headline:has-text("on the way")', timeout=65000)
        p.wait_for_timeout(3750)
        capture_screen(p, "04-tracking")
        assert p.locator("#map svg image").last.evaluate("e=>e.style.display!=='none'")
        p.wait_for_selector('#headline:has-text("arrived")', timeout=20000)
        snap(p, "delivered")
        assert orders(p) == ["DELIVERED"]
        assert not p.get_by_role("button", name="Cancel order").count()
        video = p.video
        p.context.close()
        if video:
            video.save_as(out / "journey.webm")
        passed(
            "Unaccelerated browser observation of 60-second server simulation through delivery and rider visibility"
        )
        q = page()
        start(q, server.url)
        say(q, "Show me five spicy vegetarian options")
        say(q, "Which is the cheapest?")
        say(q, "Add the cheapest one")
        initial = bag(q)["items"][0]
        say(q, "Make it two")
        edited = bag(q)
        assert (
            edited["items"][0]["id"] == initial["id"]
            and edited["items"][0]["quantity"] == 2
        )
        say(q, "Yes")
        q.wait_for_selector(".timeline")
        say(q, "How do I cancel my order?")
        assert "available" in q.inner_text("#log")
        assert len(orders(q)) == 1 and orders(q)[0] != "CANCELLED"
        say(q, "Yes")
        assert len(orders(q)) == 1
        passed(
            "Cheapest selection, quantity preservation, fresh preview, typed yes, order-aware help and no replay"
        )
        v = page(390, 844)
        v.emulate_media(reduced_motion="reduce")
        v.add_init_script(
            "window.SpeechRecognition=window.webkitSpeechRecognition=undefined"
        )
        start(v, server.url)
        v.wait_for_function(
            "matchMedia('(prefers-reduced-motion: reduce)').matches && getComputedStyle(document.querySelector('#picks .card')).animationName==='none'"
        )
        v.click("#welcome .micBtn")
        button(v, "Start listening")
        v.get_by_text("isn’t supported", exact=False).wait_for()
        button(v, "Use keyboard")
        v.evaluate(
            """() => { window.SpeechRecognition=class {start(){this.onerror({error:'not-allowed'})} abort(){}} }"""
        )
        v.click("#welcome .micBtn")
        button(v, "Start listening")
        v.get_by_text("permission was denied", exact=False).wait_for()
        snap(v, "voice-denied")
        button(v, "Use keyboard")
        v.evaluate(
            """() => {window.SpeechRecognition=class {start(){this.onresult({results:[[{transcript:"Order paneer"}]]})} abort(){window.stopped=true}}}"""
        )
        v.click("#welcome .micBtn")
        button(v, "Start listening")
        button(v, "Stop and edit")
        assert (
            v.input_value("#welcomeText") == "Order paneer"
            and v.evaluate("window.stopped")
            and not bag(v)["items"]
        )
        v.press("#welcomeText", "Enter")
        v.wait_for_selector(".consent")
        v.click("#dock")
        button(v, "Review order")
        v.wait_for_selector("#checkout .primary")
        v.go_back()
        v.wait_for_selector("#chat:visible")
        v.fill("#chatText", "Mujhe kuch aur chahiye")
        fit(v, 320, 370)
        assert v.input_value("#chatText") == "Mujhe kuch aur chahiye"
        v.keyboard.press("Tab")
        assert v.locator("#chat .micBtn").evaluate("e=>document.activeElement===e")
        passed(
            "Reduced motion, speech unsupported and denied, mock dictation draft, mobile bag sheet, keyboard resize, Tab and Back"
        )
        f = page()
        start(f, server.url)

        def cut_write(route):
            response = route.fetch()
            lines = response.text().splitlines()
            route.fulfill(response=response, body="\n".join(lines[:-1]))

        f.route("**/api/chat", cut_write, times=1)
        say(f, "Order paneer")
        assert bag(f)["revision"] == 1 and not f.locator(".consent").count()
        assert f.input_value("#chatText") == "Order paneer"
        say(f, "Yes")
        assert not orders(f)
        say(f, "Make it 99")
        assert bag(f)["revision"] == 1
        say(f, "Checkout")
        say(f, "Yes, but wait")
        assert not orders(f)
        passed(
            "Truncated NDJSON after committed write, no automatic replay, retained draft, over-budget rejection and conditional consent"
        )

        def fake_menu(route):
            response = route.fetch()
            lines = []
            for raw in response.text().splitlines():
                item = json.loads(raw)
                if "recommendations" in item:
                    d = item["recommendations"][0]
                    d.update(
                        name="<img src=x onerror=alert(1)> " + ("Long dish " * 10),
                        id="unknown",
                        rating=None,
                    )
                lines.append(json.dumps(item))
            route.fulfill(response=response, body="\n".join(lines))

        f.route("**/api/chat", fake_menu, times=1)
        say(f, "Show five options")
        assert (
            f.locator(".cardBody img").count() == 0
            and "<img " in f.locator(".cardBody").first.inner_text()
        )
        assert (
            f.locator(".imageButton img")
            .first.get_attribute("src")
            .endswith("placeholder.svg")
        )
        fit(f, 320, 568)
        fit(f, 768, 1024)
        passed(
            "Safe text rendering of long untrusted names, unknown imagery, missing rating and NDJSON final flush"
        )
        clock = page()
        clock.clock.install()
        start(clock, server.url)
        say(clock, "Order paneer")
        review(clock)
        clock.clock.fast_forward(182000)
        clock.get_by_text("Refresh preview", exact=True).wait_for()
        assert not orders(clock)
        passed("Browser clock preview expiry requires fresh review")
        r = page()
        start(r, server.url)
        say(r, "Order paneer")
        button(r, "Invite friends")
        first = r.locator("#shareUrl").input_value()
        button(r, "Reissue link")
        r.wait_for_function(
            "(url)=>document.querySelector('#shareUrl')?.value && document.querySelector('#shareUrl').value!==url",
            arg=first,
        )
        second = r.locator("#shareUrl").input_value()
        visitor = page(390, 844)
        visitor.goto(first)
        visitor.wait_for_selector("#problem:not(:empty)")
        assert "no longer active" in visitor.inner_text("#problem")
        visitor.keyboard.press("Escape")
        visitor.click("#city")
        visitor.get_by_label("Delivery city").select_option("Pune")
        button(visitor, "Save and reset bag")
        visitor.wait_for_selector('#cityText:has-text("Pune")')
        visitor.goto(second)
        visitor.wait_for_selector("#problem:not(:empty)")
        assert "city" in visitor.inner_text("#problem")
        button(r, "Revoke link")
        r.wait_for_selector("#sheet", state="hidden")
        visitor.keyboard.press("Escape")
        visitor.goto(second)
        visitor.wait_for_selector("#problem:not(:empty)")
        assert "no longer active" in visitor.inner_text("#problem")
        passed("Reissue, revocation, wrong city and profile reset")
        review(r)
        click(r, ".bill .primary")
        r.wait_for_selector(".timeline")
        first_ref = r.inner_text("#reference")
        r.click(".brand")
        r.wait_for_selector("#welcomeText:visible")
        say(r, "Order dosa")
        say(r, "Yes")
        r.wait_for_selector(".timeline")
        assert r.inner_text("#reference") != first_ref
        r.click("#orders")
        r.locator(".orderRow button").filter(has_text="Track order").last.click()
        r.wait_for_function(
            "ref=>document.querySelector('#reference').textContent===ref", arg=first_ref
        )
        r.reload()
        r.wait_for_selector(".timeline")
        assert r.inner_text("#reference") == first_ref
        say(r, "What did I order?")
        assert (
            "paneer" in r.inner_text("#log").lower()
            and "dosa" not in r.inner_text("#log").lower()
        )
        r.click("#orders")
        r.locator(".orderRow button").filter(has_text="Reorder").last.click()
        r.wait_for_selector("#consentActions")
        assert "paneer" in bag(r)["items"][0]["name"].lower()
        assert len(orders(r)) == 2
        passed(
            "Multiple orders, history, selected-order refresh, contextual question and revalidated reorder"
        )
        sound = page()
        sound.add_init_script(
            """window.spoken=[];window.speechSynthesis.speak=u=>window.spoken.push(u.text);window.speechSynthesis.cancel=()=>window.muted=true;"""
        )
        start(sound, server.url)
        sound.click("#welcome .micBtn")
        button(sound, "Speak replies")
        sound.keyboard.press("Escape")
        say(sound, "Order paneer")
        assert sound.evaluate("spoken.length===1 && !spoken[0].includes('City centre')")
        sound.click("#chat .micBtn")
        button(sound, "Replay last summary")
        button(sound, "Mute replies")
        assert sound.evaluate("spoken.length===2 && muted")
        sound.keyboard.press("Escape")
        sound.click(".brand")
        sound.click("#motion")
        assert "-still.svg" in sound.locator(".hero img").get_attribute("src")
        sound.click("#motion")
        sound.locator("#picks button").first.click()
        button_name = sound.locator("#content .primary").inner_text()
        assert "Add to bag" in button_name
        sound.keyboard.press("Escape")
        sound.evaluate("document.body.style.zoom='200%'")
        fit(sound, 1440, 900)
        passed(
            "Opt-in mock speech synthesis, sanitized summary, replay, mute, animation pause and 200% zoom"
        )
        # A captured complete response is delivered in split UTF-8 chunks. Both
        # decoders must retain partial records and handle CRLF boundaries.
        assert sound.evaluate("""async()=>{
            const {ndjson,events}=await import('/static/transport.js')
            const fragmented=text=>new Response(new ReadableStream({start(c){
              for(const b of new TextEncoder().encode(text))c.enqueue(Uint8Array.of(b)); c.close()
            }}))
            let output='',last=''
            await ndjson(fragmented('{"delta":"₹ दो"}\\r\\n{"metrics":{"outcome":"answered"}}'),e=>output+=e.delta||'')
            await events(fragmented('data: {"status":"PLACED"}\\r\\n\\r\\n'),e=>last=e.status)
            return output==='₹ दो' && last==='PLACED'
        }""")
        passed("Byte-fragmented UTF-8, CRLF SSE and unterminated final NDJSON record")
        phone = page(390, 844)
        start(phone, server.url)
        assert phone.evaluate("""async()=>{
         const art=await (await fetch('/static/assets/dish-art.json')).json()
         const names=[...new Set(Object.values(art))]
         if (names.length!==46 || Object.keys(art).length!==3000) return false
         for (const file of names) {
           const img=new Image()
           img.src='/static/assets/'+file
           await img.decode()
           if (!img.naturalWidth || !img.naturalHeight) return false
         }
         return true
        }""")
        passed("All 46 family files decoded from the actual HTTP service")
        say(phone, "Show me spicy veg under ₹300")
        assert phone.locator(".cardBody").count() == 3
        assert "soy" in phone.locator(".cardBody").last.inner_text().lower()
        assert (
            phone.locator(".imageButton img")
            .last.get_attribute("src")
            .endswith("schezwan-fried-rice.webp")
        )
        say(phone, "Show me five vegetarian options")
        phone.wait_for_timeout(500)
        assert phone.locator(".turn").last.locator(".option").count() == 5
        assert phone.locator(".turn").first.locator(".option:enabled").count() == 0
        assert phone.evaluate("""()=>{
          const log=document.querySelector('#log').getBoundingClientRect()
          const last=document.querySelector('#log').lastElementChild
          const heading=last.querySelector('h2').getBoundingClientRect()
          const top=last.querySelector('.card').getBoundingClientRect()
          const chips=[...document.querySelectorAll('#quick button')].filter(b=>b.offsetWidth)
          return heading.top>=log.top && heading.top<log.top+80 && top.bottom<log.bottom &&
          chips.length===4 && chips.every(b=>{let r=b.getBoundingClientRect();return r.height>=44 && r.left>=0 && r.right<=innerWidth && b.scrollWidth<=b.clientWidth+1})
        }""")
        phone.locator(".trace summary").last.click()
        phone.wait_for_timeout(230)
        phone.locator(".trace summary").last.click()
        phone.locator("#log").focus()
        phone.keyboard.press("End")
        phone.wait_for_timeout(500)
        assert phone.evaluate("""()=>{
          const last=document.querySelector('#log').lastElementChild
          const btn=last.querySelector('.card:last-child .option')
          const r=btn.getBoundingClientRect()
          return r.bottom<=document.querySelector('#bottom').getBoundingClientRect().top &&
           btn.contains(document.elementFromPoint(r.left+20,r.top+18)) && last.querySelector('.card:last-child .tags').getBoundingClientRect().top>60
        }""")
        phone.keyboard.press("Home")
        phone.wait_for_timeout(500)
        phone.wait_for_selector("#jump:visible")
        pos = phone.locator("#log").evaluate("e=>e.scrollTop")
        phone.wait_for_timeout(3700)
        assert phone.locator("#log").evaluate(
            "e=>Math.abs(e.scrollTop-" + str(pos) + ")<2"
        )
        phone.click("#jump")
        assert phone.locator("#log").evaluate(
            "e=>e.scrollHeight-e.clientHeight-e.scrollTop<3"
        )
        for w, h in [(320, 568), (844, 390), (320, 370)]:
            fit(phone, w, h)
            phone.click("#quick .more")
            phone.get_by_role("dialog").get_by_text("Show more", exact=True).wait_for()
            phone.keyboard.press("Escape")
            assert phone.locator("#quick .more").evaluate(
                "e=>document.activeElement===e && e.getBoundingClientRect().height>=44"
            )
            assert phone.locator("#chatText").evaluate(
                "e=>parseFloat(getComputedStyle(e).fontSize)>=16 && e.getBoundingClientRect().bottom<=innerHeight"
            )
        passed(
            "Unmodified spicy request, second shortlist anchor, stale options, keyboard, final card hit test, visible chips, scroll preservation and More menu"
        )
        phone.click("#city")
        phone.get_by_label("Delivery city").select_option("Hyderabad")
        button(phone, "Save and reset bag")
        phone.wait_for_selector('#cityText:has-text("Hyderabad")')
        fit(phone, 320, 568)
        assert phone.locator("#cityText").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        phone.keyboard.press("Tab")
        assert phone.evaluate(
            "document.activeElement.matches(':focus-visible') && getComputedStyle(document.activeElement).outlineStyle!=='none'"
        )
        passed("Long city header and visible keyboard focus at 320px")
        broken = page()
        broken.route(
            "**/static/assets/*.webp",
            lambda route: route.fulfill(
                status=200, content_type="image/webp", body="bad image"
            ),
        )
        start(broken, server.url)
        broken.locator("#picks img[src$='placeholder.svg']").nth(2).wait_for()
        assert broken.evaluate("""async()=>{
            const photos=[...document.querySelectorAll('#picks img')]
            await Promise.all(photos.map(i=>i.decode()))
            return photos.length===3 && photos.every(i=>i.complete && i.naturalWidth && i.src.endsWith('placeholder.svg'))
        }""")
        passed("Corrupt WebP falls back to decoded local neutral artwork")
        b.close()
    print("Browser diagnostics", errors, flush=True)
    report = dict(
        checks=checks,
        viewports=sorted(sizes),
        captures=captures,
        errors=errors,
        cancelled_reads=len(expected),
        provider="deterministic",
        live=False,
        recording=(out / "journey.webm").exists(),
    )
    (out / "browser.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("browser-" + datetime.now().strftime("%Y%m%d-%H%M%S")),
    )
    run(parser.parse_args().output)
