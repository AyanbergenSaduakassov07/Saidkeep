"""Bitrix24 webhook settings screen in Chromium (mocked API routes)."""

from __future__ import annotations

import json
import os

from playwright.sync_api import Page, expect, sync_playwright

BASE = os.environ.get("SAIDKEEP_TEST_URL") or os.environ.get(
    "MEETINGOS_TEST_URL", "http://127.0.0.1:5173"
)
SECRET_URL = "https://acme.bitrix24.com/rest/1/super-secret-token/"
BAD_URL = "https://evil.example.com/rest/1/bad-secret-token/"
SERVER_ERR_URL = "https://acme.bitrix24.com/rest/1/server-error-token/"


def mock_session(page: Page, *, is_admin: bool, role: str = "admin") -> None:
    page.route(
        "**/api/session",
        lambda route: route.fulfill(
            json={
                "auth_required": True,
                "authenticated": True,
                "is_admin": is_admin,
                "role": role,
                "org_id": "org-1",
            }
        ),
    )


def assert_translated(section) -> None:
    assert "integrations.bitrix24." not in section.inner_text()


def test_non_admin_hides_form_and_skips_requests(page: Page) -> None:
    calls: list[str] = []
    mock_session(page, is_admin=False, role="employee")
    page.route(
        "**/api/integrations/bitrix24",
        lambda route: (
            calls.append(route.request.method),
            route.fulfill(status=403, json={"detail": "forbidden"}),
        ),
    )
    page.goto(f"{BASE}/settings/integrations")
    section = page.get_by_test_id("bitrix24-settings")
    expect(section).to_be_visible()
    notice = page.get_by_test_id("bitrix24-admin-only")
    expect(notice).to_have_text("Only administrators can manage the Bitrix24 integration.")
    expect(page.locator("#bitrix24-webhook-url")).to_have_count(0)
    assert_translated(section)
    assert calls == [], f"Expected no bitrix24 requests for non-admin, got {calls}"


def test_admin_save_error_and_remove_webhook(page: Page) -> None:
    state = {"configured": False, "source": "env"}
    seen: list[tuple[str, dict | None]] = []

    mock_session(page, is_admin=True, role="admin")

    def handle_bitrix(route) -> None:
        method = route.request.method
        payload = json.loads(route.request.post_data) if route.request.post_data else None
        seen.append((method, payload))
        if method == "GET":
            route.fulfill(json=state)
        elif method == "PUT":
            url = (payload or {}).get("webhook_url")
            if url == BAD_URL:
                route.fulfill(
                    status=422,
                    json={"detail": f"Host not allowed for {BAD_URL}"},
                )
            elif url == SERVER_ERR_URL:
                route.fulfill(
                    status=500,
                    json={"detail": f"Upstream failed for {SERVER_ERR_URL}"},
                )
            else:
                state["configured"] = True
                state["source"] = "org"
                route.fulfill(json=state)
        elif method == "DELETE":
            state["configured"] = False
            state["source"] = "env"
            route.fulfill(json=state)
        else:
            route.fulfill(status=405, json={"detail": "method not allowed"})

    page.route("**/api/integrations/bitrix24", handle_bitrix)
    page.goto(f"{BASE}/settings/integrations")

    section = page.get_by_test_id("bitrix24-settings")
    expect(section).to_be_visible()
    assert_translated(section)

    status = section.get_by_test_id("bitrix24-status")
    expect(status).to_have_text("Not configured")
    expect(page.get_by_test_id("bitrix24-remove")).to_have_count(0)

    field = section.locator("#bitrix24-webhook-url")
    expect(field).to_have_attribute("type", "password")
    expect(field).to_have_attribute("autocomplete", "off")

    toggle = section.locator("button[aria-pressed]")
    expect(toggle).to_have_attribute("aria-pressed", "false")
    expect(toggle).to_have_attribute("aria-label", "Show webhook URL")
    toggle.click()
    expect(field).to_have_attribute("type", "text")
    expect(toggle).to_have_attribute("aria-pressed", "true")
    expect(toggle).to_have_attribute("aria-label", "Hide webhook URL")

    save_btn = section.locator('button[type="submit"]')
    expect(save_btn).to_be_disabled()

    # 422 error must not echo the webhook URL
    field.fill(BAD_URL)
    expect(save_btn).to_be_enabled()
    save_btn.click()
    error_box = section.get_by_test_id("bitrix24-error")
    expect(error_box).to_have_text("Enter a valid HTTPS Bitrix24 incoming webhook URL.")
    expect(error_box).to_have_attribute("role", "alert")
    body_text = page.locator("body").inner_text()
    assert BAD_URL not in body_text
    assert "bad-secret-token" not in body_text

    # Non-422 PUT error must not echo the webhook URL
    field.fill(SERVER_ERR_URL)
    save_btn.click()
    expect(error_box).to_have_text(
        "Could not save the Bitrix24 webhook. Check the URL and try again."
    )
    body_text = page.locator("body").inner_text()
    assert SERVER_ERR_URL not in body_text
    assert "server-error-token" not in body_text

    # Valid save clears input, resets toggle to masked, updates status to org
    field.fill(SECRET_URL)
    save_btn.click()
    expect(field).to_have_value("")
    expect(field).to_have_attribute("type", "password")
    expect(toggle).to_have_attribute("aria-pressed", "false")
    expect(toggle).to_have_attribute("aria-label", "Show webhook URL")
    expect(error_box).to_have_count(0)
    expect(status).to_have_text("Configured for this organization")
    expect(page.get_by_text("Bitrix24 webhook saved").first).to_be_visible()
    body_text = page.locator("body").inner_text()
    assert SECRET_URL not in body_text
    assert "super-secret-token" not in body_text
    assert ("PUT", {"webhook_url": SECRET_URL}) in seen

    # Remove button appears for org override and clears it
    remove_btn = page.get_by_test_id("bitrix24-remove")
    expect(remove_btn).to_be_visible()
    expect(remove_btn).to_have_text("Remove organization webhook")
    remove_btn.click()
    expect(status).to_have_text("Not configured")
    expect(page.get_by_text("Bitrix24 webhook removed").first).to_be_visible()
    expect(page.get_by_test_id("bitrix24-remove")).to_have_count(0)
    assert any(method == "DELETE" for method, _ in seen)


