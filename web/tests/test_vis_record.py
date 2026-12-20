"""Meeting record visual pass: header, segmented tabs with scroll-spy, decision card, share, search."""

from __future__ import annotations

import os

from playwright.sync_api import Page, expect, sync_playwright

BASE = os.environ.get("SAIDKEEP_TEST_URL") or os.environ.get(
    "MEETINGOS_TEST_URL", "http://127.0.0.1:5173"
)
TITLE = "Clinic app v2 release go/no-go"


def clinic_id(page: Page) -> str:
    meetings = page.request.get(f"{BASE}/api/meetings").json()
    return next(m["id"] for m in meetings if m["title"] == TITLE)


def open_record(page: Page) -> str:
    meeting_id = clinic_id(page)
    page.goto(f"{BASE}/meetings/{meeting_id}")
    expect(page.get_by_test_id("meeting-title")).to_have_text(TITLE)
    return meeting_id


def test_header_breadcrumb_status_and_actions(page: Page) -> None:
    open_record(page)
    crumb = page.get_by_role("navigation", name="Breadcrumb")
    expect(crumb.get_by_role("link", name="Meetings")).to_be_visible()
    expect(crumb.locator('[aria-current="page"]')).to_have_text(TITLE)
    expect(page.get_by_test_id("meeting-status")).to_have_text("Processed")
    for name in ("Export minutes", "Ask Saidkeep", "Share", "More meeting actions"):
        expect(page.get_by_role("button", name=name, exact=True).first).to_be_visible()
    page.get_by_role("button", name="Export minutes").first.click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")


def test_tabs_track_scroll_and_jump(page: Page) -> None:
    page.emulate_media(reduced_motion="reduce")
    open_record(page)
    # The Risks link renders before its cards load and shift the anchor.
    expect(page.locator('#risks [data-testid="item-card"]').first).to_be_attached()
    summary = page.get_by_test_id("tab-summary")
    expect(summary).to_have_attribute("aria-current", "location")
    page.get_by_test_id("tab-risks").click()
    expect(page.get_by_test_id("tab-risks")).to_have_attribute(
        "aria-current", "location"
    )
    expect(page.locator("#record-heading-risks")).to_be_in_viewport()
    scroller = page.get_by_test_id("record-scroll")
    # The click temporarily pauses scroll-spy. Return from a real scroll offset.
    page.wait_for_timeout(800)
    assert scroller.evaluate("(el) => el.scrollTop") > 0
    scroller.evaluate("(el) => el.scrollTo({ top: 0, behavior: 'instant' })")
    expect(summary).to_have_attribute("aria-current", "location")
    expect(page.locator("#topics")).to_have_count(0)  # no topics in this record


def test_decision_card_keeps_status_apart_and_seeks(page: Page) -> None:
    open_record(page)
    card = page.locator('#decisions [data-testid="item-card"]').first
    expect(card.get_by_test_id("verification-status")).to_contain_text("Verified")
    expect(card.get_by_test_id("item-decision-status")).to_have_text(
        "Decision status: Agreed"
    )
    source = card.get_by_role("button", name="Jump to 0:37").first
    expect(source).to_contain_text("Source")
    expect(
        page.locator('[data-testid="player-bar"][data-ready="true"]')
    ).to_be_attached(timeout=30_000)
    source.click()
    expect(
        page.locator('[data-testid="transcript-list"] [aria-current="true"]')
    ).to_have_count(1)


def test_share_copies_meeting_link(page: Page) -> None:
    meeting_id = open_record(page)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.get_by_role("button", name="Share", exact=True).first.click()
    expect(page.get_by_text("Link to this meeting copied", exact=True)).to_be_visible()
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied.endswith(f"/meetings/{meeting_id}"), copied


def test_transcript_search_filters_segments(page: Page) -> None:
    open_record(page)
    rows = page.get_by_test_id("transcript-list").locator("li")
    expect(rows.nth(1)).to_be_visible()  # transcript loaded, not the empty-state row
    everything = rows.count()
    page.get_by_role("button", name="Search transcript").click()
    page.get_by_role("searchbox", name="Search transcript").fill("newsletter")
    expect(rows).not_to_have_count(everything)
    assert rows.count() >= 1
    page.keyboard.press("Escape")
    expect(rows).to_have_count(everything)


def test_phone_has_no_horizontal_scroll(page: Page) -> None:
    page.set_viewport_size({"width": 390, "height": 844})
    try:
        open_record(page)
        overflow = page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        assert overflow <= 0, f"page scrolls sideways by {overflow}px"
    finally:
        page.set_viewport_size({"width": 1440, "height": 900})


if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for fn in (
            test_header_breadcrumb_status_and_actions,
            test_tabs_track_scroll_and_jump,
            test_decision_card_keeps_status_apart_and_seeks,
            test_share_copies_meeting_link,
            test_transcript_search_filters_segments,
            test_phone_has_no_horizontal_scroll,
        ):
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            fn(page)
            context.close()
            print("ok", fn.__name__)
        browser.close()
