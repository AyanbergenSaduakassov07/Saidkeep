"""Chromium uses the real microphone worklet and a controlled audio socket."""

from __future__ import annotations

import os

from playwright.sync_api import Page, WebSocketRoute, sync_playwright

BASE = os.environ.get("SAIDKEEP_TEST_URL", "http://localhost:5173").rstrip("/")
PCM_FRAME_BYTES = 1600 * 2  # 100 ms at 16 kHz, two bytes per sample


def test_microphone_resumes_after_a_socket_disconnect(page: Page) -> None:
    check_capture(page, [1012], expected_connections=2)


def test_microphone_does_not_retry_a_clean_close(page: Page) -> None:
    check_capture(page, [1000], expected_connections=1)


def test_microphone_stops_retrying_a_flapping_connection(page: Page) -> None:
    check_capture(page, [1012] * 7, expected_connections=6)


def check_capture(page: Page, close_codes: list[int], *, expected_connections: int) -> None:
    opened = 0

    def audio_socket(socket: WebSocketRoute) -> None:
        nonlocal opened
        connection = opened
        opened += 1
        received = False

        def on_frame(frame: str | bytes) -> None:
            nonlocal received
            if received:
                return
            received = True
            page.evaluate(
                "([index, size]) => { window.captureFrames[index] = size; }",
                [connection, len(frame) if isinstance(frame, bytes) else 0],
            )
            if connection < len(close_codes):
                socket.close(code=close_codes[connection])

        socket.on_message(on_frame)

    page.route_web_socket("**/api/live/sessions/capture-test/audio", audio_socket)
    page.goto(f"{BASE}/live")
    page.evaluate(
        """async () => {
            const { startCapture } = await import('/src/lib/live.ts');
            window.captureFrames = [];
            window.stopTestCapture = await startCapture('capture-test', 'mic');
        }"""
    )
    try:
        page.wait_for_function("count => window.captureFrames.length >= count", arg=expected_connections, timeout=12000)
        # A 1 s retry would have opened another socket in this interval.
        page.wait_for_timeout(1500)
        assert opened == expected_connections
        assert page.evaluate("window.captureFrames") == [PCM_FRAME_BYTES] * expected_connections
    finally:
        page.evaluate("window.stopTestCapture()")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]
        )
        try:
            test_microphone_resumes_after_a_socket_disconnect(browser.new_page())
            test_microphone_does_not_retry_a_clean_close(browser.new_page())
            test_microphone_stops_retrying_a_flapping_connection(browser.new_page())
        finally:
            browser.close()
