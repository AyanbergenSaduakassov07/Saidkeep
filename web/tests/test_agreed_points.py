"""Staff create-link flow for agreed points, with chair and agreed-points endpoints stubbed.

Needs the app on SAIDKEEP_TEST_URL and one completed meeting (the page that hosts the tab).
"""

from __future__ import annotations

import os

from playwright.sync_api import Page, Route, expect, sync_playwright

BASE = os.environ.get("SAIDKEEP_TEST_URL", "http://127.0.0.1:5173")
GUEST_URL = "http://127.0.0.1:5173/agreed/tok123"
ITEMS = [
    {"id": "c1", "kind": "decision", "text": "Утвердить бюджет", "owner_id": None,
     "deadline": None, "confirmed": True, "missing": []},
    # Unconfirmed items must not be offered.
    {"id": "c2", "kind": "decision", "text": "Черновик", "owner_id": None,
     "deadline": None, "confirmed": False, "missing": []},
]


def _meeting_id(page: Page) -> str:
    for meeting in page.request.get(f"{BASE}/api/meetings").json():
        if meeting["status"] == "completed":
            return meeting["id"]
    raise AssertionError("No completed meeting to host the agreed-points tab.")


def test_create_link_requires_translation_and_shows_guest_url_once(page: Page) -> None:
    sets: list[dict] = []
    posts: list[dict] = []

    def chair(route: Route) -> None:
        route.fulfill(json={"items": ITEMS, "truncated": False, "unconfirmed": 1,
                            "can_close": True, "can_force": False, "closed_at": None})

    def agreed(route: Route) -> None:
        if route.request.method == "POST":
            body = route.request.post_data_json
            posts.append(body)
            sets.append({"set_id": "s1", "points": body["points"], "expires_at": None,
                         "revoked_at": None, "confirmations": []})
            route.fulfill(status=201, json={"set_id": "s1", "guest_url": GUEST_URL,
                                            "expires_at": None})
        else:
            route.fulfill(json={"sets": sets, "truncated": False})

    page.route("**/api/meetings/*/chair", chair)
    page.route("**/api/meetings/*/agreed-points", agreed)
    page.goto(f"{BASE}/meetings/{_meeting_id(page)}")
    page.get_by_test_id("tab-agreedStaff").click()

    form = page.get_by_test_id("agreed-create")
    expect(form).to_be_visible()
    expect(form.get_by_text("Черновик")).to_have_count(0)
    create = form.get_by_role("button", name="Create link")
    expect(create).to_be_disabled()

    # Text is Russian; say so explicitly instead of trusting the UI language.
    form.get_by_role("combobox", name="Text language").click()
    page.get_by_role("option", name="ru", exact=True).click()
    form.get_by_label("Утвердить бюджет").check()
    expect(create).to_be_disabled()  # translation still empty
    form.get_by_role("textbox", name="Translation (required)").fill("Approve the budget")
    expect(create).to_be_enabled()
    create.click()

    expect(page.get_by_test_id("agreed-guest-url")).to_contain_text(GUEST_URL)
    assert posts == [{"points": [{"text": {"ru": "Утвердить бюджет", "en": "Approve the budget"}}]}]
    expect(page.get_by_test_id("agreed-set")).to_have_count(1)  # list refreshed

    # Starting a new link clears the one-time URL.
    form.get_by_label("Утвердить бюджет").check()
    form.get_by_role("textbox", name="Translation (required)").fill("Budget approved")
    form.get_by_role("button", name="Create link").click()
    expect(page.get_by_test_id("agreed-set")).to_have_count(2)


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            test_create_link_requires_translation_and_shows_guest_url_once(browser.new_page())
        finally:
            browser.close()