def test_env_configured_and_delete_error(page: Page) -> None:
    mock_session(page, is_admin=True, role="admin")
    state = {"configured": True, "source": "env"}

    def handle_bitrix(route) -> None:
        if route.request.method == "GET":
            route.fulfill(json=state)
        elif route.request.method == "DELETE":
            route.fulfill(status=500, json={"detail": "boom"})
        else:
            route.fulfill(status=405, json={"detail": "method not allowed"})

    page.route("**/api/integrations/bitrix24", handle_bitrix)
    page.goto(f"{BASE}/settings/integrations")
    section = page.get_by_test_id("bitrix24-settings")
    expect(section.get_by_test_id("bitrix24-status")).to_have_text(
        "Configured via server environment"
    )
    expect(page.get_by_test_id("bitrix24-remove")).to_have_count(0)
    assert_translated(section)

    # Switch to org override and verify DELETE error shows inline alert
    state["source"] = "org"
    page.goto(f"{BASE}/settings/integrations")
    expect(section.get_by_test_id("bitrix24-status")).to_have_text(
        "Configured for this organization"
    )
    page.get_by_test_id("bitrix24-remove").click()
    expect(section.get_by_test_id("bitrix24-error")).to_have_text(
        "Could not remove the Bitrix24 webhook."
    )


def test_auditor_is_read_only(page: Page) -> None:
    mock_session(page, is_admin=True, role="auditor")
    page.route(
        "**/api/integrations/bitrix24",
        lambda route: route.fulfill(json={"configured": True, "source": "org"}),
    )
    page.goto(f"{BASE}/settings/integrations")
    section = page.get_by_test_id("bitrix24-settings")
    expect(
        section.get_by_text("Your role is read-only. Ask an administrator to change the webhook.")
    ).to_be_visible()
    expect(section.locator("#bitrix24-webhook-url")).to_be_disabled()
    expect(section.locator("button[aria-pressed]")).to_be_disabled()
    expect(section.locator('button[type="submit"]')).to_be_disabled()
    expect(page.get_by_test_id("bitrix24-remove")).to_be_disabled()
    assert_translated(section)


def test_load_error_hides_empty_status_label(page: Page) -> None:
    mock_session(page, is_admin=True, role="admin")
    page.route(
        "**/api/integrations/bitrix24",
        lambda route: route.fulfill(status=500, json={"detail": "db down"}),
    )
    page.goto(f"{BASE}/settings/integrations")
    section = page.get_by_test_id("bitrix24-settings")
    expect(section.get_by_role("alert")).to_have_text("Could not load Bitrix24 settings.")
    expect(section.get_by_test_id("bitrix24-status")).to_have_count(0)
    assert "Status:" not in section.inner_text()
    assert_translated(section)


if __name__ == "__main__":
    failed = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for fn in (
            test_non_admin_hides_form_and_skips_requests,
            test_admin_save_error_and_remove_webhook,
            test_env_configured_and_delete_error,
            test_auditor_is_read_only,
            test_load_error_hides_empty_status_label,
        ):
            context = browser.new_context()
            page = context.new_page()
            try:
                fn(page)
                print(f"PASS {fn.__name__}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"FAIL {fn.__name__}: {exc}")
            context.close()
        browser.close()
    raise SystemExit(failed)
