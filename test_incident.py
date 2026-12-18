"""Offline checks for coverage, buyer evidence, contextual keywords and the terminal."""
import csv
import io
import json
import os
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import argus
from article_terms import expand_keywords
from google_ads import build_campaign
from signal_feed import coverage, timestamp


def run_demo(scenario="artex", **kwargs):
    return argus.evaluate_run("mock", scenario=scenario, generate_ad=False, **kwargs)


def sample_feed():
    return argus.read_json(argus.FIXTURES / "sample_feed.json")


class CoverageTests(unittest.TestCase):
    def test_thresholds_include_both_conditions(self):
        for median, count, flagged in [(1, 5, False), (1, 6, True), (2, 6, True),
                                       (3, 8, False), (3, 9, True), (0, 5, False), (0, 6, True)]:
            with self.subTest(median=median, count=count):
                result = coverage([0, median, median, 40, median, median, 50], [{}] * count)
                self.assertEqual(result["median"], median)
                self.assertEqual(result["spike"], flagged)
                self.assertEqual(result["multiple"], count / median if median else None)

    def test_zero_complete_history_can_build(self):
        data, name = argus.load_replay()
        data["previous_daily_counts"] = [0] * 7
        with patch("argus.load_replay", return_value=(data, name)):
            run = run_demo()
            self.assertEqual(run["selected"]["threshold"], 6)
            self.assertIsNone(run["selected"]["multiple"])
            with redirect_stdout(io.StringIO()) as output:
                argus.print_decisions(run)
            self.assertIn("multiple unavailable", output.getvalue())

    def test_bad_histories_cannot_qualify_or_call_model(self):
        for history in ([], None, [1], [1] * 8, [None] * 7, [True] * 7, [1.5] * 7, [-1] * 7,
                        ["2"] * 7, [2 ** 63] * 7):
            data, name = argus.load_replay()
            data["previous_daily_counts"] = history
            with self.subTest(history=history), patch("argus.load_replay", return_value=(data, name)), \
                    patch("argus.ask_codex") as codex:
                run = argus.evaluate_run("live")
                self.assertEqual(run["cases"][0]["decision"], "hold")
                self.assertEqual(run["previous_daily_counts"], [])
                self.assertIsNone(run["median"])
                self.assertEqual(run["qualifying_count"], 0)
                codex.assert_not_called()

    def test_count_uses_first_occurrence_in_half_open_window(self):
        case = {"coverage_items": [
            ["start", "2026-12-10T00:00:00Z"], ["start", "2026-12-10T02:00:00Z"],
            ["end", "2026-12-11T00:00:00Z"], ["older", "2026-12-09T23:59:59Z"],
            ["older", "2026-12-10T06:10:00Z"], ["offset", "2026-12-09T22:00:00-05:00"],
        ]}
        actual = argus.replay_coverage_items(case, timestamp("2026-12-11T00:00:00Z"))
        self.assertEqual([entry["id"] for entry in actual], ["start", "offset"])

    def test_bad_coverage_timestamp_forces_watch(self):
        for entry in [None, ["bad", "2026-12-10T09:00:00"], ["", "2026-12-10T08:00:00Z"]]:
            data, name = argus.load_replay()
            data["cases"][0]["coverage_items"].append(entry)
            with patch("argus.load_replay", return_value=(data, name)):
                result = run_demo()
                self.assertEqual(result["cases"][0]["decision"], "hold")
                self.assertTrue(result["cases"][0]["coverage_error"])


