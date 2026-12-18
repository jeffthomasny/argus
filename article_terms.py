"""Find buyer-relevant language in timestamped article text for Search review."""

import re
from datetime import date
from unicodedata import normalize
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


# These are marketing concepts. Only a phrase found in the source text counts as evidence.
CONCEPTS = {
    "identity": (("identity infrastructure", "identity security", "account recovery"),
                 ("enterprise identity", "identity incident", "identity security", "compromised accounts", "account takeover")),
    "containment": (("identity containment",), ("identity containment", "account containment", "compromised accounts")),
    "response": (("incident response", "response workflows"),
                 ("incident response", "incident triage", "incident handoff", "incident escalation", "soc escalation", "mdr escalation")),
    "impact": (("impacted by the security incident",), ()),
    "notification": (("registered security contacts",), ()),
    "session_review": (("session tokens",), ()),
    "consumer": (("delivery notices", "personal payment details"), ("parcel tracking", "delivery scam", "text message scam")),
}


def normalize_term(value):
    return re.sub(r"[^a-z0-9]+", " ", normalize("NFKC", value).casefold()).strip()


def contains_term(text, phrase):
    return f" {phrase} " in f" {text} "


def canonical_story_url(value):
    """Compare article links without mistaking tracking parameters for new stories."""
    if not isinstance(value, str) or any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise ValueError("Supply a public HTTPS article URL.")
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.port not in (None, 443) or "\\" in value):
        raise ValueError("Supply a public HTTPS article URL without account details.")
    query = sorted((k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                   if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "fbclid"})
    return urlunsplit(("https", url.hostname.removeprefix("www."), url.path.rstrip("/"),
                       urlencode(query), ""))


def validate_articles(articles, parse_time):
    if not isinstance(articles, list):
        raise ValueError("Article corpus must be a list.")
    for article in articles:
        if not isinstance(article, dict):
            raise ValueError("Each article must be a record.")
        for field in ("id", "topic_id", "title", "available_at", "text"):
            if not isinstance(article.get(field), str) or not article[field].strip():
                raise ValueError(f"Missing article {field}.")
        available = parse_time(article["available_at"])
        if available.utcoffset() is None:
            raise ValueError("Article availability requires a timezone.")
        if "published_date" in article:
            if (not isinstance(article["published_date"], str)
                    or date.fromisoformat(article["published_date"]) > available.date()):
                raise ValueError("Check publication and availability dates.")
        if "url" in article:
            canonical_story_url(article["url"])
        if "full_text" in article and not isinstance(article["full_text"], bool):
            raise ValueError("Mark full_text as true or false.")
    return articles


def review_article_terms(case, cutoff, articles, parse_time, preview=False):
    sources = {}
    seen_ids = set()
    if not (preview and case.get("incident")):
        for article in sorted(articles, key=lambda row: parse_time(row["available_at"])):
            if (article["topic_id"] != case["id"] or article.get("scenario", case["scenario"]) != case["scenario"]
                    or parse_time(article["available_at"]) > cutoff):
                continue
            if article.get("published_date") and date.fromisoformat(article["published_date"]) > cutoff.date():
                continue
            url = article.get("url")
            key = canonical_story_url(url) if url else article["id"]
            if article["id"] in seen_ids or key in sources:
                continue
            seen_ids.add(article["id"])
            sources[key] = article

    terms = {}
    aliases = {}
    alias_sources = case.get("incident", {}).get("aliases", {})
    for article in sources.values():
        text = normalize_term(article["text"])
        source = {key: article[key] for key in ("id", "title", "url", "published_date") if key in article}
        for alias, literal in alias_sources.items():
            if contains_term(text, normalize_term(literal)):
                aliases.setdefault(alias, {"alias": alias, "literal": literal, "sources": []})["sources"].append(source)
        for concept, (phrases, _) in CONCEPTS.items():
            for phrase in phrases:
                if contains_term(text, phrase):
                    terms.setdefault((concept, phrase), []).append(source)
    ranked_terms = sorted(terms.items(), key=lambda item: (-len(item[1]), item[0]))
    return {
        "sources_reviewed": len(sources),
        "excerpts_only": not any(row.get("full_text") for row in sources.values()),
        "incident_aliases": list(aliases.values()),
        "terms": [{"concept": concept, "phrase": phrase, "sources": matches}
                  for (concept, phrase), matches in ranked_terms],
    }


