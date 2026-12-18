"""Validate a dated operator-supplied incident before any optional external reads.

The local signoff is an operator attestation. Its digest detects changes to the
reviewed inputs. It cannot prove the person's identity or the publisher's claims.
"""

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import re

from argus import FIXTURES, _assess, available_evidence, read_json
from article_terms import (
    CONCEPTS, canonical_story_url, contains_term, mine_incident_keywords, normalize_term,
    review_article_terms, validate_articles,
)
from search_evidence import CONVERSION
from signal_feed import measure_feed, timestamp


TASK_CONCEPTS = {
    "investigation": {"identity", "impact"},
    "response": {"containment", "response", "session_review"},
}
APPROVED_GOALS = {CONVERSION, "Qualified demo requests", "Qualified demo requests from enterprise security teams."}
EVENT_TERMS = set("advisory attack breach campaign compromise disclosure exploit exploitation incident "
                  "intrusion leak malware outage ransomware takeover theft vulnerability".split())
GENERIC_TERMS = EVENT_TERMS | set("a an and at by case company cyber cybersecurity data enterprise for in "
                                  "infrastructure identity new of on report security support the to".split())


def _coverage_phrases(profile):
    """A search alias may be broad. Headline counts need the event itself."""
    passage = normalize_term(profile["buyer_evidence"]["phrase"])
    incident_name = normalize_term(profile["name"])
    distinctive = set(incident_name.split()) - GENERIC_TERMS
    phrases = set()
    for value in profile["aliases"].values():
        literal = normalize_term(value)
        if not contains_term(passage, literal):
            continue
        words = set(literal.split())
        named_cve = re.fullmatch(r"cve [0-9]{4} [0-9]{4,}", literal) and contains_term(incident_name, literal)
        if (words & EVENT_TERMS and words & distinctive) or named_cve:
            phrases.add(literal)
    if not phrases:
        raise ValueError("Include a specific incident phrase or CVE identifier in the reviewed passage and aliases.")
    return sorted(phrases)


def utc_now():
    return datetime.now(timezone.utc)


