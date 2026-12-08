"""Choosing the watched folder with the operating system's own dialog (the dialog process is replaced here)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient  # noqa: E402

from fit_studio import app as app_module  # noqa: E402
from fit_studio.app import NoFolderDialog, choose_folder, create_app  # noqa: E402

HEADERS = {"X-Fit-Studio": "1"}


def finished(stdout: str, code: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr="")


class ChooseFolderTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.folder.name)
        self.app = create_app(self.root / "library", inbox=True)
        self.client = TestClient(self.app, base_url="http://127.0.0.1")

    def tearDown(self):
        if self.app.state.watcher:
            self.app.state.watcher.stop()
        self.app.state.mcp_http.stop()
        self.app.state.store.close()
        self.folder.cleanup()

    def test_macos_dialog_gets_start_and_prompt_as_arguments(self):
        # Quotes test the AppleScript escaping; Windows does not allow " in names, so only the apostrophe there.
        start = self.root / ("it's quoted" if os.name == "nt" else "it's \"quoted\"")
        start.mkdir()
        with mock.patch.object(app_module.sys, "platform", "darwin"), \
                mock.patch.object(app_module.subprocess, "run", return_value=finished("/Users/a/Runs/\n")) as run:
            self.assertEqual(choose_folder(start), "/Users/a/Runs")
        command = run.call_args.args[0]
        self.assertEqual(command[0], "osascript")
        self.assertEqual(command[-2:], [str(start), "Folder to watch for new workouts"])
        self.assertTrue(all(str(start) not in part for part in command[:-2]))  # never inside the script

    def test_cancel_or_failure_returns_none(self):
        with mock.patch.object(app_module.sys, "platform", "darwin"):
            with mock.patch.object(app_module.subprocess, "run", return_value=finished("\n")):
                self.assertIsNone(choose_folder(self.root))
            with mock.patch.object(app_module.subprocess, "run", return_value=finished("", 1)):
                self.assertIsNone(choose_folder(self.root))
            with mock.patch.object(app_module.subprocess, "run", side_effect=OSError("no osascript")):
                self.assertIsNone(choose_folder(self.root))

    def test_container_has_no_dialog(self):
        with mock.patch.object(app_module, "LISTEN_HOST", "0.0.0.0"):  # noqa: S104 - the container setting
            with self.assertRaises(NoFolderDialog):
                choose_folder(self.root)

    def test_endpoint_returns_the_choice_and_saving_starts_watching(self):
        chosen = self.root / "Runs"
        chosen.mkdir()
        with mock.patch.object(app_module, "choose_folder", return_value=str(chosen)):
            response = self.client.post("/api/watch/choose", headers=HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"folder": str(chosen)})
        self.assertNotEqual(self.client.get("/api/watch").json()["folder"], str(chosen))  # choosing alone changes nothing
        saved = self.client.put("/api/watch", json={"enabled": True, "folder": str(chosen)}, headers=HEADERS)
        self.assertEqual(saved.json()["folder"], str(chosen.resolve()))

    def test_endpoint_cancel_unavailable_busy_and_cross_site(self):
        with mock.patch.object(app_module, "choose_folder", return_value=None):
            self.assertEqual(self.client.post("/api/watch/choose", headers=HEADERS).json(), {"folder": None})
        with mock.patch.object(app_module, "choose_folder", side_effect=NoFolderDialog("No folder dialog here.")):
            self.assertEqual(self.client.post("/api/watch/choose", headers=HEADERS).status_code, 501)
        self.assertTrue(self.app.state.dialog_lock.acquire(blocking=False))
        try:
            self.assertEqual(self.client.post("/api/watch/choose", headers=HEADERS).status_code, 409)
        finally:
            self.app.state.dialog_lock.release()
        self.assertEqual(self.client.post("/api/watch/choose").status_code, 403)  # without the page's own header


if __name__ == "__main__":
    unittest.main()
