"""Offline integration checks. Every model response is local and all records are fictional."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from connected_case import case_summary, evaluate_case, load_case, review_digest


def example_case(now=None):
    """Generate in-memory test data only. Never send these records to a provider."""
    now = now or datetime.now(timezone.utc)
    cutoff = now.replace(hour=0, minute=0, second=0, microsecond=0)
    previous = cutoff - timedelta(hours=12)
    topic = "northwind-identity"
    phrase = "The Northwind incident affected identity infrastructure"
    report = {
        "id": "northwind-report", "published_date": previous.date().isoformat(),
        "available_at": previous.isoformat(), "link_label": "Northwind report",
        "summary": phrase + ". The review covers account recovery.",
        "provenance": "Vendor advisory", "url": "https://northwind.example/advisory",
    }
    article = {
        "id": "northwind-source", "title": "Northwind incident", "topic_id": topic,
        "published_date": report["published_date"], "available_at": report["available_at"],
        "url": report["url"], "text": phrase + ". Review identity containment.",
    }
    profile = {
        "name": "Northwind incident", "aliases": {"Northwind": "Northwind incident"},
        "buyer_evidence": {"id": report["id"], "phrase": phrase,
                           "reason": "The advisory gives security teams a reason to review identity alerts."},
        "negatives": {"personal login": "Consumer support"},
        "ad_groups": {
            "investigation": {
                "name": "Northwind investigation", "search_intent": "Investigate affected accounts.",
                "source_phrase": "identity infrastructure", "keyword_alias": "Northwind",
                "terms": ["detection"], "related": {},
                "headlines": ["Connect Identity Events", "Check Affected Accounts", "Follow Related Activity"],
                "description": "Investigate a group of account alerts in a platform demo.",
            },
            "response": {
                "name": "Northwind response", "search_intent": "Review containment options.",
                "source_phrase": "identity containment", "keyword_alias": "Northwind",
                "terms": ["identity containment"], "related": {},
                "headlines": ["Review Identity Containment", "Check Suggested Responses", "Assess the Next Action"],
                "description": "Explore how analysts can assess proposed containment steps.",
            },
        },
    }
    reports = []
    for i in range(7):
        published = (previous + timedelta(hours=i)).isoformat()
        reports.append({"id": f"row-{i}", "origin_id": f"wire-{i}", "publisher": f"newsroom-{i % 2}",
                        "url": f"https://newsroom-{i % 2}.example/story/{i}",
                        "published_at": published, "available_at": published,
                        "headline": f"Northwind incident coverage {i}"})
    feed = {"topic_id": topic, "as_of": cutoff.isoformat(), "sample": False,
            "confirmed_by": report["id"], "reports": reports,
            "complete_days": [(cutoff - timedelta(days=i)).date().isoformat() for i in range(8, 0, -1)]}
    pkg = {
        "approved": True, "sample": False, "reviewer": "Offline test reviewer", "approved_at": now.isoformat(),
        "as_of": cutoff.isoformat(), "topic_id": topic, "feed": feed, "articles": [article],
        "case": {"id": topic, "title": "Northwind enterprise incident", "evidence": [report], "incident": profile},
        "advertiser": {"name": "Artemis Security", "product": "Investigates security alerts.",
                       "buyer": "Enterprise security operations manager.", "offer": "Book a demo.",
                       "conversion_goal": "Qualified demo requests"},
    }
    pkg["approved_sha256"] = review_digest(pkg)
    return pkg


def assessment(package):
    profile = package["case"]["incident"]["buyer_evidence"]
    return {"decisions": [{"case_id": package["topic_id"], "decision": "fit",
                           "evidence_ids": [profile["id"]], "supporting_quote": profile["phrase"]}]}


class CurrentCaseTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2031, 2, 1, 9, 30, tzinfo=timezone.utc)
        clock = patch("connected_case.utc_now", return_value=self.now)
        self.addCleanup(clock.stop)
        clock.start()
        self.pkg = example_case(self.now)
        model = patch("argus.ask_codex", return_value=assessment(self.pkg))
        self.addCleanup(model.stop)
        self.model = model.start()

    def test_revalidated_read_and_supported_current_assessment(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "review.json"
            path.write_text(json.dumps(self.pkg))
            package = load_case(path)
            demo, name = case_summary(package)
            self.assertEqual(name, "Northwind incident")
            self.assertEqual(len(demo["cases"]), 1)
            self.model.assert_not_called()
            result = evaluate_case(package, "live")
        item = result["selected"]
        self.assertEqual(item["count"], 7)
        self.assertEqual(item["coverage_phrases"], ["northwind incident"])
        self.assertEqual(item["assessment_source"], "Codex assessment")
        self.assertEqual(item["coverage_source"], "imported")
        self.assertEqual(result["qualifying_count"], 1)
        self.assertEqual(len(item["keyword_candidates"]), 2)
        self.assertIsNone(result["draft"])
        self.assertEqual(package, self.pkg)
        self.model.assert_called_once()
        self.assertNotIn("reviewer", self.model.call_args.args[1])
        self.assertNotIn("reports", self.model.call_args.args[1]["cases"][0])

    def test_no_synthetic_model_or_preview_approval(self):
        with self.assertRaises(ValueError):
            evaluate_case(self.pkg, "mock")
        result = evaluate_case(self.pkg, "live", preview=True)
        self.assertIsNone(result["selected"])
        self.assertFalse(result["cases"][0]["cited"])
        self.model.assert_not_called()

    def test_conversion_goal_must_match_account_metric(self):
        from argus import FIXTURES, read_json
        original = read_json(FIXTURES / "demo.json")["advertiser"]["conversion_goal"]
        for goal in ("Qualified demo request", "Qualified demo requests", original):
            self.pkg["advertiser"]["conversion_goal"] = goal
            self.pkg["approved_sha256"] = review_digest(self.pkg)
            self.assertEqual(case_summary(self.pkg)[0]["advertiser"]["conversion_goal"], goal)
        self.pkg["advertiser"]["conversion_goal"] = "Newsletter signup"
        self.pkg["approved_sha256"] = review_digest(self.pkg)
        with self.assertRaisesRegex(ValueError, "conversion goal"):
            evaluate_case(self.pkg, "live")
        self.model.assert_not_called()

    def test_bad_signoff_changed_input_or_late_review_cannot_run(self):
        for changed in ({"approved": False}, {"reviewer": ""}, {"sample": True},
                        {"approved_at": (self.now + timedelta(minutes=1)).isoformat()},
                        {"approved_at": (self.now - timedelta(days=1)).isoformat()}):
            pkg = {**self.pkg, **changed}
            pkg["approved_sha256"] = review_digest(pkg)
            with self.subTest(update=changed), self.assertRaises(ValueError):
                evaluate_case(pkg, "live")
        self.pkg["advertiser"]["offer"] = "Changed after review"
        with self.assertRaises(ValueError):
            evaluate_case(self.pkg, "live")
        with self.assertRaises(ValueError):
            evaluate_case(example_case(self.now - timedelta(days=1)), "live")
        self.model.assert_not_called()

    def test_incomplete_or_substituted_sources_cannot_proceed(self):
        for change in (
            lambda x: x["case"]["incident"]["ad_groups"].pop("response"),
            lambda x: x["case"]["incident"]["ad_groups"]["response"].update(keyword_alias="Other"),
            lambda x: x["case"]["incident"]["buyer_evidence"].update(phrase="unsupported claim"),
            lambda x: x["case"]["evidence"][0].update(url="https://another.example/story"),
            lambda x: x["articles"][0].update(text="Northwind incident"),
            lambda x: x["articles"][0].update(available_at=self.now.isoformat()),
            lambda x: x["articles"].append(x["articles"][0]),
            lambda x: x["feed"].update(confirmed_by="other"),
            lambda x: x["feed"].update(sample=True),
            lambda x: x["feed"]["complete_days"].pop(),
            lambda x: x.update(topic_id="artex"),
        ):
            pkg = deepcopy(self.pkg)
            change(pkg)
            pkg["approved_sha256"] = review_digest(pkg)
            with self.assertRaises(ValueError):
                evaluate_case(pkg, "live")
        self.model.assert_not_called()

    def test_historical_demo_report_cannot_be_redated(self):
        from argus import FIXTURES, read_json
        url = read_json(FIXTURES / "articles.json")[0]["url"]
        self.pkg["articles"][0]["url"] = url
        self.pkg["case"]["evidence"][0]["url"] = url + "?utm_campaign=changed"
        self.pkg["approved_sha256"] = review_digest(self.pkg)
        with self.assertRaises(ValueError):
            evaluate_case(self.pkg, "live")
        self.model.assert_not_called()

    def test_unused_or_misleading_alias_cannot_inflate_coverage(self):
        for alias, literal in (("Other", "Other incident"), ("Breaking", "Northwind incident"),
                               ("Northwind!", "Northwind incident")):
            pkg = deepcopy(self.pkg)
            pkg["case"]["incident"]["aliases"][alias] = literal
            pkg["approved_sha256"] = review_digest(pkg)
            with self.subTest(alias=alias), self.assertRaises(ValueError):
                evaluate_case(pkg, "live")
        self.model.assert_not_called()

    def test_current_headlines_require_the_specific_event_across_all_eight_days(self):
        for headline in ("Northwind announces quarterly financial results", "Unrelated bridge incident",
                         "Northwind shares rebound after a bridge incident", "Northwinds incident"):
            with self.subTest(headline=headline):
                pkg = deepcopy(self.pkg)
                pkg["case"]["incident"]["aliases"]["incident"] = "Northwind incident"
                for i, row in enumerate(pkg["feed"]["reports"]):
                    row["headline"] = f"{headline} {i}"
                # Also verify that broad terms cannot alter the baseline.
                old = (self.now - timedelta(days=2)).isoformat()
                pkg["feed"]["reports"].append({
                    **pkg["feed"]["reports"][0], "id": "old", "origin_id": "old-wire",
                    "url": "https://archive.example/story", "headline": f"{headline} old report",
                    "published_at": old, "available_at": old,
                })
                pkg["approved_sha256"] = review_digest(pkg)
                case = evaluate_case(pkg, "live")["cases"][0]
                self.assertEqual(case["count"], 0)
                self.assertEqual(case["previous_daily_counts"], [0] * 7)
                self.assertEqual(case["decision"], "hold")
        self.model.assert_not_called()

    def test_bare_names_and_generic_literals_cannot_replace_a_reviewed_incident_phrase(self):
        for literal in ("Northwind", "incident", "identity infrastructure"):
            pkg = deepcopy(self.pkg)
            profile = pkg["case"]["incident"]
            profile["aliases"] = {literal: literal}
            for task in profile["ad_groups"].values():
                task["keyword_alias"] = literal
            pkg["approved_sha256"] = review_digest(pkg)
            with self.subTest(literal=literal), self.assertRaisesRegex(ValueError, "specific incident phrase"):
                evaluate_case(pkg, "live")
        self.model.assert_not_called()

    def test_headline_punctuation_and_case_preserve_specific_event(self):
        for i, row in enumerate(self.pkg["feed"]["reports"]):
            row["headline"] = f"Response to NORTHWIND-incident {i}"
        self.pkg["approved_sha256"] = review_digest(self.pkg)
        self.assertEqual(evaluate_case(self.pkg, "live")["selected"]["count"], 7)

    def test_only_the_cve_named_in_the_profile_and_passage_counts(self):
        profile = self.pkg["case"]["incident"]
        profile["name"] += " CVE-2031-12345"
        for value in ("CVE-2031-12345", "CVE-2031-12346"):
            profile["aliases"][value] = value
            for item, field in ((profile["buyer_evidence"], "phrase"),
                                (self.pkg["case"]["evidence"][0], "summary"),
                                (self.pkg["articles"][0], "text")):
                item[field] = value + " " + item[field]
        for i, row in enumerate(self.pkg["feed"]["reports"]):
            code = "12345" if i < 6 else "12346"
            row["headline"] = f"Coverage of CVE-2031-{code} report {i}"
        self.pkg["approved_sha256"] = review_digest(self.pkg)
        self.model.return_value = assessment(self.pkg)
        self.assertEqual(evaluate_case(self.pkg, "live")["selected"]["count"], 6)

    def test_misassigned_or_consumer_evidence_cannot_support_a_buyer_task(self):
        for change in ({"source_phrase": "identity infrastructure"}, {"source_phrase": "delivery notices"},
                       {"related": {"delivery notices": ["consumer support"]}}, {"terms": ["!!!"]}):
            pkg = deepcopy(self.pkg)
            pkg["articles"][0]["text"] += " Some users received delivery notices."
            pkg["case"]["incident"]["ad_groups"]["response"].update(change)
            pkg["approved_sha256"] = review_digest(pkg)
            with self.subTest(change=change), self.assertRaises(ValueError):
                evaluate_case(pkg, "live")
        self.model.assert_not_called()

    def test_volume_and_multiple_publishers_required_before_assessment(self):
        for low_volume in (True, False):
            pkg = deepcopy(self.pkg)
            if low_volume:
                pkg["feed"]["reports"] = pkg["feed"]["reports"][:5]
            else:
                for record in pkg["feed"]["reports"]:
                    record["publisher"] = "one newsroom"
            pkg["approved_sha256"] = review_digest(pkg)
            run = evaluate_case(pkg, "live")
            self.assertEqual(run["cases"][0]["decision"], "hold")
            self.assertIsNone(run["selected"])
        self.model.assert_not_called()

    def test_bad_model_answer_never_uses_simulated_decision(self):
        self.model.return_value["decisions"][0]["supporting_quote"] = "different quote from the same event"
        run = evaluate_case(self.pkg, "live")
        self.assertEqual(run["qualifying_count"], 0)
        self.assertIsNone(run["selected"])
        self.assertEqual(run["cases"][0]["assessment_source"], "Codex response unverified")


if __name__ == "__main__":
    unittest.main()
