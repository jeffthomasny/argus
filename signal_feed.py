"""Measure an archived, labeled news feed. This module makes no network requests."""

from datetime import datetime, timedelta
import hashlib
import json
import statistics
from urllib.parse import urlsplit

from article_terms import canonical_story_url, contains_term, normalize_term

MIN_ITEMS = 6
MIN_MULTIPLE = 3
MIN_PUBLISHERS = 2
# Identify the reviewed synthetic input even if the local example gets replaced.
SAMPLE_DIGEST = "7cdac9091c2b5a193de0b9b2b63be6369627d89888b716e174f03e5411420020"


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Supply a timestamp including the time zone.")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("A timestamp must include a time zone.")
    return parsed


def coverage(history, items, *, source="simulated", error=None):
    """Missing history is different from seven complete days with no reports."""
    valid = (isinstance(history, list) and len(history) == 7
             and all(type(value) is int and 0 <= value <= 2 ** 31 - 1 for value in history))
    baseline = statistics.median(history) if valid else None
    if not valid:
        error = error or "Seven complete days of coverage are required. Check the source history."
    count = len(items)
    publishers = hosts = None
    if source != "simulated":
        publishers = len({row["publisher"] for row in items})
        hosts = len({urlsplit(canonical_story_url(row["url"])).hostname for row in items})
        if min(publishers, hosts) < MIN_PUBLISHERS:
            error = error or "Coverage needs at least two distinct publishers and two source websites."
    threshold = max(MIN_ITEMS, MIN_MULTIPLE * baseline) if valid else None
    return {
        "coverage_source": source, "coverage_error": error, "publisher_count": publishers, "host_count": hosts,
        "previous_daily_counts": history if valid else [], "median": baseline,
        "replay_coverage_items": items, "count": count,
        "multiple": count / baseline if baseline else None, "threshold": threshold,
        "spike": error is None and count >= threshold,
    }


def _records(reports, aliases, cutoff):
    """Retain the earliest publication of each story known by the cutoff."""
    if not isinstance(reports, list):
        raise ValueError("The feed needs a list of reports.")
    eligible = []
    for report in reports:
        fields = ("id", "origin_id", "publisher", "url", "headline", "published_at", "available_at")
        if not isinstance(report, dict) or any(not isinstance(report.get(key), str)
                                               or not report[key].strip() for key in fields):
            raise ValueError("Each report needs an ID, origin, publisher, URL, headline and timestamps.")
        published, seen = timestamp(report["published_at"]), timestamp(report["available_at"])
        if seen < published:
            raise ValueError("A report cannot be collected before publication.")
        headline = normalize_term(report["headline"])
        if published >= cutoff or seen > cutoff or not any(contains_term(headline, name) for name in aliases):
            continue
        eligible.append((published, seen, report["id"], report, headline))
    # Connect all matching identifiers before counting. A later wire copy may
    # connect two earlier entries that initially looked like distinct reports.
    eligible.sort(key=lambda row: row[:3])
    parents = list(range(len(eligible)))

    def root(index):
        while index != parents[index]:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    known = {}
    for index, (_, _, _, report, headline) in enumerate(eligible):
        keys = {("id", report["id"].strip()), ("origin", report["origin_id"].strip()),
                ("url", canonical_story_url(report["url"])), ("headline", headline)}
        for key in keys:
            existing = root(known.setdefault(key, index))
            current = root(index)
            parents[max(current, existing)] = min(current, existing)
    for index, (published, seen, _, report, _) in enumerate(eligible):
        if root(index) != index:
            continue
        publisher = normalize_term(report["publisher"])
        if not publisher:
            raise ValueError("Each publisher needs a stable source identifier.")
        yield published, {
            "id": report["id"], "origin_id": report["origin_id"], "publisher": publisher,
            "url": report["url"], "available_at": seen.isoformat(), "published_at": published.isoformat(),
        }


def measure_feed(feed, case, cutoff, *, headline_phrases=None):
    """Calculate one incident's own history, retaining only the latest day's links."""
    if not isinstance(feed, dict) or type(feed.get("sample")) is not bool:
        raise ValueError("The signal feed must declare sample as true or false.")
    if feed["sample"] and hashlib.sha256(json.dumps(feed, sort_keys=True).encode()).hexdigest() != SAMPLE_DIGEST:
        raise ValueError("Only the bundled example can be used as simulated coverage.")
    if feed.get("topic_id") != case["id"] or timestamp(feed.get("as_of")) != cutoff:
        raise ValueError("Choose the incident and UTC cutoff matching the signal feed.")
    if cutoff.time() != datetime.min.time() or cutoff.utcoffset() != timedelta(0):
        raise ValueError("Daily coverage requires a midnight UTC cutoff.")
    start = cutoff - timedelta(days=8)
    required_days = [(start + timedelta(days=i)).date().isoformat() for i in range(8)]
    complete = feed.get("complete_days") == required_days
    confirmation = feed.get("confirmed_by")
    verified = any(entry["id"] == confirmation and entry.get("url") for entry in case["evidence"])
    error = None
    if not verified:
        error = "Confirm the incident against a report available by the review date."
    if not complete:
        error = "The signal feed must cover eight complete UTC days, including the day under review."
    if headline_phrases is None:
        # Only the historical input adapter uses the demo's broader aliases.
        names = case["incident"]["aliases"]
        headline_phrases = {normalize_term(value) for value in (*names, *names.values())}
    counts = [0] * 7
    items = []
    for published, item in _records(feed.get("reports"), headline_phrases, cutoff):
        index = (published - start).days
        if index == 7:
            items.append(item)
        elif 0 <= index < 7:
            counts[index] += 1
    return coverage(counts if complete else [], items,
                    source="sample_feed" if feed["sample"] else "imported", error=error)
