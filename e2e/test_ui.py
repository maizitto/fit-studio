"""Browser tests: the real page in headless Chromium against a real local server.

Run: python -m pip install playwright && python -m playwright install chromium
     python -m unittest discover -s e2e -v
Set FIT_STUDIO_E2E_CHANNEL=chrome to use an installed Chrome instead of Playwright's Chromium.
Skipped when Playwright is not installed.
"""
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

import uvicorn  # noqa: E402

from fit_studio.app import create_app  # noqa: E402
from fit_studio.sandbox import prepare  # noqa: E402


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.port = free_port()
        config = uvicorn.Config(create_app(cls.folder.name), host="127.0.0.1", port=cls.port, log_level="warning")
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        deadline = time.time() + 15
        while not cls.server.started and time.time() < deadline:
            time.sleep(0.05)
        cls.url = f"http://127.0.0.1:{cls.port}/"
        cls.playwright = sync_playwright().start()
        channel = os.environ.get("FIT_STUDIO_E2E_CHANNEL") or None
        cls.browser = cls.playwright.chromium.launch(channel=channel)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.should_exit = True
        cls.thread.join(10)
        cls.folder.cleanup()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-GB")
        self.page = self.context.new_page()
        self.problems = []
        self.page.on("pageerror", lambda error: self.problems.append(f"page error: {error}"))
        self.page.on("console", lambda message: message.type == "error" and self.problems.append(f"console: {message.text}"))
        self.page.goto(self.url)
        if self.page.locator("#nav-count").inner_text() == "0":
            self.page.click("#demo-button")
        expect(self.page.locator("#nav-count")).to_have_text("7")

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.problems, [], "the page reported errors (including Content-Security-Policy violations)")

    def test_library_and_detail(self):
        page = self.page
        expect(page.locator("#workout-rows tr")).to_have_count(7)
        expect(page.locator("#detail-card .detail-header h2")).to_contain_text("Running")
        page.fill("#search-input", "windy")
        expect(page.locator("#workout-rows tr")).to_have_count(1)  # the note of an example run
        page.fill("#search-input", "")
        page.click("#date-toggle")
        page.fill("#km-min", "10")
        expect(page.locator("#workout-rows tr")).to_have_count(3)
        page.click("#clear-filters")
        expect(page.locator("#workout-rows tr")).to_have_count(7)

    def test_effort_rating(self):
        page = self.page
        page.locator(".workout-open").nth(1).click()  # the example swim has no rating
        page.locator(".rpe-option", has_text="7").click()
        page.fill("#feel-note", "Tired arms")
        page.click("#feel-form button[type=submit]")
        expect(page.locator("#toast")).to_have_text("Saved.")
        expect(page.locator("#workout-rows tr").nth(1).locator(".rpe-chip")).to_have_text("RPE 7")

    def test_zones_have_width(self):
        page = self.page
        page.fill("#max-hr", "180")
        page.click("#max-hr-form button[type=submit]")
        bars = page.locator("#detail-zones [data-width]")
        expect(bars).to_have_count(5)
        widths = bars.evaluate_all("(items) => items.map((bar) => bar.getBoundingClientRect().width)")
        track = page.locator("#detail-zones").evaluate("(el) => el.getBoundingClientRect().width")
        self.assertTrue(any(w > 0 for w in widths))
        self.assertTrue(all(w < track for w in widths), "a zone bar fills the whole width: inline styles blocked?")

    def test_custom_splits(self):
        page = self.page
        page.select_option("#split-choice", "m:400")
        expect(page.locator("#split-body tbody tr").first).to_be_visible()
        self.assertGreater(page.locator("#split-body tbody tr").count(), 20)
        page.select_option("#split-choice", "")

    def test_plan_and_exports(self):
        page = self.page
        page.click("#nav-plan")
        expect(page.locator("#proposals-panel")).to_contain_text("Shorten the tempo session")
        expect(page.locator(".plan-exports a")).to_have_count(2)
        with page.expect_download() as download:
            page.locator(".plan-exports a").first.click()
        self.assertTrue(download.value.suggested_filename.endswith(".ics"))

    def test_progress(self):
        page = self.page
        page.click("#nav-progress")
        expect(page.locator(".records-table tbody tr").first).to_contain_text("1 km")
        expect(page.locator(".ef-dot")).to_have_count(2)
        page.locator(".record-effort").first.click()
        expect(page.locator("#library-view")).to_be_visible()

    def test_settings_and_gear(self):
        page = self.page
        page.click("#nav-settings")
        expect(page.locator("#inbox-panel")).to_be_visible()
        page.click("[data-gear-new]")
        page.fill("#gear-form [name=name]", "Road shoes")
        page.fill("#gear-form [name=start_km]", "100")
        page.click("#gear-form button[type=submit]")
        expect(page.locator(".gear-table tbody tr")).to_contain_text("Road shoes")
        width = page.locator(".gear-bar i").evaluate("(bar) => bar.getBoundingClientRect().width")
        self.assertGreater(width, 0, "the usage bar has no width: inline styles blocked?")
        page.click("#nav-library")
        page.locator(".workout-open").first.click()
        page.select_option("#workout-gear", label="Road shoes")
        expect(page.locator("#toast")).to_have_text("Saved.")
        page.click("#nav-settings")
        page.locator("[data-gear-edit]").first.click()
        page.once("dialog", lambda dialog: dialog.accept())
        page.click("[data-gear-delete]")
        expect(page.locator(".gear-table")).to_have_count(0)

    def test_load_and_routes(self):
        page = self.page
        page.click("#nav-progress")
        expect(page.locator("#load-panel")).to_contain_text("Training load")
        expect(page.locator("#heatmap-panel")).to_be_visible()
        # The routes map draws on its own; the base map is off, so nothing is requested from outside.
        points = "".join(f'<trkpt lat="{45 + i * 0.0027:.5f}" lon="9"><time>2026-11-01T07:{i:02d}:00Z</time></trkpt>' for i in range(60))
        gpx = f"<gpx><trk><type>running</type><trkseg>{points}</trkseg></trk></gpx>"
        added = page.request.post(f"{self.url}api/import?filename=e2e-route.gpx", data=gpx, headers={"X-Fit-Studio": "1"}).json()["added"]
        for workout_id in added:  # other tests expect the seven example workouts
            remove = urllib.request.Request(f"{self.url}api/workouts/{workout_id}", method="DELETE", headers={"X-Fit-Studio": "1"})
            self.addCleanup(urllib.request.urlopen, remove)
        page.click("#nav-library")
        page.click("#nav-progress")
        outside = []
        page.on("request", lambda request: request.url.startswith(self.url) or request.url.startswith("data:") or outside.append(request.url))
        page.click("#heatmap-panel [data-map-sport='']")
        expect(page.locator("#routes-map canvas")).to_be_visible()
        expect(page.locator("#heatmap-panel [data-map-sport=''][aria-pressed=true]")).to_have_count(1)
        page.click("#routes-map [data-map-zoom='1']")
        page.click("#routes-map [data-map-fit]")
        self.assertEqual(page.locator("#routes-map .map-tiles img").count(), 0)
        self.assertEqual(outside, [])
        page.click("#load-panel [data-basis=hr]")
        expect(page.locator("#load-panel")).to_be_visible()

    def test_compare_side_by_side(self):
        page = self.page
        opened = False
        for index in range(page.locator(".workout-open").count()):
            page.locator(".workout-open").nth(index).click()
            page.wait_for_timeout(400)
            if page.locator("[data-compare-with]").count():
                page.locator("[data-compare-with]").first.click()
                opened = True
                break
        self.assertTrue(opened, "no example workout has a comparable session")
        expect(page.locator("#compare-panel .compare-table tbody tr").first).to_be_visible()
        expect(page.locator("#compare-panel .gap-chart")).to_be_visible()
        page.click("[data-close-compare]")
        expect(page.locator("#compare-panel")).to_be_hidden()

    def test_basic_accessibility(self):
        page = self.page
        for view in ["library", "plan", "diary", "progress", "export", "settings"]:
            page.evaluate(f"showView('{view}')")
            page.wait_for_timeout(300)
            problems = page.evaluate("""() => {
              const visible = (el) => el.offsetParent !== null || el.getClientRects().length > 0;
              const named = (el) => (el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || el.title || el.textContent || '').trim()
                || (el.labels && el.labels.length) || el.closest('label');
              const out = [];
              for (const el of document.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea'))
                if (visible(el) && !named(el) && !(el.placeholder || '').trim()) out.push('no name: ' + el.outerHTML.slice(0, 80));
              for (const img of document.querySelectorAll('img')) if (!img.hasAttribute('alt')) out.push('no alt: ' + img.src);
              const ids = [...document.querySelectorAll('[id]')].map((el) => el.id);
              for (const id of new Set(ids.filter((id, i) => ids.indexOf(id) !== i))) out.push('duplicate id: ' + id);
              if (!document.documentElement.lang) out.push('no lang');
              return out;
            }""")
            self.assertEqual(problems, [], f"{view}: accessibility problems")

    def test_connect_an_assistant(self):
        page = self.page
        page.click("#nav-plan")
        expect(page.locator("#connect-client option")).to_have_count(11)
        page.select_option("#connect-client", "codex")
        expect(page.locator("#connect-body pre")).to_contain_text("[mcp_servers.fit-studio]")
        page.select_option("#connect-client", "chatgpt")
        expect(page.locator("#connect-body")).to_contain_text("context pack")
        page.select_option("#connect-client", "claude-desktop")
        expect(page.locator("#connect-body pre")).to_contain_text('"mcpServers"')

    def test_manifest(self):
        response = self.page.request.get(self.url + "static/manifest.webmanifest")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.json()["display"], "standalone")

    def test_italian(self):
        page = self.page
        page.click("#lang-switch")
        expect(page.locator("#nav-library")).to_contain_text("Archivio")
        expect(page.locator(".feel-section h3")).to_have_text("Com'è andata")
        page.click("#nav-progress")
        expect(page.locator("#records-panel h2")).to_have_text("Record di corsa")
        page.click("#lang-switch")

    def test_no_horizontal_overflow_on_a_phone(self):
        page = self.page
        page.set_viewport_size({"width": 375, "height": 812})
        for view in ["library", "plan", "diary", "progress", "export", "settings"]:
            page.evaluate(f"showView('{view}')")
            page.wait_for_timeout(300)
            overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            wide = page.evaluate("""() => [...document.querySelectorAll('body *')].filter((el) => el.getClientRects().length
              && el.getBoundingClientRect().right > document.documentElement.clientWidth + 1 && !el.closest('.table-wrap, .sidebar nav'))
              .slice(0, 5).map((el) => el.tagName + '.' + el.className)""")
            self.assertLessEqual(overflow, 1, f"{view} scrolls sideways on a 375 px screen: {wide}")


