"""Capture the screenshots used by the "Using the Application" section of
docs/technical-report.md.

Everything is scripted so the figures can be regenerated after a UI change
instead of silently rotting. The run is fully self-contained and offline:

  * a throwaway server on a scratch port with NOIR_BACKEND=stub, so no model
    call and no web search ever leaves the host;
  * a temp directory for every store, so the operator's real conversations,
    projects, and credentials are never opened, let alone photographed;
  * a seeded demo account with a neutral identity, so no personal data can end
    up in a figure of a privacy report.

Run it with the project venv (Playwright lives there, per CLAUDE.md §5):

    ~/.venvs/noir-demo/bin/python scripts/capture_ui.py

Options: --only 5 (re-shoot one figure), --headed (watch it drive).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from cryptography.fernet import Fernet
from playwright.sync_api import Locator, Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "scripts" / "fixtures" / "ui_demo"
OUT = ROOT / "docs" / "images"

# A neutral identity. Never a real address — this ends up on a page of a report
# whose entire argument is that content does not leak.
DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "demo-password-1234"

VIEWPORT = {"width": 1440, "height": 900}
SCALE = 2  # retina, so text stays crisp when scaled down to A4 column width

# Call-out boxes, drawn in post-processing over the named figure. Each entry is
# (figure stem, label, CSS selector) — resolved to pixel boxes at capture time
# and written to annotations.json for annotate_ui.py to draw.
CALLOUTS: dict[str, list[tuple[str, str]]] = {
    "ui-02-full-window": [
        ("1", "aside, [data-sidebar]"),
        ("2", "main"),
        ("3", "form"),
    ],
    "ui-03-composer": [
        ("1", "textarea"),
        ("2", "[aria-label='Add Attachment']"),
        ("3", "[aria-label='Toggle automatic web-search consent']"),
        ("4", "[aria-label='Send message']"),
    ],
}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def start_server(workdir: Path, port: int) -> subprocess.Popen:
    """Launch the bridge against throwaway stores. Auth is ON so the sign-in and
    account screens exist to be photographed."""
    env = os.environ.copy()
    env.update(
        NOIR_BACKEND="stub",
        NOIR_STUB_SCRIPT=str(FIXTURES / "stub_script.json"),
        # Canned search results, so the whole search path can be photographed
        # without a packet leaving the host.
        NOIR_SEARCH_FIXTURE=str(FIXTURES / "search_results.json"),
        BRAVE_API_KEY="not-used-fixture-mode",
        NOIR_AUTH_ENABLED="true",
        # Keys are minted per run and thrown away with the temp dir. Nothing
        # here can decrypt anything the operator owns.
        NOIR_CONV_KEY=Fernet.generate_key().decode(),
        NOIR_AUTH_USERS_KEY=Fernet.generate_key().decode(),
        NOIR_AUTH_SESSION_KEY=Fernet.generate_key().decode(),
        NOIR_CONVERSATIONS_PATH=str(workdir / "conversations"),
        NOIR_AUTH_USERS_PATH=str(workdir / "auth" / "users.json.enc"),
        NOIR_AUTH_SESSIONS_PATH=str(workdir / "auth" / "sessions.json.enc"),
        NOIR_PUBLIC_ORIGIN=f"http://127.0.0.1:{port}",
    )
    (workdir / "auth").mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn",
            "noir_agentic_demo.api.server:app",
            "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning",
        ],
        cwd=ROOT, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(120):
        if proc.poll() is not None:
            raise SystemExit(f"server died on startup:\n{proc.stdout.read()}")
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1)
            return proc
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            time.sleep(0.5)
    proc.kill()
    raise SystemExit("server did not come up in 60s")


class Shooter:
    """Screenshot bookkeeping: honours --only, records call-out boxes, prints a
    manifest at the end."""

    def __init__(self, page: Page, only: int | None) -> None:
        self.page, self.only = page, only
        self.taken: list[str] = []
        self.annotations: dict[str, list[dict]] = {}

    def wanted(self, n: int) -> bool:
        return self.only is None or self.only == n

    def shot(self, n: int, stem: str, target: Locator | None = None) -> None:
        if not self.wanted(n):
            return
        path = OUT / f"{stem}.png"
        self.page.wait_for_timeout(400)  # let animations settle
        (target or self.page).screenshot(path=str(path))
        boxes = []
        for label, selector in CALLOUTS.get(stem, []):
            loc = self.page.locator(selector).first
            if loc.count() and (box := loc.bounding_box()):
                origin = (target.bounding_box() or {"x": 0, "y": 0}) if target else {"x": 0, "y": 0}
                boxes.append({
                    "label": label,
                    "x": (box["x"] - origin["x"]) * SCALE,
                    "y": (box["y"] - origin["y"]) * SCALE,
                    "w": box["width"] * SCALE,
                    "h": box["height"] * SCALE,
                })
        if boxes:
            self.annotations[stem] = boxes
        self.taken.append(path.name)
        print(f"  captured {path.name}")


def sign_up(page: Page, base: str) -> None:
    page.goto(base, wait_until="networkidle")
    page.get_by_text("Create an account").first.click()
    page.get_by_placeholder("you@example.com").fill(DEMO_EMAIL)
    page.locator("input[type=password]").first.fill(DEMO_PASSWORD)
    # The footer link says "Create an account"; the submit button says
    # "Create your account". Match the button exactly or the link wins.
    page.get_by_role("button", name="Create your account").click()
    page.wait_for_selector("textarea", timeout=20_000)


def expand(page: Page, label: str) -> None:
    """Open a collapsed disclosure by its visible label. Clicking the text node
    is unreliable when the label sits inside a <summary>, so prefer the summary
    ancestor and fall back to the text itself."""
    summary = page.locator("summary", has_text=label).first
    target = summary if summary.count() else page.get_by_text(label).first
    if target.count():
        target.click()
        page.wait_for_timeout(400)


def send(page: Page, text: str) -> None:
    box = page.locator("textarea").first
    box.click()
    box.fill(text)
    page.keyboard.press("Enter")


def capture(base: str, only: int | None, headed: bool) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not headed)
        ctx = browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=SCALE,
            color_scheme="light",
        )
        page = ctx.new_page()
        s = Shooter(page, only)

        # --- 1: signing in ---------------------------------------------------
        # There is no separate landing page: an unauthenticated visit lands
        # straight on the sign-in screen, so this is the first thing a user sees.
        page.goto(base, wait_until="networkidle")
        s.shot(1, "ui-01-auth")

        sign_up(page, base)

        # --- 3-4: the main screen, the composer ------------------------------
        s.shot(2, "ui-02-full-window")
        s.shot(3, "ui-03-composer", page.locator("form").first)

        # --- 5-6: consent, and the auto-search toggle ------------------------
        send(page, "How much electricity does tidal power actually generate today?")
        page.wait_for_selector("text=Search Mode", timeout=30_000)
        s.shot(4, "ui-04-consent-dialog", page.locator("[role=dialog]").first)
        page.get_by_role("button", name="Search").last.click()
        page.wait_for_selector("text=Search Mode", state="detached", timeout=30_000)

        # --- 7-8: thinking panel, privacy gate decisions ---------------------
        page.wait_for_timeout(4000)  # let the answer finish streaming
        # The reasoning disclosure is labelled "Thought for Ns" once the run
        # ends, not "Thinking" (that is only the live label).
        expand(page, "Thought for")
        s.shot(5, "ui-05-thinking-panel")
        # RunDetails rows are <details>/<summary>. Open only the gate row: the
        # web-search row unfolds the full quarantined summary, which is many
        # times taller than the rest of the panel and would swamp the figure.
        # The gate line already shows the minimized query that was sent.
        expand(page, "Privacy gate decisions")
        s.shot(6, "ui-06-run-details",
               page.locator("summary", has_text="Privacy gate decisions")
                   .first.locator("xpath=../.."))

        # --- 9-10: documents -------------------------------------------------
        # In a NEW chat: the search turn above is still in context otherwise,
        # and the document question would be answered from it.
        page.get_by_text("New chat").first.click()
        page.wait_for_timeout(1200)
        # The "+" opens a native file chooser rather than exposing an <input>.
        with page.expect_file_chooser() as fc:
            page.locator("[aria-label='Add Attachment']").first.click()
        fc.value.set_files(str(FIXTURES / "egress-policy-note.md"))
        page.wait_for_timeout(3000)
        s.shot(7, "ui-07-file-upload")
        send(page, "Does the attached note describe more than one gate?")
        page.wait_for_timeout(7000)
        # Show which passages of the file the answer was actually built from —
        # the point of the figure is that grounding is inspectable, and it all
        # happened on the host.
        expand(page, "Attached-document excerpts used")
        s.shot(8, "ui-08-file-grounding")

        # --- 11-12: sidebar and projects -------------------------------------
        page.get_by_title("New project").first.click()
        page.wait_for_timeout(600)
        if (name := page.get_by_placeholder("Project name").first).count():
            name.fill("Energy research")
            page.keyboard.press("Enter")
        page.wait_for_timeout(1500)
        # The sidebar is full-height, so at the standard 900px viewport its
        # content occupies the top third and the rest is empty — which in the
        # report renders as a figure nearly a full page tall, mostly of nothing.
        # Shooting it in a shorter window is honest (it is what a short window
        # looks like) and keeps the figure proportionate.
        page.set_viewport_size({"width": VIEWPORT["width"], "height": 470})
        page.wait_for_timeout(600)
        s.shot(9, "ui-09-sidebar", page.locator("aside").first)
        page.set_viewport_size(VIEWPORT)
        page.wait_for_timeout(600)
        s.shot(10, "ui-10-project-overview")

        # --- 12-13: account and backup ---------------------------------------
        page.get_by_title("Account").first.click()
        page.wait_for_timeout(800)
        s.shot(11, "ui-11-account", page.locator("[role=dialog]").first)
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        # The export/import pair lives in the sidebar header beside the wordmark.
        # Shoot that strip, not the whole page, or the figure is just the app
        # again with two small icons somewhere in it.
        s.shot(12, "ui-12-backup",
               page.locator("[aria-label='Export current chat']")
                   .first.locator("xpath=../.."))

        if s.annotations:
            (OUT / "annotations.json").write_text(json.dumps(s.annotations, indent=2))
        browser.close()

    print(f"\n{len(s.taken)} figures written to {OUT}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only", type=int, help="re-shoot a single figure number")
    ap.add_argument("--headed", action="store_true", help="show the browser")
    args = ap.parse_args()

    workdir = Path(tempfile.mkdtemp(prefix="noir-ui-capture-"))
    port = free_port()
    print(f"server on :{port}, throwaway stores in {workdir}")
    proc = start_server(workdir, port)
    try:
        capture(f"http://127.0.0.1:{port}", args.only, args.headed)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    main()
