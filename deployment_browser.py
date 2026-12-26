"""A fresh Chromium profile, same-origin traffic only, with optional simulated checkout."""

from playwright.async_api import async_playwright


async def check(base, opts, out):
    headers = {} if opts.allow_live else {"X-Twiggy-Offline-Only": "1"}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            ctx = await browser.new_context(
                extra_http_headers=headers,
                reduced_motion="reduce",
                service_workers="block",
            )
            ctx.set_default_timeout(opts.timeout * 1000)
            if not opts.allow_live:
                ready = await ctx.request.get(base + "/health/ready", max_redirects=0)
                if ready.status == 409:
                    out["chat"] = "skipped_authorization"
                else:
                    assert (
                        ready.ok and ready.headers.get("x-twiggy-offline-only") == "1"
                    )

            async def restrict(route):
                if route.request.url.startswith(base + "/"):
                    await route.continue_()
                else:
                    await route.abort()

            await ctx.route("**/*", restrict)
            page = await ctx.new_page()
            errors = []
            page.on("pageerror", lambda _: errors.append(True))

            async def layout():
                for w, h in [
                    (390, 844),
                    (360, 800),
                    (412, 915),
                    (1366, 768),
                    (1440, 900),
                ]:
                    await page.set_viewport_size(dict(width=w, height=h))
                    await page.wait_for_function(
                        "document.documentElement.scrollWidth<=innerWidth+1"
                    )

            async def call(path, body=None):
                return await page.evaluate(
                    """async ([p,b])=> (await import('/static/transport.js')).api(p,b??undefined)""",
                    [path, body],
                )

            async def say(text):
                box = page.locator("section:not([hidden]) .composer input")
                await box.fill(text)
                async with page.expect_response("**/api/chat") as result:
                    await box.press("Enter")
                response = await result.value
                assert response.ok
                await response.finished()
                await page.wait_for_selector(
                    '#log[aria-busy="false"]', state="attached"
                )

            await page.goto(base)
            try:
                await page.wait_for_selector("#picks button")
                await page.wait_for_function(
                    "Array.from(document.querySelectorAll('#picks img')).some(i=>i.naturalWidth>0)"
                )
                await layout()
                out.update(widths=[390, 360, 412, 1366, 1440], welcome="passed")
                if "chat" not in out:
                    await say("Show me five spicy vegetarian options")
                    await page.wait_for_selector(".option:enabled")
                    await layout()
                    await say("Which one is the cheapest?")
                    await say("Which one arrives fastest?")
                    assert not (await call("view_cart", {}))["items"]
                    out["chat"] = "passed"
                    if opts.allow_checkout:
                        await say("Add the cheapest one")
                        before = (await call("view_cart", {}))["items"]
                        assert len(before) == 1
                        await say("Make it two")
                        after = (await call("view_cart", {}))["items"]
                        assert (
                            len(after) == 1
                            and after[0]["id"] == before[0]["id"]
                            and after[0]["quantity"] == 2
                        )
                        await page.locator("#rail .primary").click()
                        await page.wait_for_selector("#review .bill .primary:enabled")
                        await layout()
                        assert not await call("orders")
                        out["checkout"] = "uncertain"
                        await page.locator(".bill .primary").click()
                        await page.wait_for_selector("#tracking .timeline")
                        await layout()
                        await page.reload()
                        await page.wait_for_selector("#tracking .timeline")
                        assert len(await call("orders")) == 1
                        out.update(checkout="passed", tracking_after_refresh="passed")
                    else:
                        out["checkout"] = "skipped_authorization"
                assert not errors
            finally:
                if await page.evaluate("Boolean(sessionStorage.token)"):
                    await call("logout", {})
                    out["logout"] = "passed"
        finally:
            await browser.close()
