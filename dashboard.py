#!/usr/bin/env python3
"""Serve the local Argus review and approval dashboard."""

import argparse
import base64
import secrets
import sys
import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from approvals import Approvals, Expired, canonical, digest
from argus import FIXTURES, ROOT, evaluate_run, load_replay, opportunity_source, timestamp, read_json
from article_terms import mine_incident_keywords, review_article_terms, validate_articles
from connected_case import case_summary, evaluate_case, load_case
from google_ads import build_campaign, campaign_evidence
from search_evidence import VIEW_NAME, file_snapshot

ASSETS = ROOT / "dashboard"
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/search-evidence.js": ("search-evidence.js", "text/javascript; charset=utf-8"),
}


class DashboardHandler(BaseHTTPRequestHandler):
    timeout = 20

    def log_request(self, code="-", size="-"):
        # Keep query strings and review identifiers out of the access log.
        self.log_message("%s %s %s", getattr(self, "command", ""), getattr(self, "path", "").split("?")[0], code)

    def send_content(self, status, body, mime, attachment=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, payload):
        self.send_content(status, json.dumps(payload, allow_nan=False).encode(), "application/json; charset=utf-8")

    def local_request(self):
        host = f"127.0.0.1:{self.server.server_port}"
        return self.headers.get("Host") == host and self.headers.get("Origin") in (None, f"http://{host}")

    def allow_access(self):
        if not self.local_request():
            self.send_json(403, {"error": "Open the dashboard using its local URL."})
            return False
        if not self.server.password:
            return True
        encoded = base64.b64encode(("argus:" + self.server.password).encode())
        if secrets.compare_digest(self.headers.get("Authorization", "").encode(), b"Basic " + encoded):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Argus local account review"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def evidence_for(self, case, cutoff):
        return campaign_evidence(
            case, cutoff, snapshot=self.server.search_evidence or self.server.demo_search.get(case["id"]),
            performance_view=self.server.bigquery_view, inventory_view=self.server.bigquery_keyword_view,
            planner_customer=self.server.planner_customer, google_trends=self.server.google_trends,
            expected_campaign_id=self.server.comparison_id,
        )

    def do_GET(self):
        if not self.allow_access():
            return
        request = urlsplit(self.path)
        if request.path in STATIC:
            filename, mime = STATIC[request.path]
            return self.send_content(200, (ASSETS / filename).read_bytes(), mime)
        try:
            parameters = parse_qs(request.query)
            if request.path in ("/opportunities", "/search-evidence"):
                try:
                    scenario = parameters.get("scenario", ["artex"])[0]
                    if self.server.current:
                        if scenario != self.server.current["topic_id"]:
                            raise ValueError("Choose the incident configured for this review.")
                        if request.path == "/search-evidence":
                            raise ValueError("The account check runs only after the incident qualifies.")
                        demo, _ = case_summary(self.server.current)
                    else:
                        demo, _ = load_replay(scenario, self.server.feed)
                except ValueError as error:
                    return self.send_json(400, {"error": str(error)})
            if request.path == "/settings":
                if self.server.current:
                    package = self.server.current
                    return self.send_json(200, {"current": True, "feed": package["topic_id"],
                                                "name": package["case"]["incident"]["name"],
                                                "source": self.server.data_source})
                return self.send_json(200, {"feed": self.server.feed["topic_id"] if self.server.feed else None,
                                            "source": self.server.data_source})
            if request.path == "/opportunities":
                return self.send_json(200, {"source": self.server.data_source, "opportunities": [
                    {"id": case["id"], "title": case["title"], "source": opportunity_source(case, include_link=True)}
                    for case in demo["cases"]
                ]})
            if request.path == "/search-evidence":
                cutoff = demo["as_of"]
                if parameters.get("as_of") != [cutoff]:
                    return self.send_json(400, {"error": "Use the date and time set for this demo."})
                topics = parameters.get("topic", [])
                case = next((case for case in demo["cases"] if topics == [case["id"]]), None)
                if case is None:
                    return self.send_json(400, {"error": "Choose a topic from this demo."})
                preview = parameters.get("preview") == ["1"]
                review = review_article_terms(case, timestamp(cutoff), self.server.articles, timestamp, preview)
                case["article_review"] = review
                case["keyword_candidates"] = mine_incident_keywords(case["incident"], review) if case.get("incident") else []
                return self.send_json(200, self.evidence_for(case, cutoff))
            if request.path == "/export-status":
                result = self.server.history.read()
                return self.send_json(200, {"export": result[0] if result else None,
                                            "unverified": not result and self.server.history.output.exists()})
            if request.path == "/export":
                ids = parameters.get("id", [])
                if len(ids) != 1:
                    raise Expired
                receipt, content = self.server.history.read(ids[0])
                return self.send_content(200, content, "text/csv; charset=utf-8", "google-ads-editor.csv")
        except (Expired, FileNotFoundError):
            return self.send_json(404, {"error": "That export is unavailable. Reopen Saved export to verify the latest file."})
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, OverflowError):
            return self.send_json(503, {"error": "Argus could not verify this review. Check the data and output location."})
        self.send_json(404, {"error": "Dashboard page not found."})

    def do_POST(self):
        if not self.allow_access():
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536 or self.headers.get_content_type() != "application/json":
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self.send_json(400, {"error": "Invalid dashboard request."})

        workspace = self.headers.get("X-Argus-Review", "")
        if not re.fullmatch(r"[a-f0-9]{32}", workspace):
            return self.send_json(400, {"error": "Refresh the review page and try again."})
        workspace = digest(workspace.encode())
        history = self.server.history
        try:
            if self.path == "/run":
                return self.run_review(data, workspace)
            if self.path == "/reviewed":
                history.reviewed(workspace, data.get("token"))
                return self.send_json(200, {"reviewed": True})
            if self.path in ("/approve", "/decline"):
                receipt = history.decide(workspace, data.get("token"), self.path == "/approve",
                                         data.get("keywords"), data.get("daily_budget"))
                return self.send_json(200, {"export": receipt} if receipt else {"declined": True})
        except Expired:
            return self.send_json(409, {"error": "This review is closed or has expired. Return to Opportunities and run it again."})
        except ValueError as error:
            return self.send_json(400, {"error": str(error)})
        except (OSError, sqlite3.Error):
            return self.send_json(503, {"error": "Check the output folder, then refresh Saved export to confirm whether the file was saved."})
        except (KeyError, TypeError, OverflowError):
            return self.send_json(422, {"error": "The input data is incomplete. Check the data source and run again."})
        self.send_json(404, {"error": "Dashboard action not found."})

    def run_review(self, data, workspace):
        mode, preview, scenario = data.get("model"), data.get("preview"), data.get("scenario", "artex")
        if self.server.current:
            if mode != "live" or scenario != self.server.current["topic_id"] or not isinstance(preview, bool):
                return self.send_json(400, {"error": "This workspace requires a current incident and live review."})
        elif mode not in ("live", "mock") or not isinstance(preview, bool) or scenario not in ("artex", "okta"):
            return self.send_json(400, {"error": "Choose a demo incident and an analysis mode."})
        review_id = None if preview else self.server.history.begin(workspace)
        try:
            return self.analyze(mode, preview, scenario, review_id)
        finally:
            if review_id:
                self.server.history.abandon(review_id)

    def analyze(self, mode, preview, scenario, review_id):
        if self.server.current:
            run = evaluate_case(self.server.current, mode, preview=preview)
        else:
            run = evaluate_run(mode, preview, self.server.articles, scenario, generate_ad=False,
                               signal_feed=self.server.feed)
        campaign, evidence = None, None
        case = run["selected"]
        if case and not run["error"] and not preview:
            try:
                evidence = self.evidence_for(case, run["as_of"])
                campaign = build_campaign(run, evidence)
                if not campaign["groups"] or campaign.get("hold_reason"):
                    raise ValueError(campaign.get("hold_reason") or
                                     "No eligible new keywords. Review the source terms, existing coverage and demand.")
            except ValueError as error:
                case.update(decision="hold", reason=str(error), account_hold=True)
                run.update(selected=None, qualifying_count=0)
                campaign = None
        token = self.server.history.finish(review_id, campaign, run, evidence) if review_id else None
        return self.send_json(200, {"run": run, "token": token, "campaign": campaign, "evidence": evidence})


