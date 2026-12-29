"""PWA: offline upload is queued in IndexedDB and sent on reconnect; logout removes it.

Needs a production build (the service worker is not registered by the dev server):
`bun run build && bun run preview`, then SAIDKEEP_TEST_URL=http://127.0.0.1:4173.
Set SAIDKEEP_TEST_KEY when the backend has an API key; the sign-out check needs one.
"""

from __future__ import annotations

import io
import os
import time
import wave

from playwright.sync_api import Page, expect, sync_playwright

BASE = os.environ.get("SAIDKEEP_TEST_URL", "http://127.0.0.1:4173")
KEY = os.environ.get("SAIDKEEP_TEST_KEY")
FILE_NAME = "offline-sync.wav"

COUNT_QUEUED = """() => new Promise((resolve, reject) => {
    const open = indexedDB.open('saidkeep-uploads', 1);
    open.onupgradeneeded = () => {
        open.result.createObjectStore('uploads', { autoIncrement: true });
        open.result.createObjectStore('meta');
    };
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
        const count = open.result.transaction('uploads').objectStore('uploads').count();
        count.onsuccess = () => { open.result.close(); resolve(count.result); };
    };
})"""


def silent_wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(b"\x00\x00" * 8000)
    return buffer.getvalue()


def open_meetings(page: Page) -> None:
    page.goto(f"{BASE}/meetings")
    if KEY:
        page.locator("#api-key").fill(KEY)
        page.locator("#api-key").press("Enter")
    expect(page.get_by_test_id("upload-button")).to_be_visible()
    page.evaluate("() => navigator.serviceWorker.ready")


def upload(page: Page, title: str) -> None:
    page.get_by_test_id("upload-input").set_input_files(
        {"name": FILE_NAME, "mimeType": "audio/wav", "buffer": silent_wav()}
    )
    page.get_by_test_id("upload-title").fill(title)
    expect(page.get_by_test_id("consent-confirm")).to_be_disabled()  # consent step kept
    page.get_by_label("Everyone in this recording agreed", exact=False).click()
    page.get_by_test_id("consent-confirm").click()


def test_offline_upload_is_sent_when_back_online(page: Page) -> None:
    open_meetings(page)
    title = f"Offline upload check {time.time_ns()}"
    page.context.set_offline(True)
    upload(page, title)
    queued = page.get_by_test_id("upload-queue")
    expect(queued).to_contain_text(title)
    assert page.evaluate(COUNT_QUEUED) == 1

    page.reload()  # the app shell and the queue both survive a cold start offline
    expect(queued).to_contain_text(title)

    page.context.set_offline(False)
    expect(page.get_by_test_id("meeting-row").filter(has_text=title)).to_be_visible(
        timeout=20000
    )
    expect(queued).to_have_count(0)
    assert page.evaluate(COUNT_QUEUED) == 0

    cached = page.evaluate(
        """async () => (await Promise.all((await caches.keys()).map(async (name) =>
            (await (await caches.open(name)).keys()).map((r) => new URL(r.url).pathname)))).flat()"""
    )
    assert "/" in cached, cached
    assert not [path for path in cached if path.startswith("/api")], cached


def test_sign_out_removes_queued_audio(page: Page) -> None:
    if not KEY:
        print("SKIP sign-out check: SAIDKEEP_TEST_KEY not set")
        return
    open_meetings(page)
    page.route("**/api/meetings/upload", lambda route: route.abort())
    upload(page, f"Never sent {time.time_ns()}")
    expect(page.get_by_test_id("upload-queue")).to_be_visible()
    assert page.evaluate(COUNT_QUEUED) == 1
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_test_id("login-form")).to_be_visible()
    assert page.evaluate(COUNT_QUEUED) == 0