class FeedTests(unittest.TestCase):
    def test_bundled_sample_from_raw_reports(self):
        feed = sample_feed()
        run = run_demo(signal_feed=feed)
        selected = run["selected"]
        self.assertEqual(selected["coverage_source"], "sample_feed")
        self.assertEqual(selected["publisher_count"], 3)
        self.assertEqual(selected["previous_daily_counts"], [2, 2, 1, 2, 3, 2, 2])
        self.assertEqual(selected["count"], 8)
        self.assertEqual(selected["multiple"], 4)
        self.assertEqual(run["cases"][1]["coverage_source"], "simulated")
        self.assertEqual(len(build_campaign(run)["groups"]), 2)

    def test_unverified_import_never_activates_demo_or_sends_data(self):
        feed = dict(sample_feed(), sample=False)
        initial, _ = argus.load_replay(signal_feed=feed)
        self.assertEqual(initial["cases"][0]["coverage_source"], "imported")
        with patch("argus.ask_codex") as codex:
            result = argus.evaluate_run("live", signal_feed=feed)
            codex.assert_not_called()
        self.assertEqual(result["cases"][0]["coverage_source"], "imported")
        self.assertTrue(result["cases"][0]["spike"])
        self.assertEqual(result["cases"][0]["decision"], "hold")
        self.assertIsNone(result["selected"])
        with self.assertRaises(ValueError):
            build_campaign(result)

    def test_feed_rejects_wrong_cutoff_topic_and_sample_spoof(self):
        sample = sample_feed()
        for replacement in [dict(sample=1), dict(sample=None), dict(reports=[]),
                            dict(sample=False, as_of="2022-11-04T00:00:00Z"),
                            dict(sample=False, topic_id="okta"), dict(sample=False, reports=[{}])]:
            with self.subTest(fields=list(replacement)), self.assertRaises(ValueError):
                run_demo(signal_feed={**sample, **replacement})
        with self.assertRaises(ValueError):
            run_demo("okta", signal_feed=sample)

    def test_missing_or_unconfirmed_days_are_distinct_from_zero_days(self):
        feed = dict(sample_feed(), sample=False)
        for changed in [dict(complete_days=feed["complete_days"][1:]), dict(confirmed_by="unrelated")]:
            item = run_demo(signal_feed={**feed, **changed})["cases"][0]
            self.assertFalse(item["spike"])
            self.assertTrue(item["coverage_error"])
        feed["reports"] = [r for r in feed["reports"] if r["published_at"].startswith("2026-12-10")]
        item = run_demo(signal_feed=feed)["cases"][0]
        self.assertEqual(item["median"], 0)
        self.assertTrue(item["spike"])

    def test_repeated_articles_and_off_topic_reports_never_raise_count(self):
        feed = dict(sample_feed(), sample=False)
        source = feed["reports"][-3]
        for i, changed in enumerate(({"url": source["url"] + "/?utm_source=partner#link"},
                                     {"origin_id": source["origin_id"]}, {"headline": source["headline"]},
                                     {"id": source["id"]}, {"headline": "Other report about ARTEXT"})):
            row = dict(source, id=f"new-{i}", origin_id=f"original-new-{i}", headline=f"ARTEX related {i}",
                       url=f"https://another.example/{i}")
            row.update(changed)
            feed["reports"].append(row)
        item = run_demo(signal_feed=feed)["cases"][0]
        self.assertEqual(item["count"], 8)
        self.assertEqual(item["previous_daily_counts"], [2, 2, 1, 2, 3, 2, 2])

    def test_independent_publisher_rule(self):
        feed = dict(sample_feed(), sample=False)
        for row in feed["reports"]:
            row["publisher"] = "single"
        item = run_demo(signal_feed=feed)["cases"][0]
        self.assertFalse(item["spike"])
        self.assertEqual(item["publisher_count"], 1)
        self.assertIn("publishers", item["coverage_error"])

    def test_invalid_feeds_are_rejected(self):
        feed = dict(sample_feed(), sample=False)
        report = feed["reports"][0]
        for update in (dict(available_at="2026-12-02T08:00:00Z"), dict(published_at=None),
                       dict(publisher="---"), dict(url="http://sample.example")):
            with self.subTest(update=update), self.assertRaises(ValueError):
                run_demo(signal_feed=dict(feed, reports=[{**report, **update}]))

    def test_one_host_with_different_labels_cannot_establish_independence(self):
        feed = dict(sample_feed(), sample=False)
        for i, row in enumerate(feed["reports"]):
            host = "www.sample.example" if i % 2 else "sample.example"
            row["url"] = f"https://{host}/article/{i}"
        item = run_demo(signal_feed=feed)["cases"][0]
        self.assertEqual(item["publisher_count"], 3)
        self.assertEqual(item["host_count"], 1)
        self.assertFalse(item["spike"])

    def test_headlines_accept_curated_alias_and_official_name(self):
        demo, _ = argus.load_replay("okta")
        report = demo["cases"][0]["evidence"][0]
        days = ["2023-10-" + str(d) for d in range(27, 32)] + ["2023-11-01", "2023-11-02", "2023-11-03"]
        records = sample_feed()["reports"][:6]
        for i, row in enumerate(records):
            name = "Okta support incident" if i % 2 else "Okta's Support Case Management System"
            row.update(headline=f"{name} report {i}", published_at="2023-11-03T12:00:00Z",
                       available_at="2023-11-03T13:00:00Z")
        feed = dict(sample=False, as_of=demo["as_of"], topic_id="okta", confirmed_by=report["id"],
                    complete_days=days, reports=records)
        item = run_demo("okta", signal_feed=feed)["cases"][0]
        self.assertEqual(item["count"], 6)
        self.assertTrue(item["spike"])
        self.assertEqual(item["decision"], "hold")


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.articles = argus.read_json(argus.FIXTURES / "articles.json")
        self.fit = argus.read_json(argus.FIXTURES / "mock_model.json")["fit"]

    def test_assessment_labels_identify_actual_method(self):
        for scenario in ("artex", "okta"):
            primary, consumer = run_demo(scenario)["cases"]
            self.assertEqual(primary["assessment_source"], "Saved assessment")
            self.assertEqual(consumer["assessment_source"], "Rule-based exclusion")
            for options in (dict(preview=True), dict(articles=[])):
                primary, consumer = run_demo(scenario, **options)["cases"]
                self.assertEqual(primary["assessment_source"], "No model assessment")
                self.assertEqual(consumer["assessment_source"], "Rule-based exclusion")
        outside = run_demo(signal_feed=dict(sample_feed(), sample=False))["cases"][0]
        self.assertEqual(outside["assessment_source"], "No model assessment")

    def test_model_outcome_is_distinct_from_response_failure(self):
        fit = dict(self.fit["artex"], case_id="artex")
        for response, expected in (
            (fit, "Codex assessment"),
            (dict(fit, decision="decline"), "Codex assessment"),
            (dict(fit, decision="hold", evidence_ids=[], supporting_quote=""), "Codex assessment"),
            (dict(fit, evidence_ids=["foreign"]), "Codex response unverified"),
            (dict(fit, case_id="parcel"), "Codex response unverified"),
        ):
            with patch("argus.ask_codex", return_value={"decisions": [response]}):
                primary, consumer = argus.evaluate_run("live", generate_ad=False)["cases"]
                self.assertEqual(primary["assessment_source"], expected)
                self.assertEqual(consumer["assessment_source"], "Rule-based exclusion")

    def test_excluded_case_stays_excluded_even_when_model_prefers_it(self):
        choice = dict(self.fit["parcel"], decision="fit", case_id="parcel")
        with patch("argus.ask_codex", return_value={"decisions": [choice]}) as model:
            result = argus.evaluate_run("live", generate_ad=False)
        self.assertEqual([row["id"] for row in model.call_args.args[1]["cases"]], ["artex"])
        self.assertEqual([row["decision"] for row in result["cases"]], ["hold", "decline"])
        self.assertEqual(result["qualifying_count"], 0)
        with self.assertRaises(ValueError):
            build_campaign(result)

    def test_live_choice_must_use_approved_quote_and_source(self):
        artex = dict(self.fit["artex"], case_id="artex")
        for changed in (dict(supporting_quote="Unsupported claim from a fabricated report."),
                        dict(supporting_quote="It does not establish exposure at any prospective customer."),
                        dict(evidence_ids=["synthetic-parcel-report"]), dict(evidence_ids=[]),
                        dict(evidence_ids=artex["evidence_ids"] * 2), dict(decision="unknown")):
            with self.subTest(changed=changed), patch("argus.ask_codex",
                    return_value={"decisions": [{**artex, **changed}]}):
                result = argus.evaluate_run("live", generate_ad=False)
                self.assertEqual(result["qualifying_count"], 0)
                self.assertEqual(result["cases"][0]["cited"], [])
        with patch("argus.ask_codex", return_value={"decisions": [dict(artex, reason="Invented claim")]}):
            item = argus.evaluate_run("live", generate_ad=False)["selected"]
            self.assertNotIn("Invented claim", item["reason"])
            self.assertEqual(item["supporting_quote"], artex["supporting_quote"])

    def test_missing_or_duplicate_model_rows_cannot_generate_ads(self):
        valid = dict(self.fit["artex"], case_id="artex")
        for response in (None, {}, {"decisions": []}, {"decisions": [valid, None]},
                         {"decisions": [valid, valid]}, {"decisions": [dict(valid, case_id=None)]}):
            with patch("argus.ask_codex", return_value=response) as model:
                run = argus.evaluate_run("live")
                self.assertTrue(run["error"])
                self.assertIsNone(run["selected"])
                model.assert_called_once()

    def test_missing_or_ambiguous_evidence_cannot_qualify(self):
        data, name = argus.load_replay()
        report = data["cases"][0]["evidence"][0]
        for reports in ([], [report, report], [dict(report, available_at="2026-12-11T00:00:01Z")],
                        [dict(report, published_date="2026-12-12")],
                        [dict(report, url="http://example.com")], [dict(report, summary="")]):
            d = deepcopy(data)
            d["cases"][0]["evidence"] = reports
            with patch("argus.load_replay", return_value=(d, name)):
                item = run_demo()["cases"][0]
                self.assertEqual(item["decision"], "hold")
                self.assertEqual(item["source"], {})

    def test_missing_corpus_remains_on_watch_without_a_model_call(self):
        with patch("argus.ask_codex") as model:
            for options in (dict(articles=[]), dict(preview=True)):
                run = argus.evaluate_run("live", **options)
                self.assertEqual(run["cases"][0]["decision"], "hold")
                self.assertEqual(run["qualifying_count"], 0)
            model.assert_not_called()

    def test_article_and_identity_must_share_a_source(self):
        first, second = self.articles[:2]
        articles = [dict(first, text="ARTEX"), dict(second, text="Identity infrastructure and identity containment")]
        self.assertIsNone(run_demo(articles=articles)["selected"])
        item = run_demo(articles=[first, dict(second, text="Response workflows")])["selected"]
        self.assertEqual(len(item["keyword_candidates"]), 11)
        for row in item["keyword_candidates"]:
            self.assertEqual(row["identity"]["sources"], row["evidence"]["sources"])
        detached = [dict(first, url="https://unrelated.example/report")]
        self.assertIsNone(run_demo(articles=detached)["selected"])

    def test_unrelated_duplicate_and_late_articles(self):
        a = self.articles[0]
        prior = run_demo(articles=[a])["selected"]["article_review"]
        articles = [a, dict(a, url=a["url"] + "?utm_medium=email", id="copy"),
                    dict(a, id="later", url="https://later.example", available_at="2026-12-11T00:00:01Z"),
                    dict(a, id="unrelated", topic_id="okta")]
        self.assertEqual(run_demo(articles=articles)["selected"]["article_review"], prior)

    def test_malformed_articles(self):
        for entry in ([], None, {}, dict(self.articles[0], available_at="2026-12-11T00:00:00"),
                      dict(self.articles[0], full_text="false"), dict(self.articles[0], url=7),
                      dict(self.articles[0], published_date="2026-12-12")):
            with self.assertRaises(ValueError):
                run_demo(articles=[entry])

    def test_planner_does_not_assign_ambiguous_intent_to_last_group(self):
        seeds = [row for row in run_demo()["selected"]["keyword_candidates"] if row["group"] == "response"]
        self.assertEqual(expand_keywords(seeds, [{"terms": ["artex detection response"]}]), seeds)

    def test_live_failure_does_not_substitute_simulated_approval(self):
        for failure in (FileNotFoundError(), subprocess.TimeoutExpired("codex", 60)):
            with patch("argus.subprocess.run", side_effect=failure):
                run = argus.evaluate_run("live")
            self.assertTrue(run["error"])
            self.assertEqual(run["cases"][0]["decision"], "hold")
            self.assertEqual(run["cases"][0]["assessment_source"], "Codex unavailable")
            self.assertIsNone(run["draft"])

    def test_opt_in_analyst_gets_only_its_own_context(self):
        answer = dict(self.fit["artex"], case_id="artex")

        def simulated_process(command, **options):
            self.assertIn("--ephemeral", command)
            self.assertIn("read-only", command)
            self.assertEqual(options["timeout"], 60)
            self.assertNotIn("GOOGLE_ADS_ACCESS_TOKEN", options["env"])
            self.assertNotIn("ARGUS_CONVERSION_ID", options["env"])
            self.assertIn("enterprise identity", options["input"])
            for omitted in ("sample_interest", "parcel", "attributed_revenue", "Simulated ARTEX report"):
                self.assertNotIn(omitted, options["input"])
            path = Path(command[command.index("--output-last-message") + 1])
            path.write_text(json.dumps({"decisions": [answer]}))
            return subprocess.CompletedProcess(command, 0)

        settings = {"GOOGLE_ADS_ACCESS_TOKEN": "sample-only", "ARGUS_CONVERSION_ID": "999"}
        with patch.dict(os.environ, settings), patch("argus.subprocess.run", side_effect=simulated_process):
            run = argus.evaluate_run("live", signal_feed=sample_feed(), generate_ad=False)
            self.assertEqual(run["selected"]["id"], "artex")

    def test_model_can_decline_but_cannot_issue_incomplete_ad(self):
        fit = dict(self.fit["artex"], case_id="artex")
        with patch("argus.ask_codex", return_value={"decisions": [dict(fit, decision="decline")]}):
            self.assertEqual(argus.evaluate_run("live")["qualifying_count"], 0)
        for ad in (None, {"headline": "A" * 31, "description": "Long headline"},
                   {"headline": "=1", "description": "Formula"}, {"headline": "Empty", "description": ""}):
            with patch("argus.ask_codex", side_effect=[{"decisions": [fit]}, ad]):
                result = argus.evaluate_run("live")
                self.assertIsNone(result["selected"])
                self.assertTrue(result["error"])
                self.assertEqual(result["qualifying_count"], 0)


class TerminalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.csv = self.folder / "campaign.csv"

    def invoke(self, *flags, answer=""):
        with patch("sys.argv", ["argus.py", "--output", str(self.csv), *flags]), \
                patch("builtins.input", return_value=answer), patch("argus.ask_codex") as model, \
                redirect_stdout(io.StringIO()) as out:
            status = argus.main()
            model.assert_not_called()
            return status, out.getvalue()

    def test_default_full_review_prints_copy_and_requires_explicit_approval(self):
        for answer in ("", "approve", "no"):
            status, output = self.invoke(answer=answer)
            self.assertEqual(status, 0)
            self.assertIn("Campaign exclusions", output)
            self.assertIn("Tracking suffix", output)
            self.assertIn("Headlines", output)
            self.assertIn("Descriptions", output)
            self.assertFalse(self.csv.exists())
        self.invoke(answer="APPROVE")
        with self.csv.open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([r["Campaign status"] for r in rows if r["Campaign type"]], ["Paused"])
        before = self.csv.read_bytes()
        self.invoke("--preview", answer="APPROVE")
        self.assertEqual(self.csv.read_bytes(), before)

    def test_explicit_legacy_option(self):
        self.invoke("--scenario", "okta", "--single-ad", answer="APPROVE")
        with self.csv.open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["case_id"], "okta")
        self.assertIn("Session", rows[0]["headline"])

    def test_repeated_json_fields_and_null_feed_are_rejected(self):
        f = self.folder / "review.json"
        for value in ('{"id":"A","id":"B"}', 'null', '[]'):
            f.write_text(value)
            result, _ = self.invoke("--signal-feed", str(f), answer="APPROVE")
            self.assertEqual(result, 1)
            self.assertFalse(self.csv.exists())

    def test_failed_write_preserves_earlier_csv(self):
        self.csv.write_text("earlier")
        with patch("argus.os.replace", side_effect=OSError("interrupted")):
            status, _ = self.invoke(answer="APPROVE")
        self.assertEqual(status, 1)
        self.assertEqual(self.csv.read_text(), "earlier")
        self.assertEqual(list(self.folder.iterdir()), [self.csv])


if __name__ == "__main__":
    unittest.main()