def account_search_terms(review):
    if review.get("incident_aliases"):
        return [normalize_term(entry["alias"]) for entry in review["incident_aliases"]]
    terms = []
    for entry in review["terms"]:
        terms.extend((entry["phrase"], *CONCEPTS[entry["concept"]][1]))
    return list(dict.fromkeys(terms))


def keyword_candidate(purpose, group, title, term, keyword, origin):
    # Narrow incident queries can use phrase match. Ambiguous or longer terms
    # need the tighter intent constraint of exact match.
    suffix = keyword.removeprefix(normalize_term(title["alias"]) + " ")
    phrase = suffix in {"threat detection", "security monitoring", "response automation",
                        "incident investigation", "session containment", "incident escalation workflow"}
    return {
        "keyword": keyword,
        "match": "Phrase" if phrase else "Exact",
        "group": purpose,
        "ad_group": group["name"],
        "intent": group["search_intent"],
        "alias": title["alias"],
        "identity": title,
        "evidence": term,
        "origin": origin,
    }


def mine_incident_keywords(incident, review):
    aliases = {entry["alias"]: entry for entry in review["incident_aliases"]}
    terms = {entry["phrase"]: entry for entry in review["terms"]}
    candidates = {}
    for purpose, group in incident["ad_groups"].items():
        title = aliases.get(group["keyword_alias"])
        if not title:
            continue
        # The same article must connect each task phrase and the incident name.
        # A generic story with the same topic tag cannot supply an unrelated task.
        identity_ids = {row["id"] for row in title["sources"] if row.get("url")}
        grounded = {
            phrase: [row for row in term["sources"] if row["id"] in identity_ids]
            for phrase, term in terms.items()
        }
        if not grounded.get(group["source_phrase"]):
            continue
        for phrase, suffixes in {group["source_phrase"]: group["terms"], **group["related"]}.items():
            if not grounded.get(phrase):
                continue
            identity = {**title, "sources": grounded[phrase]}
            evidence = {**terms[phrase], "sources": grounded[phrase]}
            for suffix in suffixes:
                keyword = normalize_term(f"{title['alias']} {suffix}")
                candidates.setdefault(keyword, keyword_candidate(
                    purpose, group, identity, evidence, keyword, "Article-based idea"))
    return list(candidates.values())


def expand_keywords(candidates, ideas):
    """Route new Planner ideas only to an unambiguous, already supported task."""
    by_keyword = {item["keyword"]: item for item in candidates}
    signals = {
        "investigation": {"detection", "detect", "investigation", "investigate", "monitoring", "exposure"},
        "response": {"response", "containment", "revocation", "remediation", "escalation"},
    }
    allowed = set().union(*signals.values()) | {
        "security", "software", "platform", "incident", "tools", "tool", "automation",
        "enterprise", "identity", "session", "account", "threat", "attack", "alerts", "for",
    }
    for idea in ideas:
        if not idea["terms"]:
            continue
        keyword = normalize_term(idea["terms"][0])
        if not keyword or keyword in by_keyword or len(keyword) > 80 or len(keyword.split()) > 10:
            continue
        matches = {}
        for item in candidates:
            alias = normalize_term(item["alias"])
            if not contains_term(keyword, alias):
                continue
            words = set(keyword.replace(alias, " ").split())
            purpose = item["group"]
            intents = {task for task, stems in signals.items() if words & stems}
            if words <= allowed and intents == {purpose}:
                matches.setdefault(purpose, item)
        if len(matches) == 1:
            source = next(iter(matches.values()))
            by_keyword[keyword] = {**source, "keyword": keyword, "match": "Exact", "origin": "Keyword Planner"}
    return list(by_keyword.values())
