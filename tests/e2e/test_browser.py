"""Browser smoke test. Install playwright and use Edge or a Playwright Chromium browser."""

import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def server(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "NYVEXA_DATA_DIR": str(tmp_path), "DATABASE_URL": "",
           "NVIDIA_API_KEY": "test-key", "HF_DATASET_ID": "", "NYVEXA_HF_TOKEN": ""}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.tests.e2e_server:app",
                             "--host", "127.0.0.1", "--port", str(port)], env=env,
                            creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/api/health", timeout=1).close()
                break
            except OSError:
                if proc.poll() is not None:
                    raise RuntimeError("Test server exited") from None
                time.sleep(0.2)
        else:
            raise RuntimeError("Test server did not start")
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_signup_chat_reload_and_logout(server):
    with playwright.sync_playwright() as p:
        channel = os.getenv("NYVEXA_BROWSER_CHANNEL", "msedge" if os.name == "nt" else "")
        browser = p.chromium.launch(**({"channel": channel} if channel else {}))
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(server)
            page.locator("#tab-signup").click()
            page.locator("#auth-email").fill("browser@example.com")
            page.locator("#auth-password").fill("password123")
            page.locator("#auth-submit").click()
            page.locator("#auth-overlay").wait_for(state="hidden")
            assert page.evaluate("localStorage.getItem('nyvexa_token')") is None
            assert any(c["name"] == "nyvexa_session" and c["httpOnly"] for c in page.context.cookies())
            page.locator("#mode-select").select_option("chat")
            page.locator("#composer-input").fill("hello browser")
            page.locator("#send-btn").click()
            page.get_by_text("Test answer: hello browser").wait_for()
            page.locator("#send-btn").wait_for(state="visible")
            first_answer = page.locator(".message--assistant").last
            first_answer.hover()
            first_answer.locator('[data-act="regen"]').click()
            page.wait_for_function(
                "() => document.querySelectorAll('.message--assistant').length === 1"
            )
            page.get_by_text("Test answer: hello browser").wait_for()
            user_message = page.locator(".message--user").last
            user_message.hover()
            user_message.locator('[data-act="edit"]').click()
            page.locator("#composer-input").fill("edited browser message")
            page.locator("#send-btn").click()
            page.get_by_text("Test answer: edited browser message").wait_for()
            page.locator("#file-input").set_input_files({
                "name": "browser-notes.txt", "mimeType": "text/plain",
                "buffer": b"Browser upload test content that has enough text for ingestion."
            })
            page.get_by_text("browser-notes.txt").wait_for()
            page.reload()
            page.locator("#auth-overlay").wait_for(state="hidden")
            assert page.locator("#sidebar-toggle").is_visible()
            page.locator("#profile-btn").click()
            page.locator("#profile-logout").click()
            page.locator("#auth-overlay").wait_for(state="visible")
        finally:
            browser.close()
