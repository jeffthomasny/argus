"""Read-only demand checks for incident-specific Search candidates."""

import json
import os
import re
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from article_terms import contains_term, expand_keywords, normalize_term
from search_evidence import terms_list, text

MAX_KEYWORD_SEEDS = 20


def planner_lookup(customer, candidates):
    absent = {"source": "unconfigured", "ideas": [], "checked_at": None}
    if not customer or not candidates:
        return absent
    token = os.environ.get("GOOGLE_ADS_ACCESS_TOKEN")
    if not re.fullmatch(r"[0-9]{10}", customer) or not token:
        return {**absent, "source": "unavailable"}
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    manager = os.environ.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID")
    if manager:
        if not re.fullmatch(r"[0-9]{10}", manager):
            return {**absent, "source": "unavailable"}
        headers["login-customer-id"] = manager

    aliases = {normalize_term(item["alias"]) for item in candidates}
    keywords = list(dict.fromkeys(item["keyword"] for item in candidates))
    payload = {
        "geoTargetConstants": ["geoTargetConstants/2840"],
        "language": "languageConstants/1000",
        "keywordPlanNetwork": "GOOGLE_SEARCH",
        "includeAdultKeywords": False,
        "pageSize": 1000,
    }
    url = f"https://googleads.googleapis.com/v26/customers/{customer}:generateKeywordIdeas"
    ideas = {}
    try:
        for start in range(0, len(keywords), MAX_KEYWORD_SEEDS):
            batch = {**payload, "keywordSeed": {"keywords": keywords[start:start + MAX_KEYWORD_SEEDS]}}
            # Never present a partial pull as a complete check.
            for _ in range(5):
                request = Request(url, data=json.dumps(batch).encode(), headers=headers, method="POST")
                with urlopen(request, timeout=8) as response:
                    page = json.load(response)
                if "error" in page or not isinstance(page.get("results", []), list):
                    raise ValueError("Planner returned an incomplete result.")
                for result in page.get("results", []):
                    if not text(result.get("text")) or not terms_list(result.get("closeVariants", [])):
                        raise ValueError("Planner returned invalid keywords.")
                    variants = [result["text"], *result.get("closeVariants", [])]
                    terms = [normalize_term(phrase) for phrase in variants]
                    anchored = [phrase for phrase in terms if any(contains_term(phrase, alias) for alias in aliases)]
                    if anchored:
                        metrics = result.get("keywordIdeaMetrics", {})
                        for field in ("avgMonthlySearches", "averageCpcMicros"):
                            if field in metrics and not re.fullmatch(r"[0-9]{1,18}", str(metrics[field])):
                                raise ValueError("Planner returned an invalid demand estimate.")
                        ideas[tuple(sorted(set(anchored)))] = {
                            "terms": anchored, "average_monthly_searches": metrics.get("avgMonthlySearches"),
                            "average_cpc_micros": metrics.get("averageCpcMicros"),
                        }
                if not page.get("nextPageToken"):
                    break
                batch["pageToken"] = page["nextPageToken"]
            else:
                return {**absent, "source": "unavailable"}
        return {"source": "google-ads", "ideas": list(ideas.values()),
                "checked_at": datetime.now(timezone.utc).isoformat()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {**absent, "source": "unavailable"}


def trends_lookup(enabled, review):
    """Check US Trending Now titles. A missing niche term leaves demand unknown."""
    result = {"source": "unconfigured", "terms": [], "checked_at": None}
    if not enabled or not review["incident_aliases"]:
        return result
    aliases = [normalize_term(entry["alias"]) for entry in review["incident_aliases"]]
    try:
        with urlopen("https://trends.google.com/trending/rss?geo=US", timeout=6) as response:
            feed = ElementTree.fromstring(response.read(2_000_000))
        if feed.find("channel") is None:
            raise ValueError("Expected a Trends feed")
        now = datetime.now(timezone.utc)
        terms = []
        for item in feed.findall("./channel/item"):
            title, published = item.findtext("title"), item.findtext("pubDate")
            if not title or not published:
                continue
            if timedelta() <= now - parsedate_to_datetime(published) <= timedelta(hours=24):
                terms.append(normalize_term(title))
        if not terms:
            raise ValueError("No dated trend observations from the last 24 hours.")
        return {"source": "google-trends", "checked_at": now.isoformat(),
                "terms": [term for term in terms if any(contains_term(term, alias) for alias in aliases)]}
    except (ElementTree.ParseError, OSError, ValueError, TypeError, OverflowError):
        return {**result, "source": "unavailable"}


def variant_groups(ideas):
    """Overlapping close-variant lists across Planner batches form one group."""
    links = {}
    for idea in ideas:
        terms = [normalize_term(term) for term in idea["terms"]]
        for term in terms:
            links.setdefault(term, set()).add(terms[0])
            links[terms[0]].add(term)
    groups = {}
    for start in links:
        if start in groups:
            continue
        members, pending = set(), [start]
        while pending:
            term = pending.pop()
            if term not in members:
                members.add(term)
                pending.extend(links[term])
        group = sorted(members)
        for term in members:
            groups[term] = group
    return groups


def annotate_candidates(candidates, pull, planner, trends=None):
    trends = trends or {"terms": []}
    ideas = {normalize_term(term): idea for idea in planner["ideas"] for term in idea["terms"]}
    groups = variant_groups(planner["ideas"])
    demo = pull["origin"] == "demo" and trends.get("source") == "demo"
    verified = pull["origin"] == "bigquery" and pull.get("verified") is True
    active, observed = {}, {}
    for row in pull["rows"]:
        if row.get("active") is True:
            active[normalize_term(row["keyword"])] = row["keyword"]
        for query in [row["keyword"], *(row.get("observed_search_terms") or [])]:
            observed.setdefault(normalize_term(query), row["keyword"])
    rows = []
    for candidate in expand_keywords(candidates, planner["ideas"]):
        keyword = candidate["keyword"]
        idea = ideas.get(keyword)
        variants = groups.get(keyword, [keyword])
        enabled = next((active[term] for term in variants if term in active), None)
        coverage = enabled or next((observed[term] for term in variants if term in observed), None)
        volume = (idea or {}).get("average_monthly_searches")
        has_volume = bool(re.fullmatch(r"[0-9]{1,18}", str(volume))) and int(volume) > 0
        trending = keyword in trends["terms"]
        if pull.get("truncated") or not (verified or demo):
            decision, reason = "Watch", "Check the complete account inventory before adding a new term."
        elif enabled or (demo and coverage):
            reason = (f"The sample account matched this search through “{coverage}”." if demo
                      else f"An enabled keyword already covers this term or variant: “{enabled}”.")
            decision = "Reuse"
        elif coverage:
            decision, reason = "Watch", "Historical activity found. Confirm current targeting before reuse."
        elif any(word in keyword.split() for word in ("checklist", "advisory")):
            decision, reason = "Watch", "This search suggests a document. The offer is a platform demo."
        elif trending and (demo or (has_volume and trends.get("source") == "google-trends")):
            decision = "Include"
            reason = ("Simulated search interest with no observed account match." if demo
                      else "Current US search interest and Planner history support this term.")
        elif has_volume or trending:
            decision, reason = "Test", "Partial demand evidence. Select only for an exploratory test."
        elif candidate["origin"] == "Keyword Planner" or "recovery" in keyword or "notification" in keyword:
            decision, reason = "Watch", "Buyer intent needs more evidence."
        else:
            decision, reason = "Test", "Relevant buyer task. Search demand is unverified."
        rows.append({**candidate, "covered_by": coverage, "planner": idea,
                     "decision": decision, "reason": reason})
    # Rank only after eligibility checks. Traverse a copy to retain display order.
    represented = set()
    for row in sorted(rows, key=lambda item: item["decision"] != "Include"):
        if row["decision"] not in ("Include", "Test"):
            continue
        keyword = row["keyword"]
        if keyword in represented:
            row.update(decision="Watch", reason="Another candidate represents this Planner variant group.")
        else:
            represented.update(groups.get(keyword, [keyword]))
    return rows
