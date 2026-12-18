"""One reviewed incident through the local HTTP service. Never contact a provider."""

import base64
import csv
import io
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_dashboard as web
from test_account import sample
from test_connected_case import assessment, example_case


class CurrentReviewTests(unittest.TestCase):
    start = web.DashboardTest.start
    stop = web.DashboardTest.stop
    request = web.DashboardTest.request
    selection = web.DashboardTest.selection

    def stub(self, name, **options):
        p = patch(name, **options)
        self.addCleanup(p.stop)
        return p.start()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name) / "approved.csv"
        case_file = self.out.with_name("case.json")
        self.now = datetime(2031, 2, 1, 9, 30, tzinfo=timezone.utc)
        package = example_case(self.now)
        case_file.write_text(json.dumps(package))
        env = patch.dict(os.environ, {"ARGUS_CONVERSION_ID": "12", "ARGUS_DAILY_LIMIT_USD": "25"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.stub("dashboard.DashboardHandler.log_message")
        for module in ("connected_case", "search_evidence", "google_ads"):
            self.stub(module + ".utc_now", return_value=self.now)
        self.model = self.stub("argus.ask_codex", return_value=assessment(package))
        self.warehouse = self.stub("search_evidence.subprocess.run", side_effect=self.read_warehouse)
        self.stub("keyword_planner.urlopen", side_effect=AssertionError("No real HTTP calls allowed"))
        self.planner = self.stub("google_ads.planner_lookup", return_value=dict(
            source="google-ads", checked_at=self.now.isoformat(),
            ideas=[dict(terms=["northwind detection"], average_monthly_searches="40")]))
        self.trends = self.stub("google_ads.trends_lookup", return_value=dict(
            source="google-trends", checked_at=self.now.isoformat(), terms=["northwind detection"]))
        common = dict(complete=True, customer_id="0000000000", currency="USD", sample=False, country="US",
                      time_zone="UTC", conversion_id="12", tracking_verified=True, load_id="current-1",
                      as_of=package["as_of"], loaded_at=self.now.isoformat())
        self.snapshot = dict(sample(), **common)
        self.snapshot.update(row_count=3, topic_id=package["topic_id"], topic="Northwind", campaign_id="987")
        del self.snapshot["sample_interest"]
        self.load = dict(common, row_count=1, targeting_verified=True, targeting_checked_at=self.now.isoformat())
        self.data = dict(model="live", scenario=package["topic_id"], preview=False)
        self.flags = ("--current-case", str(case_file), "--bigquery-view", "test.data.snapshot",
                   "--bigquery-keyword-view", "test.data.keywords", "--keyword-planner-customer", "0000000000",
                   "--comparison-campaign-id", "987", "--google-trends")
        self.start(*self.flags)
        self.addCleanup(self.stop)
        self.headers = self.credentials(self.server)

    @staticmethod
    def credentials(server):
        return {"Authorization": "Basic " + base64.b64encode(("argus:" + server.password).encode()).decode()}

    def test_protected_reads_writes_and_password_rotation(self):
        old = self.headers
        self.stop()
        self.start(*self.flags)
        for self.headers in ({}, old):
            for path in ("/", "/settings", "/export-status", "/export"):
                self.request(path, status=401)
            self.request("/run", self.data, status=401)
        self.model.assert_not_called()
        self.headers = self.credentials(self.server)
        self.assertTrue(self.request("/settings")["current"])

    def test_current_and_historical_destinations_are_independent(self):
        base = self.out.parent
        def open_at(*flags):
            with patch("dashboard.ROOT", base):
                return web.make_server(["--port", "0", *flags])
        with open_at() as demo:
            demo_path = demo.history.output
            demo_path.write_bytes(b"historical")
        with open_at(*self.flags) as first:
            path = first.history.output
            self.assertNotEqual(path, demo_path)
            self.assertIn("2031-02-01", str(path))
        with open_at(*self.flags) as same:
            self.assertEqual(path, same.history.output)
        with open_at(*(s if s != "987" else "789" for s in self.flags)) as other:
            self.assertNotEqual(path, other.history.output)
        self.assertEqual(demo_path.read_bytes(), b"historical")

    def read_warehouse(self, command, **options):
        if "test.data.snapshot" in command[-1]:
            rows = [dict(snapshot_json=json.dumps(self.snapshot))]
        else:
            self.assertIn("test.data.keywords", command[-1])
            inventory = dict(total=1, distinct_ids=1, invalid_rows=0, first_load="current-1",
                             last_load="current-1", matches=[], loads=[json.dumps(self.load)])
            rows = [dict(inventory_json=json.dumps(inventory))]
        return SimpleNamespace(stdout=json.dumps(rows))

    def check_held(self):
        run = self.request("/run", self.data)
        self.assertIsNone(run["token"])
        self.assertIsNone(run["campaign"])
        self.assertEqual(run["run"]["cases"][0]["decision"], "hold")
        self.assertFalse(self.out.exists())

    def test_current_case_through_approval_and_verified_download(self):
        self.assertTrue(self.request("/settings")["current"])
        run = self.request("/run", self.data)
        self.assertTrue(run["token"], run["run"]["cases"][0].get("reason"))
        self.assertEqual(self.warehouse.call_count, 2)
        for reader in (self.model, self.planner, self.trends):
            reader.assert_called_once()
        self.assertFalse(run["campaign"]["sample"])
        self.assertFalse(self.out.exists())
        selection = self.selection(run)
        self.assertEqual(selection["daily_budget"], 25)
        self.assertEqual(selection["keywords"], ["northwind detection"])
        receipt = self.request("/approve", selection)["export"]
        self.assertEqual(self.request("/export-status")["export"], receipt)
        raw = self.request(receipt["download"])
        self.assertEqual(raw, self.out.read_bytes())
        rows = list(csv.DictReader(io.StringIO(raw.decode())))
        self.assertEqual([r["Campaign status"] for r in rows if r["Campaign type"]], ["Paused"])
        self.assertTrue(all("Northwind" in r["Campaign"] for r in rows))
        self.request("/approve", selection, status=409)

    def test_no_reads_before_fit_or_on_a_mixed_mode(self):
        self.request("/search-evidence?scenario=northwind-identity", status=400)
        for change in (dict(model="mock"), dict(scenario="artex")):
            self.request("/run", dict(self.data, **change), status=400)
        self.model.assert_not_called()
        self.model.return_value["decisions"][0]["supporting_quote"] = "Unrelated"
        self.check_held()
        self.warehouse.assert_not_called()

    def test_incomplete_or_mismatched_account_never_uses_demo_data(self):
        with patch.dict(self.snapshot, campaign_id="555"):
            self.check_held()
        with patch.dict(self.load, complete=False):
            self.check_held()
        self.planner.assert_not_called()
        self.trends.assert_not_called()
        with patch.dict(self.planner.return_value, source="unconfigured"):
            self.check_held()

    def test_refresh_required_for_changed_account_limits_or_old_data(self):
        selection = self.selection(self.request("/run", self.data))
        with patch.dict(os.environ, ARGUS_DAILY_LIMIT_USD="15"):
            self.request("/approve", selection, status=400)
        with patch("google_ads.utc_now", return_value=self.now + timedelta(minutes=61)):
            self.request("/approve", selection, status=400)
        self.assertFalse(self.out.exists())