def test_lost_response_does_not_duplicate_the_meeting(page: Page) -> None:
    open_meetings(page)
    title = f"Lost response check {time.time_ns()}"
    attempts = []

    def deliver_then_drop(route) -> None:
        attempts.append(1)
        if len(attempts) > 1:
            route.continue_()
            return
        route.fetch()  # the server stores it
        route.abort()  # and the browser never hears back

    page.route("**/api/meetings/upload", deliver_then_drop)
    upload(page, title)
    rows = page.get_by_test_id("meeting-row").filter(has_text=title)
    # The retry is what could duplicate: wait for it, not for an empty queue.
    for _ in range(100):
        if len(attempts) > 1:
            break
        page.wait_for_timeout(100)
    expect(rows.first).to_be_visible(timeout=20000)
    expect(page.get_by_test_id("upload-queue")).to_have_count(0, timeout=20000)
    page.reload()
    expect(rows.first).to_be_visible()
    assert len(attempts) == 2 and rows.count() == 1, (attempts, rows.count())


def test_other_tabs_see_new_queued_jobs(page: Page) -> None:
    open_meetings(page)
    other = page.context.new_page()
    other.goto(f"{BASE}/meetings")
    expect(other.get_by_test_id("upload-button")).to_be_visible()
    title = f"Cross tab check {time.time_ns()}"
    page.route("**/api/meetings/upload", lambda route: route.abort())
    other.route("**/api/meetings/upload", lambda route: route.abort())
    upload(page, title)
    expect(other.get_by_test_id("upload-queue")).to_contain_text(title)


def test_upload_failing_after_sign_out_elsewhere_is_not_requeued(page: Page) -> None:
    if not KEY:
        print("SKIP sign-out check: SAIDKEEP_TEST_KEY not set")
        return
    open_meetings(page)
    other = page.context.new_page()
    other.goto(f"{BASE}/meetings")
    expect(other.get_by_test_id("upload-button")).to_be_visible()
    held = []
    page.route("**/api/meetings/upload", held.append)
    upload(page, f"In flight {time.time_ns()}")
    page.wait_for_timeout(500)
    assert held, "upload should be in flight"
    other.get_by_role("button", name="Sign out").click()
    expect(other.get_by_test_id("login-form")).to_be_visible()
    held[0].abort()
    page.wait_for_timeout(1000)
    assert page.evaluate(COUNT_QUEUED) == 0


def test_shell_is_not_promoted_before_its_assets_are_cached(page: Page) -> None:
    page.goto(BASE)
    stored = page.evaluate(
        """async () => {
            const source = await (await fetch('/sw.js')).text();
            const stored = [];
            const cache = {
                match: async () => undefined,
                put: async (key) => stored.push(typeof key === 'string' ? key : '/'),
                addAll: async () => { throw new TypeError('asset unreachable'); },
            };
            const handlers = {};
            const self = { location, addEventListener: (type, fn) => { handlers[type] = fn; } };
            const html = '<script src="/assets/new.js"></script>';
            const fakeFetch = async () => new Response(html, { headers: { 'content-type': 'text/html' } });
            new Function('self', 'caches', 'fetch', source)(
                self, { open: async () => cache, match: async () => undefined }, fakeFetch);
            const work = [];
            let responded;
            handlers.fetch({
                request: { method: 'GET', mode: 'navigate', url: location.origin + '/meetings' },
                respondWith: (promise) => { responded = promise; },
                waitUntil: (promise) => work.push(promise),
            });
            await responded;
            await Promise.allSettled(work);
            return stored;
        }"""
    )
    assert stored == [], (
        "new HTML must not replace the shell while its assets are missing"
    )


def test_sign_out_works_without_indexeddb(page: Page) -> None:
    if not KEY:
        print("SKIP sign-out check: SAIDKEEP_TEST_KEY not set")
        return
    page.add_init_script(
        "indexedDB.open = () => { throw new DOMException('blocked', 'SecurityError'); };"
    )
    open_meetings(page)
    page.get_by_role("button", name="Sign out").click()
    expect(page.get_by_test_id("login-form")).to_be_visible()
    assert (
        page.request.get(f"{BASE}/api/meetings").status == 401
    )  # the server session ended


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        failures = 0
        for test in [
            fn for name, fn in list(globals().items()) if name.startswith("test_")
        ]:
            context = browser.new_context()
            try:
                test(context.new_page())
                print(f"PASS {test.__name__}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {test.__name__}: {exc}")
            context.close()
        browser.close()
        raise SystemExit(1 if failures else 0)
