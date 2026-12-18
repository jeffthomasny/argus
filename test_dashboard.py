"""Approval, independent tabs, restart, and recovery checks. All data stays local."""

import csv
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from approvals import Approvals, Expired
from dashboard import DashboardHandler, make_server
from argus import ROOT
from history_check import verify


TAB = "a" * 32
SECOND = "b" * 32


class DashboardTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "approved.csv"
        quiet = patch.object(DashboardHandler, "log_message")
        quiet.start()
        self.addCleanup(quiet.stop)
        self.start()
        self.addCleanup(self.stop)

    def start(self, *extra):
        self.server = make_server(["--output", str(self.out), "--port", "0", *extra])
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, path, data=None, tab=TAB, status=200):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            conn.request("POST" if data is not None else "GET", path,
                         json.dumps(data) if data is not None else None,
                         {"Content-Type": "application/json", "X-Argus-Review": tab, **getattr(self, "headers", {})})
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(status, response.status, raw[:200])
            self.assertEqual("no-store", response.headers.get("Cache-Control"))
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw
        finally:
            conn.close()

    def run_case(self, scenario="artex", tab=TAB, preview=False):
        return self.request("/run", dict(model="mock", scenario=scenario, preview=preview), tab)

    def selection(self, run, tab=TAB):
        token = run["token"]
        self.request("/reviewed", dict(token=token), tab)
        camp = run["campaign"]
        terms = [word for group in camp["groups"] for word, _ in group["keywords"]]
        return dict(token=token, keywords=terms, daily_budget=camp["daily_budget"])

    def save(self, scenario="artex", tab=TAB):
        return self.request("/approve", self.selection(self.run_case(scenario, tab), tab), tab)["export"]

    def test_full_workflow_matches_terminal_and_reopens(self):
        self.assertIsNone(self.request("/export-status")["export"])
        self.assertIn(b"Use simulated results", self.request("/"))
        for scenario, n in (("artex", 5), ("okta", 4)):
            run = self.run_case(scenario)
            self.assertEqual([x["decision"] for x in run["run"]["cases"]], ["fit", "decline"])
            payload = self.selection(run)
            preview = self.run_case(scenario, preview=True)
            self.assertIsNone(preview["token"])
            self.assertEqual(preview["run"]["cases"][0]["decision"], "hold")
            receipt = self.request("/approve", payload)["export"]
            raw = self.request(receipt["download"])
            self.assertEqual(receipt["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(receipt["context"]["scenario"], scenario)
            self.assertEqual(receipt["context"]["advertiser"], "Artemis Security")
            rows = list(csv.DictReader(io.StringIO(raw.decode())))
            self.assertEqual([r["Campaign status"] for r in rows if r["Campaign type"]], ["Paused"])
            self.assertEqual({r["Campaign"] for r in rows}, {receipt["campaign"]})
            self.assertEqual(len(rows), 21 + n)
            self.assertEqual([r["Keyword"] for r in rows if r["Ad group"] and r["Keyword"]], payload["keywords"])
            self.request("/approve", payload, status=409)
            self.stop()
            self.start()
            self.assertEqual(self.request("/export-status")["export"], receipt)
            self.assertEqual(self.request(receipt["download"]), raw)
            self.assertEqual(list(self.out.parent.glob("*.csv")), [self.out])
            cli = self.out.parent / "terminal" / "full.csv"
            subprocess.run([sys.executable, "-B", str(ROOT / "argus.py"), "--google-ads", "--model", "mock",
                            "--scenario", scenario, "--output", str(cli)], input="APPROVE\n",
                           text=True, capture_output=True, timeout=10, check=True)
            self.assertEqual(raw, cli.read_bytes())

    def test_unverified_file_is_preserved_and_never_downloaded(self):
        self.out.write_bytes(b"Old unrelated campaign")
        self.assertEqual(self.request("/export-status"), {"export": None, "unverified": True})
        self.request("/export", status=404)
        self.request("/approve", self.selection(self.run_case()), status=400)
        self.assertEqual(self.out.read_bytes(), b"Old unrelated campaign")

    def test_changed_file_is_quarantined(self):
        receipt = self.save()
        self.out.write_bytes(b"unrelated")
        self.assertIsNone(self.request("/export-status")["export"])
        self.request(receipt["download"], status=404)
        self.request("/approve", self.selection(self.run_case()), status=400)
        self.assertEqual(self.out.read_bytes(), b"unrelated")

    def test_wrong_receipt_and_missing_file(self):
        receipt = self.save()
        with self.server.history.transaction() as db:
            db.execute("UPDATE receipts SET details='{}'")
        self.assertIsNone(self.request("/export-status")["export"])
        self.request(receipt["download"], status=404)
        self.out.unlink()
        self.assertIsNone(self.request("/export-status")["export"])

    def test_two_tabs_are_independent_old_download_cannot_switch_incidents(self):
        a = self.selection(self.run_case())
        b = self.selection(self.run_case("okta", SECOND), SECOND)
        self.request("/approve", a, SECOND, status=409)
        first = self.request("/approve", a)["export"]
        last = self.request("/approve", b, SECOND)["export"]
        self.assertNotEqual(first["id"], last["id"])
        self.request(first["download"], status=404)
        self.assertIn(b"Okta support incident", self.request(last["download"]))
        with self.server.history.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM receipts").fetchone()[0], 2)

    def test_evidence_required_and_approval_is_one_use(self):
        run = self.run_case()
        self.request("/approve", dict(token=run["token"], keywords=["artex detection"], daily_budget=20), status=400)
        self.assertFalse(self.out.exists())
        payload = self.selection(run)
        def decide(_):
            try:
                return self.server.history.decide(hashlib.sha256(TAB.encode()).hexdigest(),
                                                 payload["token"], True, payload["keywords"], 20)["status"]
            except Expired:
                return "expired"
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(decide, range(4)))
        self.assertCountEqual(results, ["Paused", "expired", "expired", "expired"])

    def test_decline_supersession_and_expiry(self):
        early = self.selection(self.run_case())
        current = self.selection(self.run_case())
        self.request("/approve", early, status=409)
        self.request("/decline", current)
        self.request("/approve", current, status=409)
        stale = self.selection(self.run_case())
        with patch("approvals.REVIEW_SECONDS", -1):
            self.request("/approve", stale, status=409)
        self.assertFalse(self.out.exists())
        self.save()
        saved = self.out.read_bytes()
        self.request("/decline", self.selection(self.run_case("okta")))
        self.assertEqual(saved, self.out.read_bytes())

    def test_restart_invalidates_pending_and_changes_to_account_hide_file(self):
        receipt = self.save()
        stale = self.selection(self.run_case())
        self.stop()
        self.start()
        self.request("/approve", stale, status=409)
        self.assertEqual(self.request("/export-status")["export"], receipt)
        other = Approvals(self.out, "other-account")
        self.assertIsNone(other.read())

    def test_changed_inputs_cannot_inherit_an_approval(self):
        old = self.save()
        original = self.out.read_bytes()
        self.stop()
        self.start("--signal-feed", str(ROOT / "fixtures/sample_feed.json"))
        self.assertTrue(self.request("/export-status")["unverified"])
        self.request(old["download"], status=404)
        self.assertEqual(self.request("/settings")["feed"], "artex")
        self.assertEqual(self.out.read_bytes(), original)
        self.stop()
        self.start()
        self.assertEqual(self.request(old["download"]), original)

    def test_wrong_selection_does_not_consume_approval(self):
        payload = self.selection(self.run_case())
        for terms in ([], ["artex detection"] * 2, ["artex incident response"], ["unrelated"],
                      ["artex containment checklist"], None):
            self.request("/approve", dict(payload, keywords=terms), status=400)
        for value in (None, 0, -1, True, 1.002, 1000001):
            self.request("/approve", dict(payload, daily_budget=value), status=400)
        self.assertFalse(self.out.exists())
        receipt = self.request("/approve", dict(payload, daily_budget=17.5, keywords=["artex attack detection"]))["export"]
        self.assertEqual(len(receipt["groups"]), 1)
        self.assertEqual(receipt["daily_budget"], 17.5)
        self.assertEqual(self.out.read_bytes().count(b"Responsive search ad"), 2)

    def test_failure_before_durable_approval_does_not_replace_previous(self):
        receipt = self.save()
        payload = self.selection(self.run_case("okta"))
        with patch("approvals.export_campaign", side_effect=OSError("disk unavailable")):
            self.request("/approve", payload, status=503)
        self.assertEqual(self.request("/export-status")["export"], receipt)
        self.request("/approve", payload)

    def test_recover_interrupted_save_before_or_after_replace(self):
        self.save()
        for after, name in [(False, "okta"), (True, "artex")]:
            payload = self.selection(self.run_case(name))
            real_replace = os.replace
            def interrupted(src, dest):
                if Path(dest) == self.out:
                    if after:
                        real_replace(src, dest)
                    raise sqlite3.OperationalError("interrupted finalization")
                real_replace(src, dest)
            with patch("approvals.os.replace", side_effect=interrupted):
                self.request("/approve", payload, status=503)
            self.stop()
            self.start()
            latest = self.request("/export-status")["export"]
            self.assertEqual(latest["context"]["scenario"], name)
            self.assertEqual(self.request(latest["download"]), self.out.read_bytes())
            self.request("/approve", payload, status=409)
            self.assertEqual(len(list(self.out.parent.glob("*.csv"))), 1)

    def test_offline_history_snapshot_and_clean_restore(self):
        self.save()
        latest = self.save("okta")
        pending = self.selection(self.run_case())
        db = self.server.history.db
        status = verify(db)
        self.assertEqual(status["approved"], 2)
        self.assertEqual(status["latest_sha256"], latest["sha256"])
        copy = self.out.parent / "archive"
        self.assertEqual(verify(db, copy), status)
        with self.assertRaises(FileExistsError):
            verify(db, copy)
        self.assertEqual((copy / self.out.name).read_bytes(), self.out.read_bytes())
        self.stop()
        self.out = copy / self.out.name
        self.start()
        self.assertEqual(self.request("/export-status")["export"], latest)
        self.request("/approve", pending, status=409)

    def test_history_copy_restores_interrupted_delivery_without_reanalysis(self):
        latest = self.save()
        history = self.server.history
        with history.transaction() as db:
            db.execute("UPDATE reviews SET state='publishing'")
        self.out.write_bytes(b"unverified")
        with self.assertRaises(ValueError):
            verify(history.db)
        copy = self.out.parent / "recovery"
        self.assertEqual(verify(history.db, copy)["latest_sha256"], latest["sha256"])
        self.assertEqual(self.out.read_bytes(), b"unverified")
        with history.transaction() as db:
            db.execute("UPDATE receipts SET content=?", (b"changed",))
        with self.assertRaises(ValueError):
            verify(history.db, self.out.parent / "reject")
        self.assertFalse((self.out.parent / "reject").exists())

    def test_missing_evidence_empty_articles_and_model_failure(self):
        self.server.articles = []
        run = self.run_case()
        self.assertFalse(run["run"]["qualifying_count"])
        self.assertIsNone(run["run"]["selected"])
        self.assertIsNone(run["token"])
        self.assertFalse(self.out.exists())
        self.stop()
        self.start()
        with patch("argus.ask_codex", side_effect=ValueError("offline")):
            result = self.request("/run", {"model": "live", "preview": False})
        self.assertIsNone(result["token"])
        self.assertTrue(result["run"]["error"])
        self.assertIsNotNone(self.run_case()["token"])

    def test_account_hold_clears_status(self):
        self.server.demo_search = {}
        result = self.run_case()
        self.assertIsNone(result["token"])
        self.assertEqual(result["run"]["cases"][0]["decision"], "hold")
        self.assertIsNone(result["run"]["selected"])
        self.assertEqual(result["run"]["qualifying_count"], 0)

    def test_signal_feed_and_mismatched_topic(self):
        self.stop()
        self.start("--signal-feed", str(ROOT / "fixtures/sample_feed.json"))
        case = self.run_case()["run"]["cases"][0]
        self.assertEqual(case["coverage_source"], "sample_feed")
        self.assertGreaterEqual(case["publisher_count"], 2)
        self.request("/run", dict(model="mock", scenario="okta", preview=False), status=400)
        self.request("/opportunities?scenario=okta", status=400)

    def test_unavailable_data_and_controlled_paths(self):
        self.request("/run", {"model":"mock", "preview":"no"}, status=400)
        self.request("/opportunities?scenario=unknown", status=400)
        self.request("/search-evidence?topic=artex&as_of=invalid", status=400)
        self.request("/unknown", status=404)
        self.request("/run", dict(model="mock", preview=False), "", status=400)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
