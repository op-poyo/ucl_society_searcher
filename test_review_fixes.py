import contextlib
import csv
import importlib
import io
import json
import os
import runpy
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from unittest.mock import patch
from urllib.request import Request, urlopen

import app
import dashboard
from csv_io import write_csv


class ReviewFixTests(unittest.TestCase):
    def setUp(self):
        self.context = contextlib.ExitStack()
        self.addCleanup(self.context.close)
        self.root = Path(self.context.enter_context(TemporaryDirectory()))

    def test_remember_off_removes_saved_key(self):
        key_file = self.root / ".tinyfish.key"
        self.context.enter_context(patch.object(app, "KEY_FILE", key_file))
        self.context.enter_context(patch.dict(app.S))
        self.context.enter_context(patch.dict(os.environ, {"TINYFISH_API_KEY": ""}))
        server = self.context.enter_context(app.ThreadingHTTPServer(("127.0.0.1", 0), app.H))
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        def save(key, remember):
            request = Request(f"http://127.0.0.1:{server.server_port}/api/key",
                              data=json.dumps({"key": key, "remember": remember}).encode(),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=5) as response:
                self.assertEqual(response.status, 200)

        save("remembered-fixture", True)
        self.assertEqual(app._initial_key(), "remembered-fixture")
        save("memory-only-fixture", False)
        self.assertEqual(app.S["key"], "memory-only-fixture")
        self.assertFalse(key_file.exists())
        self.assertEqual(app._initial_key(), "")

    def test_check_reports_failure_exit_status(self):
        fake_tf = ModuleType("tf")
        fake_tf.search = lambda *_: {"results": []}
        fake_tf.fetch = lambda *_: {"pages": []}
        fake_tf.page_text = json.dumps

        def unavailable(*_):
            raise RuntimeError("offline fixture")

        path = str(Path(__file__).with_name("check.py"))
        with patch.dict(sys.modules, {"tf": fake_tf}), contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(path, run_name="__main__")
            fake_tf.search = unavailable
            with self.assertRaises(SystemExit) as exc:
                runpy.run_path(path, run_name="__main__")
            self.assertEqual(exc.exception.code, 1)

    def failed_price_refresh(self, previous_url, current_url="https://example.invalid"):
        fake_tf = ModuleType("tf")
        fake_tf.agent = lambda *_, **__: {"status": "COMPLETED", "result": {}}
        self.context.enter_context(patch.dict(sys.modules, {"tf": fake_tf}))
        prices = importlib.import_module("prices")
        self.context.enter_context(patch.object(prices, "tf", fake_tf))
        cwd = Path.cwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.root)
        write_csv("registry.csv", ["your_name", "status", "url"], [
            {"your_name": "Example", "status": "confirmed", "url": current_url},
        ])
        old = {"society": "Example", "tiers": "Standard £10", "cheapest_paid": "£10.00",
               "signed_up": "yes", "checked_at": "2026-01-01", "live_view": "legacy link",
               "url": previous_url}
        write_csv("societies.csv", list(old), [old], encoding="utf-8-sig")
        with patch.object(sys, "argv", ["prices.py"]), contextlib.redirect_stdout(io.StringIO()):
            prices.main()
        with Path("societies.csv").open(encoding="utf-8-sig", newline="") as stream:
            row = next(csv.DictReader(stream))
        return old, row

    def test_failed_price_refresh_keeps_previous_values_and_drops_legacy_links(self):
        old, row = self.failed_price_refresh("https://example.invalid")
        for field in ("tiers", "cheapest_paid", "signed_up", "checked_at"):
            self.assertEqual(row[field], old[field])
        self.assertNotIn("live_view", row)

    def test_failed_price_refresh_keeps_values_for_equivalent_urls(self):
        old, row = self.failed_price_refresh(
            "HTTPS://EXAMPLE.INVALID/clubs-societies/Example/#join",
            "https://example.invalid/clubs-societies/Example#membership",
        )
        for field in ("tiers", "cheapest_paid", "signed_up", "checked_at"):
            self.assertEqual(row[field], old[field])

    def test_failed_price_refresh_does_not_restore_previous_data_for_a_changed_url(self):
        old, row = self.failed_price_refresh("https://old-society.example.invalid")
        self.assertEqual(row["url"], "https://example.invalid")
        self.assertEqual(row["page_status"], "error")
        self.assertEqual(row["tiers"], "")
        self.assertEqual(row["cheapest_paid"], "")
        self.assertEqual(row["signed_up"], "unknown")
        self.assertNotEqual(row["checked_at"], old["checked_at"])

    def test_dashboard_and_app_omit_legacy_live_view(self):
        write_csv(self.root / "events.csv", ["event", "live_view"],
                  [{"event": "Meetup", "live_view": "legacy link"}])
        expected = {"cols": ["event"], "rows": [{"event": "Meetup"}]}
        with patch.object(dashboard, "HERE", self.root), patch.object(app, "HERE", self.root):
            self.assertEqual(dashboard.load("events.csv"), expected)
            self.assertEqual(app.read_csv("events.csv"), expected)

    def test_csv_write_failure_preserves_the_previous_file(self):
        path = self.root / "data.csv"
        write_csv(path, ["price"], [{"price": "£10"}])
        old = path.read_bytes()

        def failing_rows():
            yield {"price": "£12"}
            raise ValueError("interrupted writer")

        with self.assertRaises(ValueError):
            write_csv(path, ["price"], failing_rows())
        self.assertEqual(path.read_bytes(), old)
        self.assertEqual(list(self.root.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
