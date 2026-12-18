"""Regression checks for the boundary between evidence, selection and one paused CSV."""

import csv
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from argus import FIXTURES, evaluate_run, read_json
from google_ads import build_campaign, export_campaign
from keyword_planner import annotate_candidates


def replay(scenario="artex", **kwargs):
    return evaluate_run("mock", scenario=scenario, generate_ad=False, **kwargs)


class CampaignTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "campaign.csv"

    def rows(self):
        with self.path.open(encoding="utf-8", newline="") as source:
            return list(csv.DictReader(source))

    def test_default_exports_follow_evidence(self):
        for incident, count in (("artex", 5), ("okta", 4)):
            with self.subTest(incident=incident):
                run = replay(incident)
                self.assertEqual(run["qualifying_count"], 1)
                self.assertEqual(run["cases"][1]["decision"], "decline")
                campaign = build_campaign(run)
                export_campaign(self.path, campaign)
                rows = self.rows()
                self.assertEqual({row["Campaign"] for row in rows}, {campaign["name"]})
                self.assertEqual([r["Campaign status"] for r in rows if r["Campaign type"]], ["Paused"])
                self.assertEqual(date.fromisoformat(rows[0]["End date"]) - date.fromisoformat(rows[0]["Start date"]), timedelta(days=2))
                self.assertEqual([r["Ad group status"] for r in rows if r["Ad group type"]], ["Paused"] * 2)
                ads = [r for r in rows if r["Ad type"]]
                self.assertEqual(len(ads), 4)
                self.assertEqual(len({r["Final URL"] for r in ads}), 4)
                self.assertTrue(all(r["Headline 10"] and r["Description 4"] for r in ads))
                terms = [r for r in rows if r["Criterion type"] in ("Exact", "Phrase")]
                self.assertEqual(len(terms), count)
                self.assertTrue(all(r["Status"] == "Paused" for r in ads + terms))
                self.assertEqual({r["Keyword"] for r in terms}, {
                    item["keyword"] for group in campaign["groups"]
                    for item in group["candidates"] if item["decision"] == "Include"
                })
                self.assertTrue(all(incident in r["Keyword"] for r in terms))
                self.assertEqual(sum(bool(r["Callout text"]) for r in rows), 4)
                self.assertEqual(sum(bool(r["Link text"]) for r in rows), 4)
                self.assertEqual(sum(r["Criterion type"] == "Campaign negative phrase" for r in rows), 5)

    def test_removed_evidence_and_partial_reporting(self):
        with self.assertRaises(ValueError):
            build_campaign(replay(preview=True))
        articles = read_json(FIXTURES / "articles.json")
        articles[0]["text"] = "ARTEX identity containment"
        campaign = build_campaign(replay(articles=articles))
        self.assertEqual([g["purpose"] for g in campaign["groups"]], ["response"])

    def test_review_rejects_unsafe_names_creative_and_exclusions(self):
        for change in (
            lambda p: p.update(name="X" * 129),
            lambda p: p["ad_groups"]["response"].update(name="X" * 256),
            lambda p: p["ad_groups"]["response"].update(name="  =A1"),
            lambda p: p["ad_groups"]["response"].update(headlines=["＝SUM(1)", "Second", "Third"]),
            lambda p: p["ad_groups"]["response"].update(headlines=["双" * 16, "Second", "Third"]),
            lambda p: p["ad_groups"]["response"].update(description="@example"),
            lambda p: p["negatives"].update({"word " * 10 + "extra": "Too many words"}),
            lambda p: p["negatives"].update({"x" * 81: "Too long"}),
            lambda p: p["negatives"].update({"[home]": "Ambiguous match"}),
            lambda p: p["negatives"].update({"Artex Detection": "Blocks a default selection"}),
        ):
            run = replay()
            change(run["selected"]["incident"])
            with self.assertRaises(ValueError):
                build_campaign(run)

    def test_wrong_currency_dates_strategy_or_manual_cap_never_replace_csv(self):
        campaign = build_campaign(replay())
        manual = build_campaign(replay("okta"))
        export_campaign(self.path, campaign)
        original = self.path.read_bytes()
        for invalid in (
            dict(campaign, currency="EUR"), dict(campaign, start_date="2000-01-01"),
            dict(campaign, bidding="Unexpected"), dict(campaign, max_cpc=20),
            dict(manual, max_cpc=5.17), dict(manual, max_cpc=0), dict(manual, max_cpc=1.234),
            dict(manual, max_cpc=True), dict(manual, max_cpc=float("nan")),
            dict(manual, observed_cpc=None), dict(campaign, qualified_demos=None),
        ):
            with self.assertRaises(ValueError):
                export_campaign(self.path, invalid)
            self.assertEqual(self.path.read_bytes(), original)

    def test_only_selected_tests_and_valid_budget_can_export(self):
        campaign = build_campaign(replay())
        term = "artex attack detection"
        export_campaign(self.path, campaign, [term], 26.5)
        rows = self.rows()
        self.assertEqual(rows[0]["Daily budget"], "26.5")
        self.assertEqual([r["Keyword"] for r in rows if r["Criterion type"] == "Exact"], [term])
        self.assertEqual(sum(bool(r["Ad group type"]) for r in rows), 1)
        self.assertEqual(sum(bool(r["Ad type"]) for r in rows), 2)
        for invalid in ([], ["artex incident response"], ["artex containment checklist"], [term, term], ["foreign"]):
            with self.assertRaises(ValueError):
                export_campaign(self.path, campaign, invalid)
        with self.assertRaises(ValueError):
            export_campaign(self.path, campaign, [term], 0)
        campaign["negative_keywords"]["attack detection"] = "Conflict"
        with self.assertRaises(ValueError):
            export_campaign(self.path, campaign, [term])
        self.assertEqual(rows, self.rows())

    def test_new_planner_terms_need_one_supported_task_and_account_check(self):
        candidates = replay()["selected"]["keyword_candidates"]
        new = "artex detection software"
        ideas = {"ideas": [{"terms": [term], "average_monthly_searches": 10}
                           for term in (new, "artex plaster", "artex detection response")]}
        pull = {"origin": "bigquery", "verified": True, "rows": []}
        trends = {"source": "google-trends", "terms": [new]}
        results = annotate_candidates(candidates, pull, ideas, trends)
        self.assertEqual([r["keyword"] for r in results if r["origin"] == "Keyword Planner"], [new])
        self.assertEqual(results[-1]["decision"], "Include")
        pull["rows"] = [{"keyword": "identity tools", "observed_search_terms": [new]}]
        self.assertEqual(annotate_candidates(candidates, pull, ideas, trends)[-1]["decision"], "Watch")
        pull["rows"] = [{"keyword": new, "active": True, "observed_search_terms": []}]
        self.assertEqual(annotate_candidates(candidates, pull, ideas, trends)[-1]["decision"], "Reuse")
        pull.update(rows=[], truncated=True)
        self.assertEqual(annotate_candidates(candidates, pull, ideas, trends)[-1]["decision"], "Watch")
