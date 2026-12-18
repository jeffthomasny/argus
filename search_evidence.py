"""Validate paid-search evidence. A missing inventory can never prove absence."""

import json
import math
import re
import subprocess
from datetime import datetime, timedelta, timezone

from argus import read_json, timestamp
from article_terms import account_search_terms, contains_term, normalize_term


VIEW_NAME = re.compile(r"[a-z][a-z0-9-]*\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+")
MATCH_TYPES = ("Exact", "Phrase", "Broad")
CONVERSION = "Qualified demo request"
READ_ERRORS = (OSError, KeyError, AttributeError, TypeError, ValueError, OverflowError, subprocess.SubprocessError)


def utc_time(value):
    if not isinstance(value, str) or timestamp(value).utcoffset() != timedelta(0):
        raise ValueError("Use a timestamp with an explicit UTC offset.")
    return timestamp(value)


def utc_now():
    return datetime.now(timezone.utc)


def current_cutoff(as_of):
    return utc_time(as_of) == utc_now().replace(hour=0, minute=0, second=0, microsecond=0)


def text(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def terms_list(value):
    return isinstance(value, list) and all(text(term) for term in value)


def metric(value):
    return type(value) in (int, float) and 0 <= value <= 10**12 and math.isfinite(value)


def traffic(row):
    return (isinstance(row, list) and len(row) == 4 and all(map(metric, row))
            and type(row[0]) is int and type(row[1]) is int and row[1] <= row[0])


def check_money(record, field, breakdown):
    """Retain known weeks and gaps when the keyword has no explicit total."""
    total = record.get(field)
    if total is None:
        return breakdown
    if not metric(total):
        raise ValueError(f"Invalid {field}.")
    delta = math.fsum(value for value in breakdown if value is not None) - total
    if delta > 0.005 or (None not in breakdown and abs(delta) > 0.005):
        raise ValueError(f"Reconcile {field} with the supporting rows.")
    return [total]


def validate_snapshot(snapshot):
    if not isinstance(snapshot, dict) or type(snapshot.get("sample")) is not bool:
        raise ValueError("Declare whether this is sample data.")
    cutoff = utc_time(snapshot.get("as_of"))
    if cutoff != cutoff.replace(hour=0, minute=0, second=0, microsecond=0):
        raise ValueError("Use the UTC midnight after the reporting window.")
    if not all(text(snapshot.get(field)) for field in ("source", "topic_id", "topic")):
        raise ValueError("Identify the source, topic ID and topic.")
    if snapshot.get("currency") != "USD" or snapshot.get("conversion") != CONVERSION:
        raise ValueError("This campaign requires USD and qualified demo requests.")
    if snapshot.get("target_cpl") is not None and not metric(snapshot["target_cpl"]):
        raise ValueError("Invalid cost per qualified demo target.")
    if not all(terms_list(snapshot.get(field, [])) for field in ("sample_interest", "unmatched_terms")):
        raise ValueError("Search terms and simulated interest must be lists of phrases.")
    if not snapshot["sample"] and "sample_interest" in snapshot:
        raise ValueError("Remove simulated interest from the account snapshot.")
    keywords = snapshot.get("keywords")
    if not isinstance(keywords, list) or not keywords:
        raise ValueError("Provide at least one comparable keyword.")
    seen = set()
    financials = {"attributed_revenue": [], "other_costs": []}
    for keyword in keywords:
        if (not isinstance(keyword, dict) or not text(keyword.get("keyword"))
                or not text(keyword.get("group")) or keyword.get("match") not in MATCH_TYPES
                or (keyword.get("query") is not None and not text(keyword["query"]))):
            raise ValueError("Invalid keyword, ad group, match type or observed search.")
        key = (keyword["group"].strip().casefold(), keyword["keyword"].strip().casefold(), keyword["match"])
        if key in seen:
            raise ValueError("A keyword and match type appear twice in one ad group.")
        seen.add(key)
        weekly = keyword.get("weekly")
        if not isinstance(weekly, list) or len(weekly) != 8 or not all(map(traffic, weekly)):
            raise ValueError("Provide eight weeks of impressions, clicks, qualified leads and spend.")
        finance = keyword.get("weekly_financials")
        if finance is not None and (
            not isinstance(finance, list) or len(finance) != 4 or any(
                week is not None and (not isinstance(week, list) or len(week) != 2 or not all(map(metric, week)))
                for week in finance
            )
        ):
            raise ValueError("Provide four weeks of revenue and other costs, or null for missing weeks.")
        for index, field in enumerate(financials):
            parts = [week[index] if week is not None else None for week in (finance or [None] * 4)]
            financials[field].extend(check_money(keyword, field, parts))
    for field, parts in financials.items():
        check_money(snapshot, field, parts)
    return snapshot


def file_snapshot(path):
    return validate_snapshot(read_json(path))


def query_bigquery(view, query, as_of, *parameters):
    if not VIEW_NAME.fullmatch(view):
        raise ValueError("Use a BigQuery view name in project.dataset.view form.")
    result = subprocess.run(
        ["bq", f"--project_id={view.split('.', 1)[0]}", "--format=json", "--quiet", "query",
         "--use_legacy_sql=false", "--maximum_bytes_billed=1000000000", "--job_timeout_ms=10000",
         f"--parameter=cutoff:TIMESTAMP:{as_of}", *parameters, query],
        capture_output=True, text=True, check=True, timeout=15,
    )
    rows = json.loads(result.stdout)
    if not isinstance(rows, list):
        raise ValueError("Expected BigQuery rows.")
    return rows


def bigquery_snapshot(view, as_of, topic_id, customer=None):
    query = (
        f"SELECT snapshot_json FROM `{view}` "
        "WHERE replay_cutoff = @cutoff AND topic_id = @topic AND customer_id = @customer LIMIT 2"
    )
    rows = query_bigquery(view, query, as_of, f"--parameter=topic:STRING:{topic_id}",
                          f"--parameter=customer:STRING:{customer}")
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("Expected one snapshot for this topic and cutoff.")
    snapshot = validate_snapshot(json.loads(rows[0]["snapshot_json"]))
    if snapshot["sample"]:
        raise ValueError("The warehouse snapshot must be marked as observed data.")
    return snapshot


def validate_load(load, as_of, customer, conversion_id, count):
    """A dated completion record is independent of the rows matching this search."""
    if (not isinstance(load, dict) or load.get("complete") is not True
            or load.get("sample") is not False or not text(load.get("load_id"))
            or not re.fullmatch(r"[0-9]{10}", customer or "") or load.get("customer_id") != customer
            or not re.fullmatch(r"[0-9]+", conversion_id or "") or load.get("conversion_id") != conversion_id
            or load.get("tracking_verified") is not True
            or (load.get("country"), load.get("currency"), load.get("time_zone")) != ("US", "USD", "UTC")
            or type(count) is not int or count < 1 or type(load.get("row_count")) is not int
            or load["row_count"] != count):
        raise ValueError("Confirm the account, conversion, region and complete row count.")
    cutoff = utc_time(as_of)
    if (not current_cutoff(as_of) or utc_time(load.get("as_of")) != cutoff
            or not cutoff <= utc_time(load.get("loaded_at")) <= utc_now()):
        raise ValueError("Refresh account reporting through yesterday in UTC.")


def bigquery_keyword_rows(view, as_of, terms, customer):
    # Aggregate before filtering on the incident. A completed partition can then
    # prove zero matches without trusting an empty result set or a client row cap.
    query = f"""
        WITH inventory AS (
          SELECT * FROM `{view}`
          WHERE replay_cutoff = @cutoff AND customer_id = @customer
        ), candidates AS (
          SELECT keyword, match_type, ad_group, active, observed_search_terms,
                 impressions, clicks, CAST(qualified_leads AS FLOAT64) AS qualified_leads,
                 CAST(spend AS FLOAT64) AS spend,
                 ARRAY(
                   SELECT term FROM UNNEST(@terms) AS term
                   WHERE EXISTS (
                     SELECT 1
                     FROM UNNEST(ARRAY_CONCAT([keyword], IFNULL(observed_search_terms, ARRAY<STRING>[]))) AS phrase
                     WHERE STRPOS(
                       CONCAT(' ', TRIM(REGEXP_REPLACE(NORMALIZE_AND_CASEFOLD(phrase, NFKC), r'[^a-z0-9]+', ' ')), ' '),
                       CONCAT(' ', term, ' ')
                     ) > 0
                   )
                 ) AS matched_terms
          FROM inventory
        )
        SELECT TO_JSON_STRING(STRUCT(
          ARRAY(SELECT load_json FROM `{view}_loads`
                WHERE replay_cutoff = @cutoff AND customer_id = @customer LIMIT 2) AS loads,
          COUNT(*) AS total,
          COUNT(DISTINCT keyword_id) AS distinct_ids,
          MIN(load_id) AS first_load,
          MAX(load_id) AS last_load,
          COUNTIF(load_id IS NULL OR TRIM(keyword_id) = '' OR active IS NULL
                  OR keyword IS NULL OR TRIM(keyword) = '' OR ad_group IS NULL OR TRIM(ad_group) = ''
                  OR match_type IS NULL OR match_type NOT IN ('Exact','Phrase','Broad')
                  OR impressions IS NULL OR clicks IS NULL OR clicks < 0 OR impressions < clicks
                  OR qualified_leads IS NULL OR qualified_leads < 0 OR spend IS NULL OR spend < 0)
              AS invalid_rows,
          ARRAY(SELECT AS STRUCT * FROM candidates WHERE ARRAY_LENGTH(matched_terms) > 0
                ORDER BY ARRAY_LENGTH(matched_terms) DESC, impressions DESC, keyword, ad_group, match_type
                LIMIT 51) AS matches
        )) AS inventory_json
        FROM inventory
    """
    rows = query_bigquery(view, query, as_of, f"--parameter=terms:ARRAY<STRING>:{json.dumps(terms)}",
                          f"--parameter=customer:STRING:{customer}")
    if len(rows) != 1:
        raise ValueError("Inventory completion record missing.")
    return json.loads(rows[0]["inventory_json"])


def verified_inventory(view, as_of, terms, snapshot):
    data = bigquery_keyword_rows(view, as_of, terms, snapshot["customer_id"])
    if (not isinstance(data["loads"], list) or len(data["loads"]) != 1
            or data["distinct_ids"] != data["total"] or data["invalid_rows"] != 0):
        raise ValueError("Inventory has incomplete or duplicated rows.")
    load = json.loads(data["loads"][0])
    validate_load(load, as_of, snapshot["customer_id"], snapshot["conversion_id"], data["total"])
    if (data["first_load"] != load["load_id"] or data["last_load"] != load["load_id"]
            or load["load_id"] != snapshot["load_id"] or load.get("targeting_verified") is not True):
        raise ValueError("Check current targeting and reconcile both reporting loads.")
    checked = utc_time(load.get("targeting_checked_at"))
    if checked < utc_time(load["loaded_at"]) or not timedelta() <= utc_now() - checked <= timedelta(hours=1):
        raise ValueError("Refresh the enabled keyword and exclusions check.")
    rows = data["matches"]
    if not isinstance(rows, list) or len(rows) > min(51, data["total"]):
        raise ValueError("Invalid inventory match count.")
    for row in rows:
        if (not text(row["keyword"]) or not text(row["ad_group"]) or row["match_type"] not in MATCH_TYPES
                or type(row["active"]) is not bool or not terms_list(row["observed_search_terms"])
                or not terms_list(row["matched_terms"]) or not row["matched_terms"]
                or not set(row["matched_terms"]).issubset(terms)
                or not traffic([row["impressions"], row["clicks"], row["qualified_leads"], row["spend"]])):
            raise ValueError("Malformed inventory row.")
    return rows, load["loaded_at"], load["targeting_checked_at"]


def local_keyword_rows(snapshot, terms):
    matches = []
    for keyword in snapshot["keywords"]:
        queries = [keyword["query"]] if keyword.get("query") else []
        texts = [normalize_term(value) for value in [keyword["keyword"], *queries]]
        matched = [term for term in terms if any(contains_term(value, term) for value in texts)]
        if matched:
            impressions, clicks, leads, spend = map(sum, zip(*keyword["weekly"][4:]))
            matches.append({
                "keyword": keyword["keyword"], "match_type": keyword["match"], "ad_group": keyword["group"],
                "observed_search_terms": queries, "matched_terms": matched,
                "impressions": impressions, "clicks": clicks, "qualified_leads": leads, "spend": spend,
            })
    return sorted(matches, key=lambda row: (-len(row["matched_terms"]), -row["impressions"], row["keyword"]))


def keyword_pull(as_of, review, snapshot=None, view=None, snapshot_origin="file"):
    terms = account_search_terms(review)
    empty = {"terms": terms, "rows": [], "origin": None, "verified": False, "error": None}
    if not terms:
        return empty
    try:
        if view and snapshot and snapshot.get("sample") is False:
            rows, loaded_at, checked_at = verified_inventory(view, as_of, terms, snapshot)
            return {**empty, "rows": rows[:50], "truncated": len(rows) > 50, "loaded_at": loaded_at,
                    "origin": "bigquery", "targeting_checked_at": checked_at, "verified": len(rows) <= 50}
        if snapshot and not view:
            origin = "demo" if snapshot["sample"] else snapshot_origin
            return {**empty, "rows": local_keyword_rows(snapshot, terms), "origin": origin}
    except READ_ERRORS:
        reason = ("Check BigQuery inventory completeness, enabled targeting and refresh time." if view
                  else "Check the keyword fields in the local snapshot.")
        return {**empty, "error": reason}
    return {**empty, "error": "No verified account keyword inventory is configured for this review."}


def search_report(as_of, topic_id, snapshot=None, view=None, customer=None):
    try:
        if view:
            snapshot = bigquery_snapshot(view, as_of, topic_id, customer)
        if snapshot and snapshot["topic_id"] == topic_id and utc_time(snapshot["as_of"]) == utc_time(as_of):
            return validate_snapshot(snapshot), None
    except READ_ERRORS:
        return None, "Check the BigQuery performance snapshot." if view else "Check the local performance snapshot."
    return None, "No paid-search data is available for the review period."
