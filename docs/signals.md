# How Argus decides whether a story merits review

The local demo compares one enterprise incident with a consumer parcel scam. Growth reviews the evidence, audience, proposed terms and campaign. Saving a campaign still requires approval.

## Reproduce the decision offline

From the project root, run one of these commands with Python 3.9 or later.

| Command | What to look for |
|---|---|
| `python3 -B argus.py` | ARTEX reaches Build. The parcel scam goes to Skip. The terminal shows the complete paused campaign and asks for approval. |
| `python3 -B argus.py --scenario okta` | Okta creates different groups, keywords and ad copy. |
| `python3 -B argus.py --preview` | Removing the source report puts ARTEX on Watch and prevents export. |
| `python3 -B argus.py --signal-feed fixtures/sample_feed.json` | Argus calculates all eight days from dated synthetic reports. A wire copy and a report received after cutoff drop out. |
| `python3 -B -m unittest -v test_incident` | The offline tests cover coverage thresholds, article grounding, decision checks, source imports and terminal approval. |

Press Enter to decline. Typing `APPROVE` at the prompt saves the full campaign to `output/terminal/google-ads-editor.csv`. The terminal writes a separate file from the dashboard. The compatibility flag `--google-ads` selects the same full campaign. The optional `--single-ad` route reviews one ad and writes `output/terminal/campaign-draft.csv` after approval.

## What each input establishes

1. **Story and buyer.** [The advertiser brief](../fixtures/demo.json) names the offer, buyer and desired conversion. [The two incident profiles](../fixtures/incident_replays.json) link each case to a dated report, a short passage in its saved summary, approved buyer tasks and ad assets. The comparison is a synthetic consumer-only scenario. An explicit rule excludes it from the model and campaign assembly.
2. **Coverage.** The standard demo uses the same synthetic pattern for both stories. Ten ARTEX entries include a repeated identifier and a later item. Eight distinct reports fall in the day under review. The seven earlier counts have a median of two. The optional feed reader can instead calculate a separate history for the selected incident. Report counts measure attention. They do not establish search demand.
3. **Decision.** Six reports and at least three times the previous seven days’ median are required. Seven complete days with a median of zero use the six-report minimum, and no multiple is shown. Incomplete history keeps the incident on Watch. A missing or late primary report also prevents a campaign.
4. **Source support.** The default run reads a [saved assessment](../fixtures/mock_model.json). A proposed fit must cite the selected report, reproduce a passage in its stored summary, and match the reviewed buyer evidence for that case. The displayed fit explanation comes from the reviewed profile. The check establishes agreement with the supplied text. A reviewer still checks the original report and product claims.
5. **Keywords.** [Saved article excerpts](../fixtures/articles.json) supply incident names and task phrases. The same linked article must contain both an incident name and the phrase supporting each idea. At least one idea must trace to the primary cited report. The program combines approved search terms with these phrases. Additional ideas can come from a separately verified Planner response. Ambiguous buyer tasks stay out. Each exported group needs a selected keyword.

