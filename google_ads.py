"""Prepare a single, evidence-backed Google Search review and its paused export."""

import argparse
import json
import os
import re
from datetime import date, timedelta
from decimal import Decimal, ROUND_DOWN
from math import isfinite
from unicodedata import east_asian_width, normalize
from urllib.parse import urlsplit

from argus import FIXTURES, read_json, write_csv
from article_terms import contains_term, normalize_term
from keyword_planner import annotate_candidates, planner_lookup, trends_lookup
from search_evidence import (
    CONVERSION, VIEW_NAME, current_cutoff, file_snapshot, keyword_pull, metric, search_report, text,
    utc_now, utc_time, validate_load,
)

FIELDS = [
    "Campaign", "Campaign type", "Campaign status", "Networks", "Daily budget",
    "Bid strategy type", "Start date", "End date", "Final URL suffix",
    "Languages", "Location", "Ad group", "Ad group type", "Ad group status", "Max CPC",
    "Keyword", "Criterion type", "Status", "Ad type", "Final URL", "Path 1", "Path 2",
    "Link text", "Callout text",
] + [f"Headline {index}" for index in range(1, 16)] + [
    f"Description {index}" for index in range(1, 5)
]


def account_limits():
    conversion = os.environ.get("ARGUS_CONVERSION_ID", "")
    limit = os.environ.get("ARGUS_DAILY_LIMIT_USD", "")
    if (not re.fullmatch(r"[0-9]+", conversion) or not re.fullmatch(r"[0-9]{1,7}(?:[.][0-9]{1,2})?", limit)
            or not 0.01 <= float(limit) <= 1_000_000):
        raise ValueError("Confirm the qualified demo conversion ID and daily budget ceiling.")
    return conversion, float(limit)


class InventoryHold(ValueError):
    def __init__(self, pull):
        self.pull = pull
        super().__init__(pull["error"] or "More than 50 matches. Review complete inventory before selection.")