def make_server(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--output", type=Path, help="Override the private CSV destination.")
    parser.add_argument("--articles", type=Path, help="Read a dated article corpus.")
    parser.add_argument("--bigquery-keyword-view", help="Search an account-wide keyword inventory via bq.")
    parser.add_argument("--google-trends", action="store_true", help="Read the current US Google Trends feed during review.")
    parser.add_argument("--keyword-planner-customer", help="Use Keyword Planner for this Google Ads customer ID.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--search-evidence", type=Path, help="Use a local paid-search snapshot.")
    source.add_argument("--bigquery-view", help="Read paid-search snapshots from project.dataset.view via bq.")
    parser.add_argument("--signal-feed", type=Path, help="Use the dated report feed for its specified incident.")
    parser.add_argument("--current-case", type=Path, help="Reviewed current case. Requires all account checks.")
    parser.add_argument("--comparison-campaign-id", help="Expected Google Ads campaign for related results.")
    args = parser.parse_args(argv)
    readers = (args.bigquery_view, args.bigquery_keyword_view, args.keyword_planner_customer,
               args.google_trends, args.current_case, args.comparison_campaign_id)
    if any(value is not None and value is not False for value in readers) and not all(readers):
        parser.error("Current reviews require a reviewed case, both BigQuery views, customer and campaign IDs, and Trends.")
    if args.current_case and (args.signal_feed or args.articles or args.search_evidence):
        parser.error("Use only the approved inputs in the current case package.")
    if args.current_case and not re.fullmatch(r"[1-9][0-9]{0,18}", args.comparison_campaign_id):
        parser.error("Provide the numeric comparison campaign ID.")
    if args.keyword_planner_customer and not re.fullmatch(r"[0-9]{10}", args.keyword_planner_customer):
        parser.error("Keyword Planner requires a ten-digit customer ID.")
    if args.bigquery_view and not VIEW_NAME.fullmatch(args.bigquery_view):
        parser.error("--bigquery-view must use project.dataset.view.")
    if args.bigquery_keyword_view and not VIEW_NAME.fullmatch(args.bigquery_keyword_view):
        parser.error("--bigquery-keyword-view must use project.dataset.view.")
    try:
        search = file_snapshot(args.search_evidence) if args.search_evidence else None
        demo_search = {
            "artex": file_snapshot(FIXTURES / "search_evidence.json"),
            "okta": file_snapshot(FIXTURES / "search_evidence_okta.json"),
        } if not (args.bigquery_view or args.search_evidence) else {}
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as error:
        parser.error(f"Invalid paid-search snapshot: {error}")
    try:
        current = load_case(args.current_case) if args.current_case else None
        feed = read_json(args.signal_feed) if args.signal_feed else None
        if args.signal_feed:
            if not isinstance(feed, dict) or feed.get("topic_id") not in ("artex", "okta"):
                raise ValueError("The feed must describe one supported incident.")
            load_replay(feed["topic_id"], feed)
        articles = current["articles"] if current else validate_articles(
            read_json(args.articles or FIXTURES / "articles.json"), timestamp)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(f"Invalid review data: {error}")
    try:
        # A genuine receipt for a different data set must not appear in this workspace.
        scope = digest(canonical([args.keyword_planner_customer, args.bigquery_view, args.bigquery_keyword_view,
                                  args.comparison_campaign_id, current, search, demo_search, feed, articles,
                                  [digest((FIXTURES / file).read_bytes()) for file in
                                   ("demo.json", "incident_replays.json", "search_campaign.json", "mock_model.json")]]))
    except (ValueError, OSError) as error:
        parser.error(f"Check the review inputs: {error}")
    if args.output is None:
        location = ROOT / "output" / "approved"
        if current:
            location = ROOT / "output" / "current" / (current["as_of"][:10] + "-" + scope[:20])
        elif feed or args.articles or args.search_evidence:
            location = ROOT / "output" / "custom" / scope[:20]
        args.output = location / "google-ads-editor.csv"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), DashboardHandler)
    except (OverflowError, OSError) as error:
        parser.error(f"Could not open the local dashboard. Choose another --port. {error}")
    try:
        history = Approvals(args.output, scope, args.keyword_planner_customer, args.comparison_campaign_id)
    except (ValueError, sqlite3.Error, OSError) as error:
        server.server_close()
        parser.error(f"Could not open the approval history: {error}")

    server.password = secrets.token_urlsafe(24) if current else None
    server.search_evidence = search
    server.demo_search = demo_search
    server.planner_customer = args.keyword_planner_customer
    server.google_trends = args.google_trends
    server.articles = articles
    server.bigquery_view = args.bigquery_view
    server.bigquery_keyword_view = args.bigquery_keyword_view
    server.current = current
    server.comparison_id = args.comparison_campaign_id
    server.feed = feed
    server.data_source = ("Account checks configured" if any(readers) else
                          "Local account file" if search else "Simulated account activity")
    server.history = history
    return server


def main():
    with make_server() as server:
        if server.password:
            if not sys.stderr.isatty():
                raise SystemExit("Start the account review in an interactive terminal to see the temporary password.")
            print(f"Local account review. User argus. Temporary password {server.password}", file=sys.stderr)
            print(f"Private output folder {server.history.output.parent}", file=sys.stderr)
        print(f"Argus dashboard: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