The primary sources are CrowdStrike’s [December 10 ARTEX report](https://www.crowdstrike.com/en-us/blog/new-details-vapor-panda-global-artex-campaign/), its [December 9 guidance](https://www.crowdstrike.com/en-us/blog/rise-of-artex-how-security-leaders-must-respond/) and [Okta’s November 3 incident report](https://sec.okta.com/articles/2023/11/unauthorized-access-oktas-support-case-management-system-root-cause/). The two ARTEX excerpts have the same publisher. The eight synthetic coverage entries are separate from these three public reports.

## Optional inputs and data boundaries

A local `--articles` file replaces the excerpt corpus for keyword research. It must use the array structure in [articles.json](../fixtures/articles.json). Supply an ID, topic ID, title, availability timestamp with a time zone, text, publication date if known and an HTTPS link for any source supporting a keyword. Use material you are permitted to process. Excerpts with repeated IDs or tracking-only URL variations count once. A new file cannot register a new buyer profile or change a saved primary report.

The terminal uses simulated decisions by default. Explicitly selecting `--model live` asks the signed-in Codex command-line client to assess the eligible enterprise case, sending the advertiser brief, incident title and saved evidence summary with its source metadata. The optional single-ad route also sends matched article phrases when generating an ad. Model failure leaves the decision on Watch. No paid-search metrics or raw feed reports are included in these prompts.

## Archived signal feed

Use `--signal-feed` with either `argus.py` or `dashboard.py`. Choose the matching demo incident. The file supplies a historical coverage check for one prepared incident and cutoff. The parcel comparison remains simulated. The [sample feed](../fixtures/sample_feed.json) uses reserved example websites, fictional headlines and a fixed fingerprint for a reproducible demo. Set `sample` to `false` on every external file. A changed file marked as the bundled sample is rejected.

| Input | Meaning |
|---|---|
| `topic_id`, `as_of` | The configured incident ID and midnight UTC cutoff. ARTEX uses December 11, 2026. Okta uses November 4, 2023. |
| `confirmed_by` | Identifier of the primary report available by that cutoff. |
| `complete_days` | The eight complete UTC dates, oldest first, ending immediately before cutoff. Each date is a YYYY-MM-DD string. Include a day with zero reports only when the source load succeeded. |
| `reports[].id`, `origin_id` | Stable record ID and original story ID shared across syndicated copies. |
| `publisher`, `url`, `headline` | Stable publisher identifier, public HTTPS URL and title containing an approved incident name or alias. |
| `published_at`, `available_at` | Publication and first collection timestamps with time zones. A record cannot be available before publication. |

Argus filters by incident and availability, then connects repeat IDs, original story IDs, normalized headlines and canonical URLs before counting. The earliest known publication determines the day. The current window includes its start and excludes the cutoff. Two publisher identifiers and two different website hostnames are required in that window. A publisher can own multiple websites, so a person still needs to verify independent reporting.

**Standalone external feeds stop at Watch**, even when the coverage threshold passes. The software has no authenticated feed collector, source ownership registry, scheduled refresh or external verification of complete days. It does not combine an uploaded report with simulated performance to create an ad. Before using this in production, establish those controls and evaluate false alerts against labeled incidents. The separately configured current incident route below also requires operator review, fresh buyer fit and verified account inputs.

## Separately reviewed current incident

The dashboard has an opt-in path for one current incident and its own account checks. The operator supplies a reviewed JSON file in a private directory outside the repository. This path has no parcel comparison, no saved decision, no simulated demand and no terminal export. A historical demo cannot be switched into a current campaign by changing the date.

**Which headlines count.** Across all eight days, a headline must include a complete incident phrase from the approved passage. Supply that phrase as a literal value in `aliases`. It must include a distinguishing word from the incident name and a [recognized event word](../connected_case.py), or a complete Common Vulnerabilities and Exposures (CVE) identifier listed in the incident name. For example, “Northwind incident” counts in a headline. “Northwind announces quarterly results” and “Bridge incident” each count as zero. Search aliases such as “Northwind” or “incident” cannot trigger the count. Punctuation and capitalization may vary. This exact phrase check can miss paraphrases, so review the included headlines and the omissions before acting.

**What the operator verifies.** Confirm the publishing organizations, coverage period, use rights, source links, approved claims and buyer tasks before signoff. Confirm that summaries contain no sensitive information. The analysis sends the approved brief and the eligible title and report summary, including its source metadata, to Codex. A passing assessment allows separate account and demand reads. See [the account contract](account.md) for credentials, providers, cost and reporting requirements.

| Field in the current incident file | Required value |
|---|---|
| `topic_id`, `as_of`, `sample` | A fresh lowercase topic identifier using letters, digits, underscores or hyphens, today's midnight UTC cutoff and the Boolean value false. |
| `advertiser` | Use the five fields in the [brief example](../fixtures/demo.json). The destinations and account checks support Artemis Security and qualified demo requests. Set `conversion_goal` to exactly `Qualified demo request`, `Qualified demo requests` or `Qualified demo requests from enterprise security teams.` Other goals, including newsletter signups, stop the review before any provider call. |
| `case.id`, `case.title` | The same topic ID and a public incident title. |
| `case.evidence` | A one-item array containing the reviewed primary report. Required text fields are `id`, `url`, `published_date`, `available_at`, `provenance`, `link_label` and `summary`. Include a short attributable passage copied from the report in the summary. |
| `articles` | A distinct linked corpus in the [article format](../fixtures/articles.json). Each article must share the topic ID and have an HTTPS URL, publication date and availability timestamp. Include the primary article with its matching date, URL and passage. Use publications from the eight days through cutoff. |
| `case.incident` | Supply `name`, `aliases`, `ad_groups`, `negatives` and `buyer_evidence`. The [profiles](../fixtures/incident_replays.json) illustrate the fields. Each distinct alias must share a word with its literal source wording. Confirm every literal in the articles and include at least one in the report summary. Include the approved passage as `buyer_evidence.phrase`, its report ID as `id` and a reviewed explanation as `reason`. |
| `case.incident.ad_groups` | Supply both `investigation` and `response`. Each needs a name, search intent, keyword alias, supported source phrase, term list, related phrase mapping, three approved headlines and one description. In the [configured buyer phrases](../article_terms.py), use identity or impact evidence for investigation and containment, response or session review for response. Both tasks may also use notification phrases as related evidence. |
| `feed` | Use the archived feed schema above for this topic and cutoff, set `sample` to false, and set `confirmed_by` to the primary report ID. Provide eight complete days. |
| `reviewer`, `approved`, `approved_at` | Reviewer identifier, explicit Boolean true and a signoff timestamp between today's cutoff and the start of the review. |
| `approved_sha256` | A fingerprint of every other input field calculated after review. Any changed input requires renewed review. |

The reviewer can compute the fingerprint locally from the project root after checking the contents. Set `CURRENT_CASE` to the private file path. The following command only prints the digest.

```sh
python3 -B -c 'import sys, pathlib, argus, connected_case as c; print(c.review_digest(argus.read_json(pathlib.Path(sys.argv[1]))))' "$CURRENT_CASE"
```

Record the reviewed fingerprint in `approved_sha256`. Check the completed file locally with the command below. It makes no external requests.

```sh
python3 -B -c 'import sys, pathlib, connected_case as c; c.load_case(pathlib.Path(sys.argv[1])); print("Current input checks passed")' "$CURRENT_CASE"
```

Start the dashboard only after configuring all [account inputs](account.md). The **Run review** action may incur provider charges. The operator's signoff covers the input. Saving a campaign still requires a separate human decision after evidence and ad review.

```sh
python3 -B dashboard.py --current-case "$CURRENT_CASE" \
  --bigquery-view "$PERFORMANCE_VIEW" --bigquery-keyword-view "$INVENTORY_VIEW" \
  --keyword-planner-customer "$ADS_CUSTOMER_ID" \
  --comparison-campaign-id "$COMPARISON_CAMPAIGN_ID" --google-trends
```

Open the printed local address. Use **argus** and the temporary password from the terminal. The [operations guide](operations.md) covers output isolation, backup and recovery.

**Limits.** A fingerprint detects changes relative to a reviewed record. It cannot establish the reviewer's identity, the authenticity of a report, or the independence of two newsrooms. Production use needs authenticated approvals and trusted collection. The [current case tests](../test_connected_case.py) generate fictional records and substitute local model responses. This is evidence of input handling only. Real accounts, fees, report quality and ad import need separate verification.