def review_digest(package):
    signed = {k: v for k, v in package.items() if k != "approved_sha256"}
    data = json.dumps(signed, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def _fields(record, fields, name):
    if not isinstance(record, dict) or set(record) != set(fields.split()) or not all(map(_text, record.values())):
        raise ValueError(f"Check the required text fields in the {name}.")


def _mapping(obj):
    return isinstance(obj, dict) and bool(obj) and all(_text(k) and _text(v) for k, v in obj.items())


def _terms(values):
    return isinstance(values, list) and bool(values) and all(map(_text, values))


def _validate_profile(profile, articles, evidence):
    if (not _text(profile.get("name")) or not _mapping(profile.get("aliases"))
            or not _mapping(profile.get("negatives")) or not isinstance(profile.get("ad_groups"), dict)
            or set(profile["ad_groups"]) != set(TASK_CONCEPTS)):
        raise ValueError("Supply reviewed aliases, exclusions and the investigation and response tasks.")
    buyer = profile["buyer_evidence"]
    _fields(buyer, "id phrase reason", "buyer evidence")
    phrase = buyer["phrase"]
    if (buyer["id"] != evidence["id"] or len(phrase) < 12 or phrase not in evidence["summary"]
            or not any(canonical_story_url(item["url"]) == canonical_story_url(evidence["url"])
                       and item["published_date"] == evidence["published_date"]
                       and phrase in item["text"] for item in articles)):
        raise ValueError("The approved passage must appear verbatim in the linked article and saved summary.")
    for task, group in profile["ad_groups"].items():
        if (not isinstance(group, dict)
                or not all(_text(group.get(k)) for k in ("name", "search_intent", "source_phrase",
                                                           "keyword_alias", "description"))
                or group["keyword_alias"] not in profile["aliases"] or not _terms(group.get("terms"))
                or not isinstance(group.get("related"), dict)
                or not all(_text(k) and _terms(v) for k, v in group["related"].items())
                or not _terms(group.get("headlines")) or len(group["headlines"]) != 3
                or any(len(headline) > 30 for headline in group["headlines"])
                or len(group["description"]) > 90):
            raise ValueError("Check each reviewed task, its alias, source phrase, search terms and ad assets.")
        supported = {phrase for concept in TASK_CONCEPTS[task] for phrase in CONCEPTS[concept][0]}
        if (group["source_phrase"] not in supported or group["source_phrase"] in group["related"]
                or not set(group["related"]) <= supported.union(CONCEPTS["notification"][0])):
            raise ValueError("Choose evidence specific to the buyer task. Check the source and related phrases.")
        for terms in [group["terms"], *group["related"].values()]:
            if not all(normalize_term(term) for term in terms):
                raise ValueError("Each proposed search term needs searchable text.")


def _validate(package):
    if (not isinstance(package, dict) or package.get("sample") is not False
            or package.get("approved") is not True or not _text(package.get("reviewer"))
            or package.get("approved_sha256") != review_digest(package)):
        raise ValueError("Review and approve the exact current inputs. Sample or changed inputs cannot proceed.")
    now = utc_now()
    cutoff = timestamp(package["as_of"])
    approved = timestamp(package["approved_at"])
    if (cutoff.utcoffset() != timedelta(0) or cutoff != now.replace(hour=0, minute=0, second=0, microsecond=0)
            or not cutoff <= approved <= now):
        raise ValueError("Use today’s midnight UTC cutoff and a signoff after that cutoff.")
    topic = package["topic_id"]
    case, feed = package["case"], package["feed"]
    if (not isinstance(topic, str) or not re.fullmatch(r"[a-z0-9_-]{1,80}", topic)
            or case["id"] != topic or not _text(case.get("title")) or topic in ("artex", "okta", "parcel")
            or feed.get("sample") is not False):
        raise ValueError("Provide a new incident ID, title and a matching non-sample report feed.")
    _fields(package["advertiser"], "name product buyer offer conversion_goal", "advertiser brief")
    if package["advertiser"]["name"] != "Artemis Security":
        raise ValueError("The approved landing pages are specific to Artemis Security.")
    if package["advertiser"]["conversion_goal"] not in APPROVED_GOALS:
        raise ValueError("The current review requires qualified demo requests as its conversion goal.")
    if not isinstance(case["evidence"], list) or len(case["evidence"]) != 1:
        raise ValueError("Supply one reviewed primary source.")
    report = case["evidence"][0]
    _fields(report, "id published_date available_at provenance link_label url summary", "primary report")
    if (normalize_term(report["provenance"]) == "synthetic scenario" or not available_evidence([report], cutoff)
            or report["id"] != feed.get("confirmed_by")):
        raise ValueError("Confirm the incident against a dated primary report available at the cutoff.")
    known = read_json(FIXTURES / "articles.json")
    demo_urls = {canonical_story_url(row["url"]) for row in known if row.get("url")}
    articles = validate_articles(package["articles"], timestamp)
    if not articles:
        raise ValueError("Supply reviewed, linked articles.")
    for item in [report, *articles]:
        published = date.fromisoformat(item["published_date"])
        available = timestamp(item["available_at"]).astimezone(timezone.utc)
        if (canonical_story_url(item["url"]) in demo_urls or not cutoff.date() - timedelta(days=8)
                <= published <= available.date() or available > cutoff
                or (item is not report and (item["topic_id"] != topic or item.get("scenario", topic) != topic))):
            raise ValueError("Use current, dated sources for this incident. Do not relabel demo material.")
    profile = case["incident"]
    _validate_profile(profile, articles, report)
    # Search aliases must be grounded even if they are too broad for coverage.
    aliases = profile["aliases"]
    if (len({normalize_term(alias) for alias in aliases}) != len(aliases)
            or any(set(normalize_term(alias).split()).isdisjoint(normalize_term(literal).split())
                   for alias, literal in aliases.items())
            or not any(contains_term(normalize_term(report["summary"]), normalize_term(literal))
                       for literal in aliases.values())):
        raise ValueError("Name the incident in the report and match each distinct alias to its source wording.")
    prepared = {"id": topic, "title": case["title"], "scenario": topic, "evidence": [report],
                "incident": profile, "coverage_source": "imported", "reviewer": package["reviewer"],
                "approved_at": package["approved_at"], "approved_sha256": package["approved_sha256"]}
    terms = review_article_terms(prepared, cutoff, articles, timestamp)
    candidates = mine_incident_keywords(profile, terms)
    if (terms["sources_reviewed"] != len(articles)
            or len(terms["incident_aliases"]) != len(aliases)
            or {item["group"] for item in candidates} != set(TASK_CONCEPTS)
            or not any(canonical_story_url(source["url"]) == canonical_story_url(report["url"])
                       for item in candidates for source in item["evidence"]["sources"])):
        raise ValueError("Supply distinct linked sources that name this incident and support both buyer tasks.")
    prepared["coverage_phrases"] = _coverage_phrases(profile)
    measured = measure_feed(feed, prepared, cutoff, headline_phrases=prepared["coverage_phrases"])
    if not measured["previous_daily_counts"]:
        raise ValueError("Supply eight complete UTC days for the reviewed incident.")
    prepared["feed_measurement"] = measured
    return {"as_of": package["as_of"], "advertiser": package["advertiser"], "cases": [prepared]}, profile["name"]


def case_summary(package):
    """Revalidate the signoff and UTC day each time the configured case is opened."""
    try:
        return _validate(deepcopy(package))
    except (KeyError, TypeError, AttributeError, OverflowError) as error:
        raise ValueError("A current incident field is incomplete or invalid. Check the input guide.") from error


def load_case(path):
    package = read_json(path)
    case_summary(package)
    return package


def evaluate_case(package, model, preview=False):
    if model != "live":
        raise ValueError("Current incidents require a fresh buyer assessment. Simulated decisions cannot be used.")
    demo, name = case_summary(package)
    return _assess(demo, name, package["topic_id"], package["articles"], model, preview, reviewed_current=True)
