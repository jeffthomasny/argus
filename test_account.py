"""Offline account, demand, economics and export checks. No ad account required."""

import csv
import io
import json
import os
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from argus import FIXTURES, evaluate_run
from google_ads import build_campaign, campaign_evidence, export_campaign, pilot_settings, preflight, selected_campaign
from keyword_planner import annotate_candidates, planner_lookup, trends_lookup
from search_evidence import file_snapshot, search_report, validate_snapshot


def sample():
    return file_snapshot(FIXTURES / "search_evidence.json")


class SnapshotTests(unittest.TestCase):
    def test_sample_totals_and_returns(self):
        report = sample()
        totals = list(map(sum, zip(*(week for keyword in report["keywords"] for week in keyword["weekly"][-4:]))))
        self.assertEqual(totals, [13775, 806, 75, 5919])
        self.assertEqual(round(totals[3] / totals[2], 2), 78.92)
        costs = totals[3] + report["other_costs"]
        self.assertEqual(round(100 * (report["attributed_revenue"] / costs - 1), 1), 31.5)
        self.assertNotIn("attributed_revenue", file_snapshot(FIXTURES / "search_evidence_okta.json"))

    def test_unsupported_snapshot(self):
        for field, value in (
            ("as_of", "2026-12-11"), ("as_of", "2026-12-11T01:00:00Z"),
            ("currency", "EUR"), ("sample", 1), ("sample_interest", None),
            ("sample_interest", [""]), ("sample", False), ("target_cpl", True),
            ("target_cpl", float("inf")), ("attributed_revenue", 1),
            ("other_costs", 0), ("conversion", "Unqualified demo view"), ("keywords", []),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_snapshot({**sample(), field: value})

    def test_inconsistent_keyword(self):
        for field, value in (
            ("query", {"q": "bad"}), ("match", "unrecognized"),
            ("weekly", [[1, 2, 0, 0]] * 8), ("weekly", [[1, 1, -1, 0]] * 8),
            ("weekly", [[1, 0, 0, 0]] * 7), ("weekly", [[1, 0, 0, float("nan")]] * 8),
            ("weekly_financials", [[1, 1]] * 4), ("weekly_financials", [[1, -1]] * 4),
            ("weekly_financials", [None, None, None, [9601, 0]]),
        ):
            report = sample()
            report["keywords"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_snapshot(report)
        report = sample()
        report["keywords"].append(report["keywords"][0])
        with self.assertRaises(ValueError):
            validate_snapshot(report)

    def test_partial_weekly_costs_do_not_invent_totals(self):
        report = sample()
        report["keywords"][0]["weekly_financials"][0] = None
        self.assertIsNone(validate_snapshot(report)["keywords"][0]["weekly_financials"][0])

    def test_complete_weekly_fallback_reconciles_with_report(self):
        for field in ("attributed_revenue", "other_costs"):
            report = sample()
            row = report["keywords"][0]
            amount = row.pop(field)
            self.assertNotIn(field, validate_snapshot(report)["keywords"][0])
            for change in (-amount, 1):
                with self.subTest(field=field, change=change), self.assertRaises(ValueError):
                    validate_snapshot({**report, field: report[field] + change})

    def test_omitted_keyword_total_still_has_a_weekly_lower_bound(self):
        for index, field in enumerate(("attributed_revenue", "other_costs")):
            report = sample()
            row = report["keywords"][0]
            row[field] = None
            missing = row["weekly_financials"][0][index]
            row["weekly_financials"][0] = None
            self.assertIsNone(validate_snapshot(report)["keywords"][0][field])
            report[field] -= missing
            validate_snapshot(report)
            report[field] -= 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_snapshot(report)

    def test_bid_boundaries_and_tracking(self):
        report = sample()
        for key in report["keywords"]:
            for week in key["weekly"]:
                week[2] = 0
        for count, expected in ((0, None), (1, "Manual CPC"), (14, "Manual CPC"), (15, "Maximize conversions")):
            report["keywords"][0]["weekly"][-1][2] = count
            settings = pilot_settings(report, 3)
            self.assertEqual(settings["bidding"], expected)
            self.assertEqual(bool(settings["daily_budget"]), bool(count))
        for changed in ({"conversion": "Unqualified demo view"}, {"target_cpl": 0},
                        {"sample": False, "tracking_verified": False}):
            self.assertIsNone(pilot_settings({**report, **changed}, 3)["daily_budget"])

    def test_manual_bid_cannot_round_up_above_the_economic_limit(self):
        report = file_snapshot(FIXTURES / "search_evidence_okta.json")
        settings = pilot_settings(report, 3)
        self.assertEqual(settings["max_cpc"], 5.16)
        self.assertLessEqual(settings["max_cpc"], settings["observed_cpc"])
        report["target_cpl"] = 0.05
        settings = pilot_settings(report, 3)
        self.assertLess(settings["max_economic_cpc"], 0.01)
        for field in ("max_cpc", "daily_budget", "bidding"):
            self.assertIsNone(settings[field])


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.run_data = evaluate_run("mock", generate_ad=False)
        self.case = self.run_data["selected"]
        # A hypothetical upstream verification step has cleared the story for account review.
        self.case["coverage_source"] = "imported"
        self.cutoff = self.run_data["as_of"]
        # Pin the simulated clock to the report date for positive connector checks.
        self.now = datetime.fromisoformat(self.cutoff.replace("Z", "+00:00")) + timedelta(hours=6)
        self.stub("search_evidence.utc_now", return_value=self.now)
        self.stub("google_ads.utc_now", return_value=self.now)
        self.bq = self.stub("search_evidence.subprocess.run")
        self.http = self.stub("keyword_planner.urlopen")
        environment = patch.dict(os.environ, {
            "ARGUS_CONVERSION_ID": "12", "ARGUS_DAILY_LIMIT_USD": "25",
            "GOOGLE_ADS_ACCESS_TOKEN": "offline-test-only",
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.scope = dict(planner_customer="0000000000", expected_campaign_id="246")
        self.flags = dict(inventory_view="test.data.keywords", performance_view="test.data.snapshot",
                          google_trends=True, **self.scope)
        common = dict(complete=True, customer_id="0000000000", currency="USD", sample=False,
                      country="US", time_zone="UTC", conversion_id="12", tracking_verified=True,
                      load_id="review-1", as_of=self.cutoff, loaded_at=self.now.isoformat())
        self.snapshot = {**sample(), **common, "row_count": 3, "campaign_id": "246"}
        del self.snapshot["sample_interest"]
        self.load = dict(common, row_count=1, targeting_verified=True, targeting_checked_at=self.now.isoformat())
        self.inv = dict(total=1, distinct_ids=1, invalid_rows=0, first_load="review-1",
                        last_load="review-1", matches=[])
        self.row = dict(keyword="artex detection", match_type="Exact", active=True, ad_group="Triage",
                        matched_terms=["artex"], observed_search_terms=["artex exposure"],
                        impressions=24, clicks=1, spend=2.5, qualified_leads=0)
        self.planner = self.stub("google_ads.planner_lookup", return_value=dict(
            source="google-ads", checked_at=self.now.isoformat(),
            ideas=[dict(terms=["artex detection"], average_monthly_searches="40")],
        ))
        self.trends = self.stub("google_ads.trends_lookup", return_value=dict(
            source="google-trends", checked_at=self.now.isoformat(), terms=["artex detection"],
        ))

    def stub(self, name, **kwargs):
        p = patch(name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    @staticmethod
    def response(rows):
        return SimpleNamespace(stdout=json.dumps(rows))

    def evidence(self, *, loads=None, rows=None):
        inventory = dict(self.inv, loads=[json.dumps(self.load)] if loads is None else loads)
        self.bq.side_effect = [
            self.response([dict(snapshot_json=json.dumps(self.snapshot))]),
            self.response([dict(inventory_json=json.dumps(inventory))] if rows is None else rows),
        ]
        return campaign_evidence(self.case, self.cutoff, **self.flags)

    def held(self, evidence):
        campaign = build_campaign(self.run_data, evidence)
        self.assertFalse(campaign["groups"])
        self.assertTrue(campaign["hold_reason"])
        self.assertIsNone(campaign["daily_budget"])
        self.assertIsNone(campaign["bidding"])
        with self.assertRaises(ValueError):
            selected_campaign(campaign, ["artex detection"], 10)

    def test_demo_runs_without_connectors(self):
        self.case["coverage_source"] = "simulated"
        campaign = build_campaign(self.run_data)
        self.assertEqual(campaign["daily_budget"], 33.33)
        self.assertTrue(campaign["sample"])
        with self.assertRaisesRegex(ValueError, "Demo campaigns"):
            selected_campaign(campaign, **self.scope)
        for connector in (self.http, self.bq, self.planner, self.trends):
            connector.assert_not_called()

    def test_partial_or_mixed_configuration_holds_without_reads(self):
        self.held(campaign_evidence(self.case, self.cutoff, snapshot=sample()))
        for flags in ({"google_trends": True}, {"inventory_view": self.flags["inventory_view"]},
                      {"planner_customer": self.flags["planner_customer"]}, self.flags):
            self.held(campaign_evidence(self.case, self.cutoff, snapshot=sample(), **flags))
        self.held(campaign_evidence(self.case, self.cutoff, snapshot=self.snapshot))
        self.bq.assert_not_called()
        self.planner.assert_not_called()

    def test_stale_demo_cutoff_and_unset_limits_cannot_export(self):
        with patch.dict(self.case, {"coverage_source": "simulated"}):
            self.held(campaign_evidence(self.case, self.cutoff, **self.flags))
        with patch("search_evidence.utc_now", return_value=self.now + timedelta(days=1)):
            self.held(campaign_evidence(self.case, self.cutoff, **self.flags))
        with patch.dict(os.environ, {"ARGUS_DAILY_LIMIT_USD": "invalid"}):
            self.held(campaign_evidence(self.case, self.cutoff, **self.flags))
        self.bq.assert_not_called()

    def test_warehouse_errors_and_wrong_snapshot(self):
        complete = dict(snapshot_json=json.dumps(self.snapshot))
        for rows in ([], [complete, complete], [dict(snapshot_json=json.dumps(sample()))],
                     [dict(snapshot_json=json.dumps({**self.snapshot, "topic_id": "other"}))],
                     [dict(snapshot_json="bad-json")]):
            self.bq.return_value = self.response(rows)
            report, error = search_report(self.cutoff, "artex", view=self.flags["performance_view"])
            self.assertTrue(error)
            self.assertIsNone(report)
        self.bq.side_effect = OSError("unavailable")
        self.held(campaign_evidence(self.case, self.cutoff, **self.flags))

    def test_unproven_empty_result_stays_on_watch(self):
        for evidence in (self.evidence(rows=[]), self.evidence(loads=[]),
                         self.evidence(loads=[json.dumps(self.load)] * 2)):
            self.held(evidence)
            self.assertTrue(all(c["decision"] == "Watch" for c in evidence["mining"]["candidates"]))
        self.planner.assert_not_called()
        self.trends.assert_not_called()

    def test_complete_no_match_allows_review_with_account_ceiling(self):
        evidence = self.evidence()
        self.assertTrue(evidence["keyword_pull"]["verified"])
        campaign = build_campaign(self.run_data, evidence)
        self.assertFalse(campaign["sample"])
        self.assertEqual(campaign["daily_budget"], 25)
        self.assertEqual(campaign["start_date"], self.now.date().isoformat())
        self.assertEqual(campaign["end_date"], (self.now.date() + timedelta(days=2)).isoformat())
        selected = selected_campaign(campaign, **self.scope)
        self.assertEqual(selected["groups"][0]["keywords"], [["artex detection", "Exact"]])
        with self.assertRaisesRegex(ValueError, "account limit"):
            selected_campaign(campaign, daily_budget=25.01, **self.scope)
        with patch("google_ads.utc_now", return_value=self.now + timedelta(minutes=61)):
            with self.assertRaisesRegex(ValueError, "Refresh account"):
                selected_campaign(campaign, **self.scope)
        for call in self.bq.call_args_list:
            self.assertIn("--maximum_bytes_billed=1000000000", call.args[0])
            self.assertIn("--parameter=cutoff:TIMESTAMP:" + self.cutoff, call.args[0])
        inventory_query = self.bq.call_args.args[0][-1]
        self.assertIn("test.data.keywords_loads", inventory_query)
        self.assertIn("LIMIT 51", inventory_query)
        self.assertNotIn("artex", inventory_query)

    def test_comparison_campaign_must_match_before_demand_reads(self):
        for value in (None, "0", "01", "1" * 20, "campaign"):
            with patch.dict(self.flags, {"expected_campaign_id": value}):
                self.held(self.evidence())
        self.bq.assert_not_called()
        for change in ({"campaign_id": "555"}, {"campaign_id": None}, {"customer_id": "1111111111"}):
            with patch.dict(self.snapshot, change):
                self.held(self.evidence())
        self.planner.assert_not_called()
        self.trends.assert_not_called()

    def test_approval_and_export_must_keep_customer_and_comparison_campaign(self):
        campaign = build_campaign(self.run_data, self.evidence())
        for scope in ({}, dict(self.scope, planner_customer="1111111111"),
                      dict(self.scope, expected_campaign_id="999")):
            with self.assertRaisesRegex(ValueError, "Ads customer"):
                selected_campaign(campaign, **scope)
        selected = selected_campaign(campaign, **self.scope)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "review.csv"
            for invalid in (campaign, dict(selected, customer_id="1111111111"),
                            dict(selected, comparison_campaign_id="999")):
                with self.assertRaisesRegex(ValueError, "Ads customer"):
                    export_campaign(path, invalid)
                self.assertFalse(path.exists())
            export_campaign(path, selected)
            with path.open(encoding="utf-8-sig") as file:
                self.assertEqual([row["Campaign status"] for row in csv.DictReader(file)
                                  if row["Campaign type"]], ["Paused"])

    def test_standalone_preflight_uses_current_independent_topic_and_never_exports(self):
        search = dict(self.snapshot, topic_id="separate-event", topic="Separate Event", campaign_id="246")
        inv = dict(self.inv, loads=[json.dumps(self.load)])
        config = dict(as_of=self.cutoff, customer="0000000000", campaign_id="246", topic="separate-event",
                      alias="separate event", keyword="separate event response",
                      performance_view=self.flags["performance_view"], inventory_view=self.flags["inventory_view"])
        self.bq.side_effect = [self.response([dict(snapshot_json=json.dumps(search))]),
                               self.response([dict(inventory_json=json.dumps(inv))])]
        self.planner.side_effect = planner_lookup
        self.trends.side_effect = trends_lookup
        self.http.side_effect = [
            io.BytesIO(json.dumps({"results": [{"text": config["keyword"],
                                               "keywordIdeaMetrics": {"avgMonthlySearches": "30"}}]}).encode()),
            io.BytesIO(("<rss><channel><item><title>Separate event response</title><pubDate>"
                        + format_datetime(self.now) + "</pubDate></item></channel></rss>").encode()),
        ]
        with patch("google_ads.write_csv") as writer, patch("google_ads.build_campaign") as builder, \
                patch("keyword_planner.datetime") as clock:
            clock.now.return_value = self.now
            result = preflight(**config)
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["performance_keywords"], 3)
            self.assertEqual(result["inventory_matches"], 0)
            self.assertEqual((result["planner_ideas"], result["matching_trends"]), (1, 1))
            self.assertEqual(json.loads(self.http.call_args_list[0].args[0].data)["keywordSeed"]["keywords"],
                             [config["keyword"]])
            self.assertNotIn("0000000000", json.dumps(result))
            self.assertNotIn("separate event", json.dumps(result))
            writer.assert_not_called()
            builder.assert_not_called()
        self.bq.side_effect = [self.response([dict(snapshot_json=json.dumps(search))])]
        wrong = preflight(**{**config, "campaign_id": "999"})
        self.assertEqual(wrong["status"], "hold")
        self.assertIn("campaign", wrong["reason"])
        self.assertEqual(self.planner.call_count, 1)
        for change in ({"keyword": "unrelated"}, {"campaign_id": "bad"}, {"as_of": "2000-01-01T00:00:00Z"}):
            self.assertEqual(preflight(**{**config, **change})["status"], "hold")
        self.assertEqual(self.bq.call_count, 3)

    def test_account_identity_and_load_health(self):
        for target in (self.snapshot, self.load):
            for field, value in (
                ("customer_id", "1111111111"), ("conversion_id", "99"), ("country", "GB"),
                ("currency", "EUR"), ("time_zone", "EST"), ("complete", False), ("sample", True),
                ("tracking_verified", False), ("row_count", 0), ("load_id", "other"),
                ("loaded_at", (self.now - timedelta(days=1)).isoformat()),
                ("loaded_at", (self.now + timedelta(hours=1)).isoformat()),
            ):
                with self.subTest(field=field), patch.dict(target, {field: value}):
                    self.held(self.evidence())
        self.planner.assert_not_called()

    def test_duplicate_partial_and_malformed_inventory(self):
        for invalid in ({"distinct_ids": 0}, {"invalid_rows": 1}, {"last_load": "different"},
                        {"matches": [dict(self.row, observed_search_terms=[None])]},
                        {"matches": [dict(self.row, match_type="Other")]},
                        {"matches": [dict(self.row, spend=-1)]}):
            with self.subTest(change=invalid), patch.dict(self.inv, invalid):
                self.held(self.evidence())
        self.inv.update(total=51, distinct_ids=51, matches=[self.row] * 51)
        self.load["row_count"] = 51
        evidence = self.evidence()
        self.held(evidence)
        self.assertTrue(evidence["keyword_pull"]["truncated"])
        self.planner.assert_not_called()

    def test_current_targeting_differs_from_observed_queries(self):
        with patch.dict(self.load, {"targeting_checked_at": (self.now - timedelta(hours=2)).isoformat()}):
            self.held(self.evidence())
        self.load["targeting_verified"] = False
        self.held(self.evidence())
        self.load["targeting_verified"] = True
        for row, decision in ((self.row, "Reuse"), (dict(self.row, active=False), "Watch"),
                              (dict(self.row, keyword="identity alert", observed_search_terms=["artex detection"]), "Watch")):
            self.inv["matches"] = [row]
            evidence = self.evidence()
            self.assertEqual(evidence["mining"]["candidates"][0]["decision"], decision)
            self.assertNotIn("observed_search_terms", evidence["keyword_pull"]["rows"][0])
            self.assertNotIn("query", evidence["search"]["keywords"][0])

    def test_oldest_account_check_still_applies_at_approval(self):
        earlier = (self.now - timedelta(minutes=58)).isoformat()
        self.load.update(loaded_at=earlier, targeting_checked_at=earlier)
        campaign = build_campaign(self.run_data, self.evidence())
        self.assertEqual(campaign["checked_at"], earlier)
        with patch("google_ads.utc_now", return_value=self.now + timedelta(minutes=3)):
            with self.assertRaisesRegex(ValueError, "Refresh account"):
                selected_campaign(campaign, **self.scope)

    def test_unavailable_demand_services_block_connected_export(self):
        for source in (self.planner, self.trends):
            with patch.dict(source.return_value, {"source": "unavailable"}):
                self.held(self.evidence())

    def test_planner_pages_and_close_variants(self):
        candidates = self.case["keyword_candidates"]
        def page(data):
            return io.BytesIO(json.dumps(data).encode())
        self.http.side_effect = [
            page({"nextPageToken": "again"}),
            page({"results": [dict(text="artex detection", closeVariants=["artex detections"],
                                   keywordIdeaMetrics={"avgMonthlySearches": "23"}), dict(text="unrelated")]}),
        ]
        result = planner_lookup("0000000000", candidates)
        self.assertEqual(result["ideas"][0]["terms"], ["artex detection", "artex detections"])
        self.assertEqual(len(result["ideas"]), 1)
        self.http.side_effect = lambda *args, **kwargs: page({"nextPageToken": "again"})
        self.assertEqual(planner_lookup("0000000000", candidates)["source"], "unavailable")
        self.http.side_effect = [page({"results": [dict(text="artex detection", closeVariants="bad")]})]
        self.assertEqual(planner_lookup("0000000000", candidates)["source"], "unavailable")

    def test_trends_requires_recent_publication(self):
        def feed(at):
            return io.BytesIO(("<rss><channel><item><title>ARTEX detection</title><pubDate>"
                               + format_datetime(at) + "</pubDate></item></channel></rss>").encode())
        now = datetime.now(timezone.utc)
        self.http.side_effect = [feed(now), feed(now - timedelta(days=2)), OSError("offline")]
        review = self.case["article_review"]
        self.assertEqual(trends_lookup(True, review)["terms"], ["artex detection"])
        self.assertEqual(trends_lookup(True, review)["source"], "unavailable")
        self.assertEqual(trends_lookup(True, review)["source"], "unavailable")

    def test_candidate_decisions_require_confirmed_inventory(self):
        results = annotate_candidates(self.case["keyword_candidates"], {"rows": [], "origin": "bigquery"},
                                      self.planner.return_value, self.trends.return_value)
        self.assertEqual({row["decision"] for row in results}, {"Watch"})

    def test_best_variant_wins_without_moving_display_rows(self):
        terms = ["artex detection", "artex threat detection"]
        ideas = {"ideas": [{"terms": terms, "average_monthly_searches": 40}]}
        inventory = {"origin": "bigquery", "verified": True, "rows": []}
        trend = {"source": "google-trends", "terms": [terms[1]]}
        for candidates in (self.case["keyword_candidates"], self.case["keyword_candidates"][::-1]):
            results = annotate_candidates(candidates, inventory, ideas, trend)
            self.assertEqual([row["keyword"] for row in results], [row["keyword"] for row in candidates])
            self.assertEqual({row["keyword"]: row["decision"] for row in results if row["keyword"] in terms},
                             {terms[0]: "Watch", terms[1]: "Include"})

    def test_variant_groups_across_planner_batches_cannot_repeat(self):
        first, second, third = "artex detection", "artex threat detection", "artex attack detection"
        ideas = {"ideas": [{"terms": [first, second], "average_monthly_searches": 40},
                           {"terms": [second, third], "average_monthly_searches": 40}]}
        inventory = {"origin": "bigquery", "verified": True, "rows": []}
        trend = {"source": "google-trends", "terms": [third]}
        results = annotate_candidates(self.case["keyword_candidates"], inventory, ideas, trend)
        self.assertEqual([row["decision"] for row in results[:3]], ["Watch", "Watch", "Include"])

    def test_invalid_campaign_does_not_replace_prior_csv(self):
        self.case["coverage_source"] = "simulated"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "approved.csv"
            valid = build_campaign(self.run_data)
            export_campaign(path, valid)
            original = path.read_bytes()
            rows = list(csv.DictReader(io.StringIO(original.decode())))
            self.assertEqual(len(rows), 26)
            self.assertEqual({row["Campaign"] for row in rows}, {valid["name"]})
            for field, bad in (("name", "=invalid"), ("end_date", "2001-01-01"), ("language", "unknown")):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    export_campaign(path, {**valid, field: bad})
            broken = deepcopy(valid)
            broken["groups"][0]["ads"][0]["final_url"] = "https://artemissecurity.com/other"
            with self.assertRaises(ValueError):
                export_campaign(path, broken)
            self.assertEqual(path.read_bytes(), original)