@unittest.skipIf(sync_playwright is None, "Playwright is not installed")
class SandboxTourTests(unittest.TestCase):
    """The guided tour in a sandbox: steps, the example assistant over MCP, its suggestion in Plan."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        where = prepare(Path(self.folder.name) / "Sandbox")
        self.app = create_app(where["library"], inbox=True)
        port = free_port()
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.time() + 15
        while not self.server.started and time.time() < deadline:
            time.sleep(0.05)
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(channel=os.environ.get("FIT_STUDIO_E2E_CHANNEL") or None)
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 900}, locale="en-GB")
        self.problems = []
        self.page.on("pageerror", lambda error: self.problems.append(f"page error: {error}"))
        self.page.on("console", lambda message: message.type == "error" and self.problems.append(f"console: {message.text}"))
        self.page.goto(f"http://127.0.0.1:{port}/#tour")

    def tearDown(self):
        self.browser.close()
        self.playwright.stop()
        self.server.should_exit = True
        self.thread.join(10)
        if self.app.state.watcher:
            self.app.state.watcher.stop()
        self.app.state.store.close()
        self.folder.cleanup()
        self.assertEqual(self.problems, [])

    def test_tour_and_example_assistant(self):
        page = self.page
        expect(page.locator("#nav-tour")).to_be_visible()
        expect(page.locator(".tour-step")).to_have_count(10)
        expect(page.locator(".flow-list li")).to_have_count(7)
        page.locator("[data-tour=assistant]").click()
        expect(page.locator(".tour-transcript")).to_contain_text("propose_change", timeout=30000)
        expect(page.locator(".tour-step.done")).to_have_count(1)
        page.click("#nav-plan")
        expect(page.locator("#proposals-panel")).to_contain_text("Threshold intervals 4 x 6 min")
        page.set_viewport_size({"width": 375, "height": 812})
        page.evaluate("showView('tour')")
        page.wait_for_timeout(300)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 1)


if __name__ == "__main__":
    unittest.main()