def account_reads(cutoff, topic_id, review, candidates, performance_view, inventory_view, customer,
                  campaign_id=None):
    """Verify account data and read demand. No model calls, writes or ad mutations."""
    if not current_cutoff(cutoff):
        raise ValueError("Connected checks require today’s midnight UTC cutoff.")
    if (not VIEW_NAME.fullmatch(performance_view) or not VIEW_NAME.fullmatch(inventory_view)
            or not re.fullmatch(r"[0-9]{10}", customer)
            or not isinstance(campaign_id, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", campaign_id)):
        raise ValueError("Check the BigQuery views, ten-digit Ads customer ID and comparison campaign ID.")
    conversion, limit = account_limits()
    search, error = search_report(cutoff, topic_id, view=performance_view, customer=customer)
    if error:
        raise ValueError(error)
    if search.get("campaign_id") != campaign_id:
        raise ValueError("The performance snapshot does not match the requested campaign.")
    validate_load(search, cutoff, customer, conversion, len(search["keywords"]))
    pull = keyword_pull(cutoff, review, search, inventory_view)
    if not pull["verified"]:
        raise InventoryHold(pull)
    planner = planner_lookup(customer, candidates)
    trends = trends_lookup(True, review)
    if planner["source"] != "google-ads" or trends["source"] != "google-trends":
        raise ValueError("Refresh Keyword Planner and Google Trends before preparing a connected campaign.")
    if not all(timedelta() <= utc_now() - utc_time(at) <= timedelta(hours=1)
               for at in (planner["checked_at"], trends["checked_at"], pull["targeting_checked_at"])):
        raise ValueError("Refresh targeting, Planner and Trends checks within the same hour.")
    return search, pull, planner, trends, limit


def campaign_evidence(case, cutoff, *, snapshot=None, performance_view=None,
                      inventory_view=None, planner_customer=None, google_trends=False, expected_campaign_id=None):
    review = case["article_review"]
    candidates = case["keyword_candidates"]
    search, hold, limit = None, None, None
    planner = {"source": "unconfigured", "ideas": [], "checked_at": None}
    trends = {"source": "unconfigured", "terms": [], "checked_at": None}
    connected = bool(performance_view or inventory_view or planner_customer or google_trends or expected_campaign_id)
    pull = keyword_pull(cutoff, review)
    try:
        if not review["terms"] or not candidates:
            raise ValueError("No incident keywords have supporting article evidence.")
        if connected:
            if snapshot is not None or not all((performance_view, inventory_view, planner_customer,
                                               google_trends, expected_campaign_id)):
                raise ValueError("Use both BigQuery views, the Ads customer, comparison campaign and Trends together. Leave demo data disconnected.")
            if case.get("coverage_source") != "imported" or case.get("decision") != "fit":
                raise ValueError("Account checks require verified current news and an approved buyer-fit assessment.")
            search, pull, planner, trends, limit = account_reads(
                cutoff, case["id"], review, candidates, performance_view, inventory_view,
                planner_customer, expected_campaign_id)
        else:
            if case.get("coverage_source") == "imported" and snapshot and snapshot.get("sample"):
                raise ValueError("Imported coverage cannot use simulated account performance or demand.")
            search, error = search_report(cutoff, case["id"], snapshot)
            if error:
                raise ValueError(error)
            pull = keyword_pull(cutoff, review, search)
            if not search["sample"]:
                raise ValueError("Local account snapshots are for review only. Confirm current inventory in BigQuery.")
            if pull["error"]:
                raise ValueError(pull["error"])
            trends = {"source": "demo", "terms": search.get("sample_interest", []), "checked_at": cutoff}
    except ValueError as exc:
        hold = str(exc)
        if isinstance(exc, InventoryHold):
            pull = exc.pull
        if connected:
            pull["error"] = hold
    pull["as_of"] = cutoff
    decisions = annotate_candidates(candidates, pull, planner, trends)
    if hold:
        for item in decisions:
            item.update(decision="Watch", reason=hold)
    if connected:
        # The interface needs matches and metrics, not the raw query log.
        for row in pull["rows"]:
            row.pop("observed_search_terms", None)
        if search:
            search = {**search, "keywords": [
                {key: value for key, value in row.items() if key != "query"} for row in search["keywords"]
            ]}
    return {
        "search": search, "error": hold, "keyword_pull": pull, "daily_limit": limit,
        "origin": ("bigquery" if performance_view else "file") if search else None,
        "checked_at": min(pull["targeting_checked_at"], planner["checked_at"], trends["checked_at"],
                          key=utc_time) if connected and not hold else None,
        "mining": {"candidates": decisions, "planner_source": planner["source"], "hold_reason": hold,
                   "planner_checked_at": planner["checked_at"], "trends": trends},
    }


def pilot_settings(search, days):
    # The planning allowance is one target acquisition over three calendar days.
    start = utc_now().date() if search and not search["sample"] else date.today()
    settings = {
        "start_date": start.isoformat(), "end_date": (start + timedelta(days=days - 1)).isoformat(),
        "currency": None, "daily_budget": None, "target_cpl": None, "max_economic_cpc": None,
        "observed_cpc": None, "conversion_rate": None, "sample": False,
        "bidding": None, "max_cpc": None, "qualified_demos": None,
    }
    if not search:
        return settings
    settings.update(currency=search["currency"], sample=search["sample"])
    if (search["conversion"] != CONVERSION or search["currency"] != "USD"
            or (not search["sample"] and search.get("tracking_verified") is not True)):
        return settings
    target = search.get("target_cpl")
    recent = [week for item in search["keywords"] for week in item["weekly"][-4:]]
    clicks = sum(week[1] for week in recent)
    leads = sum(week[2] for week in recent)
    settings["qualified_demos"] = leads
    if clicks:
        settings.update(observed_cpc=sum(week[3] for week in recent) / clicks,
                        conversion_rate=leads / clicks)
        if target and target >= days * 0.01 and 0 < leads <= clicks and settings["observed_cpc"] > 0:
            settings.update(target_cpl=target, daily_budget=round(target / days, 2),
                            bidding="Maximize conversions")
            settings["max_economic_cpc"] = target * leads / clicks
            # Pilot heuristic for sparse conversion history, using comparable clicks.
            if leads < 15:
                maximum = min(settings["observed_cpc"], settings["max_economic_cpc"])
                bid = float(Decimal(str(maximum)).quantize(Decimal("0.01"), rounding=ROUND_DOWN))
                if bid < 0.01:
                    settings.update(bidding=None, daily_budget=None)
                else:
                    settings.update(bidding="Manual CPC", max_cpc=bid)
    return settings


def contextual_groups(candidates, incident, templates):
    groups = []
    for purpose, profile in incident["ad_groups"].items():
        terms = [item for item in candidates if item["group"] == purpose]
        if not any(item["decision"] in ("Include", "Test") for item in terms):
            continue
        template = templates[purpose]
        ads = []
        for ad in template["ads"]:
            ads.append({**ad, "headlines": profile["headlines"] + ad["headlines"],
                        "descriptions": [profile["description"], *ad["descriptions"]]})
        groups.append({
            "purpose": purpose, "name": profile["name"], "path": template["path"],
            "search_intent": profile["search_intent"], "ads": ads, "candidates": terms,
            "keywords": [[item["keyword"], item["match"]] for item in terms if item["decision"] == "Include"],
        })
    return groups


def build_campaign(run, evidence=None):
    if run["preview"] or run["error"] or not run["selected"] or run["qualifying_count"] != 1:
        raise ValueError("One qualifying opportunity is required to assemble the Search campaign.")
    case = run["selected"]
    if not case.get("incident") or case.get("decision") != "fit" or not case.get("cited"):
        raise ValueError("A supported incident and a cited report are required before assembly.")
    if evidence is None:
        filename = "search_evidence.json" if case["id"] == "artex" else "search_evidence_okta.json"
        evidence = campaign_evidence(case, run["as_of"], snapshot=file_snapshot(FIXTURES / filename))
    campaign = read_json(FIXTURES / "search_campaign.json")
    incident = case["incident"]
    brief = run["advertiser"]
    search = evidence["search"]
    hold = evidence.get("error")
    if search and (search["topic_id"] != case["id"] or utc_time(search["as_of"]) != utc_time(run["as_of"])):
        hold = "The account report does not match this incident and date."
    if search and not search["sample"] and not evidence["keyword_pull"].get("verified"):
        hold = hold or "Confirm active account targeting before assembly."
    settings = pilot_settings(None if hold else search, campaign["days"])
    limit = evidence.get("daily_limit")
    if not settings["daily_budget"]:
        hold = hold or "Review conversion tracking, comparable leads and budget before assembly."
    elif limit is not None:
        settings["daily_budget"] = min(limit, settings["daily_budget"])
    campaign.update(hold_reason=hold, daily_limit=limit, as_of=run["as_of"], incident_id=case["id"],
                    customer_id=search.get("customer_id") if search and not search["sample"] else None,
                    comparison_campaign_id=search.get("campaign_id") if search and not search["sample"] else None,
                    load_id=search.get("load_id") if search else None,
                    conversion_id=search.get("conversion_id") if search else None,
                    checked_at=evidence.get("checked_at"))
    campaign.update(settings)
    campaign.update(
        name=f"{brief['name']} | US Search | {incident['name']} | {settings['start_date']}",
        goal=brief["conversion_goal"], offer=brief["offer"], mode=run["model"],
        tracking="utm_source=google&utm_medium=cpc&utm_campaign={campaignid}&utm_content={adgroupid}-{creative}&utm_term={keyword}",
    )
    campaign["negative_keywords"].update(incident["negatives"])
    campaign["groups"] = [] if hold else contextual_groups(evidence["mining"]["candidates"], incident, campaign["groups"])
    validate_assets(campaign)
    return campaign


def safe_cell(value):
    return text(value) and not normalize("NFKC", value).lstrip().startswith(("=", "+", "-", "@"))


def fits_ad_field(value, limit):
    return (safe_cell(value) and value == value.strip()
            and sum(2 if east_asian_width(c) in ("W", "F") else 1 for c in value) <= limit)


def valid_phrase(term):
    return (text(term) and len(term) <= 80 and len(term.split()) <= 10
            and re.fullmatch(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)*", term) is not None)


def validate_assets(campaign):
    if (campaign.get("days") != 3 or campaign.get("language") != "en"
            or campaign.get("location") != "United States"):
        raise ValueError("Verify the US, English, three-day pilot settings.")
    if not fits_ad_field(campaign["name"], 128):
        raise ValueError("Check the campaign name and its 128-character limit.")
    names = [group["name"] for group in campaign["groups"]]
    if (not all(fits_ad_field(name, 255) for name in names)
            or len(names) != len({normalize("NFKC", name).casefold() for name in names})):
        raise ValueError("Use unique ad group names of up to 255 characters.")
    if not all(map(valid_phrase, campaign["negative_keywords"])):
        raise ValueError("Use plain English words or numbers for exclusions, up to 10 words and 80 characters.")
    negatives = [normalize_term(term) for term in campaign["negative_keywords"]]
    if not negatives or not all(negatives) or len(negatives) != len(set(negatives)):
        raise ValueError("Review the campaign exclusions.")
    destinations = list(campaign["sitelinks"].values())
    if any(not fits_ad_field(value, 25) for value in [*campaign["sitelinks"], *campaign["callouts"]]):
        raise ValueError("Check the length of each sitelink and callout.")
    for group in campaign["groups"]:
        for keyword, match in group["keywords"]:
            if not valid_phrase(keyword) or match not in ("Exact", "Phrase"):
                raise ValueError("Check the keyword text and match type.")
            if any(contains_term(normalize_term(keyword), negative) for negative in negatives):
                raise ValueError(f"A campaign exclusion blocks {keyword}.")
        if not re.fullmatch(r"[a-z0-9-]{1,15}", group["path"]):
            raise ValueError("An ad display path is invalid.")
        if len(group["ads"]) != 2 or len({ad["final_url"] for ad in group["ads"]}) != 2:
            raise ValueError("Each selected task requires two ads with distinct destinations.")
        for ad in group["ads"]:
            destinations.append(ad["final_url"])
            for field, minimum, maximum, limit in (
                ("headlines", 3, 15, 30), ("descriptions", 2, 4, 90)
            ):
                values = ad[field]
                if (not minimum <= len(values) <= maximum
                        or any(not fits_ad_field(value, limit) for value in values)
                        or len({normalize("NFKC", value).casefold() for value in values}) != len(values)):
                    raise ValueError(f"Invalid Search ad {field} in {group['name']}.")
    for destination in destinations:
        url = urlsplit(destination)
        if (url.scheme != "https" or url.netloc != "artemissecurity.com" or url.query or url.fragment
                or url.path not in ("/platform", "/platform/investigation", "/platform/response",
                                    "/platform/ai-soc", "/platform/ai-soar", "/platform/detection")):
            raise ValueError("Check the Artemis landing pages.")


def selected_campaign(campaign, keywords=None, daily_budget=None, *, planner_customer=None, expected_campaign_id=None):
    # The browser can choose from this review. All exported fields come from the server.
    if campaign.get("hold_reason"):
        raise ValueError(campaign["hold_reason"])
    if campaign["sample"]:
        if planner_customer is not None or expected_campaign_id is not None:
            raise ValueError("Demo campaigns cannot use a connected account.")
    else:
        if (not planner_customer or campaign.get("customer_id") != planner_customer
                or not expected_campaign_id or campaign.get("comparison_campaign_id") != expected_campaign_id):
            raise ValueError("Review the Ads customer and comparison campaign again before approval.")
        conversion, limit = account_limits()
        if (conversion != campaign.get("conversion_id") or limit != campaign.get("daily_limit")
                or not current_cutoff(campaign["as_of"]) or not campaign.get("checked_at")
                or not timedelta() <= utc_now() - utc_time(campaign["checked_at"]) <= timedelta(hours=1)):
            raise ValueError("Refresh account and demand checks before approval.")
    if keywords is None:
        keywords = [term for group in campaign["groups"] for term, _ in group["keywords"]]
    if not isinstance(keywords, list) or not keywords or not all(isinstance(k, str) for k in keywords):
        raise ValueError("Select at least one Include or Test keyword.")
    selected = set(keywords)
    if len(selected) != len(keywords):
        raise ValueError("A keyword was selected more than once.")
    groups = []
    for group in campaign["groups"]:
        chosen = []
        for item in group["candidates"]:
            term = item["keyword"]
            if term not in selected:
                continue
            if item["decision"] not in ("Include", "Test"):
                raise ValueError("Reuse and Watch keywords cannot enter the export.")
            if (not valid_phrase(term) or normalize_term(term) != term
                    or item["match"] not in ("Exact", "Phrase")):
                raise ValueError("Check the keyword text and match type.")
            if any(contains_term(term, normalize_term(negative)) for negative in campaign["negative_keywords"]):
                raise ValueError(f"A campaign exclusion blocks {term}.")
            selected.remove(term)
            chosen.append([term, item["match"]])
        if chosen:
            groups.append({**group, "keywords": chosen})
    if selected or not groups:
        raise ValueError("The selection does not match the current review.")
    budget = campaign["daily_budget"] if daily_budget is None else daily_budget
    if (type(budget) not in (int, float) or not 0.01 <= budget <= 1000000
            or not isfinite(budget) or round(budget, 2) != budget):
        raise ValueError("Enter a positive daily budget with up to two decimal places.")
    if campaign.get("daily_limit") is not None and budget > campaign["daily_limit"]:
        raise ValueError("Daily budget exceeds the approved account limit.")
    if campaign.get("currency") != "USD":
        raise ValueError("Review the pilot budget in USD.")
    bid = campaign.get("max_cpc")
    leads = campaign.get("qualified_demos")
    if not metric(leads) or not leads:
        raise ValueError("Confirm qualified demo history before approving bids.")
    if campaign.get("bidding") == "Manual CPC":
        limits = (campaign.get("observed_cpc"), campaign.get("max_economic_cpc"))
        if (not all(map(metric, limits)) or not metric(bid) or not 0.01 <= bid <= min(limits)
                or round(bid, 2) != bid or leads >= 15):
            raise ValueError("Check the manual bid against the click cost and target.")
    elif campaign.get("bidding") != "Maximize conversions" or bid is not None or leads < 15:
        raise ValueError("Review the bid strategy and conversion history.")
    start = date.today() if campaign["sample"] else utc_now().date()
    if (campaign["start_date"] != start.isoformat()
            or campaign["end_date"] != (start + timedelta(days=2)).isoformat()):
        raise ValueError("The review date changed. Run the review again to refresh the campaign dates.")
    result = {**campaign, "groups": groups, "daily_budget": budget}
    if not campaign["sample"]:
        result["approved_customer"] = planner_customer
        result["approved_comparison"] = expected_campaign_id
    return result


def export_campaign(path, campaign, keywords=None, daily_budget=None):
    campaign = selected_campaign(campaign, keywords, daily_budget, planner_customer=campaign.get("approved_customer"),
                                 expected_campaign_id=campaign.get("approved_comparison"))
    validate_assets(campaign)
    base = {"Campaign": campaign["name"]}
    rows = [
        {**base, "Campaign type": "Search", "Campaign status": "Paused",
         "Networks": "Google Search", "Daily budget": campaign["daily_budget"],
         "Bid strategy type": campaign["bidding"], "Start date": campaign["start_date"],
         "End date": campaign["end_date"], "Final URL suffix": campaign["tracking"],
         "Languages": campaign["language"]},
        {**base, "Location": campaign["location"]},
    ]
    rows.extend({**base, "Keyword": keyword, "Criterion type": "Campaign negative phrase"}
                for keyword in sorted(campaign["negative_keywords"]))
    rows.extend({**base, "Link text": text, "Final URL": url, "Status": "Paused"}
                for text, url in sorted(campaign["sitelinks"].items()))
    rows.extend({**base, "Callout text": text, "Status": "Paused"} for text in campaign["callouts"])
    for group in campaign["groups"]:
        parent = {**base, "Ad group": group["name"]}
        rows.append({**parent, "Ad group type": "Standard", "Ad group status": "Paused",
                     "Max CPC": campaign["max_cpc"]})
        rows.extend(
            {**parent, "Keyword": keyword, "Criterion type": match, "Status": "Paused"}
            for keyword, match in group["keywords"]
        )
        for ad in group["ads"]:
            rows.append({
                **parent, "Ad type": "Responsive search ad", "Status": "Paused",
                "Final URL": ad["final_url"], "Path 1": group["path"],
                **{f"Headline {i}": value for i, value in enumerate(ad["headlines"], 1)},
                **{f"Description {i}": value for i, value in enumerate(ad["descriptions"], 1)},
            })
    for row in rows:
        for value in row.values():
            if isinstance(value, str) and not safe_cell(value):
                raise ValueError("Review unexpected control characters or spreadsheet formulas in campaign fields.")
    write_csv(path, FIELDS, rows)


def preflight(*, as_of, customer, campaign_id, topic, alias, keyword, performance_view, inventory_view):
    """Exercise the read-only connectors without approving a story or creating a campaign."""
    try:
        if (not re.fullmatch(r"[1-9][0-9]{0,18}", campaign_id)
                or not re.fullmatch(r"[a-z0-9_-]{1,80}", topic)):
            raise ValueError("Identify a numeric comparison campaign and a lowercase topic ID.")
        alias, keyword = normalize_term(alias), normalize_term(keyword)
        if (not alias or not keyword or len(keyword) > 80 or len(keyword.split()) > 10
                or not contains_term(keyword, alias)):
            raise ValueError("Use a short search phrase that includes the incident name.")
        review = {"incident_aliases": [{"alias": alias}]}
        search, pull, planner, trends, _ = account_reads(
            as_of, topic, review, [{"alias": alias, "keyword": keyword}],
            performance_view, inventory_view, customer, campaign_id)
        if not pilot_settings(search, 3)["daily_budget"]:
            raise ValueError("Comparable performance cannot support a budget. Check tracking, clicks and leads.")
        rows = pull["rows"]
        return {
            "status": "pass", "reason": "Read-only checks passed. Demand and campaign approval are separate.",
            "as_of": as_of, "performance_keywords": len(search["keywords"]),
            "inventory_matches": len(rows), "enabled_matches": sum(row["active"] for row in rows),
            "planner_ideas": len(planner["ideas"]), "matching_trends": len(trends["terms"]),
            "tracking_verified": True, "targeting_checked_at": pull["targeting_checked_at"],
        }
    except ValueError as exc:
        return {"status": "hold", "reason": str(exc)}


def main():
    parser = argparse.ArgumentParser(description="Read-only account and demand check. No export or approval.")
    parser.add_argument("--preflight", action="store_true", required=True,
                        help="Request BigQuery, Keyword Planner and US Trends reads.")
    for option in ("as-of", "customer", "campaign-id", "topic", "alias", "keyword", "performance-view", "inventory-view"):
        parser.add_argument("--" + option, required=True)
    args = vars(parser.parse_args())
    del args["preflight"]
    result = preflight(**args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
