# Account data and demand checks

**For the demo, leave every account setting off.** Argus uses labeled examples and saves one paused campaign after approval. The historical ARTEX and Okta cases cannot trigger external reporting requests. A local snapshot marked `sample: false` is for inspection only. An imported feed alone cannot qualify for account checks.

## What works today

- The dashboard reconciles the supplied sample account data, shows direct keyword or search matches separately from comparable keyword totals and labels unavailable returns.
- The read-only command below tests a current Google Ads comparison campaign independently of the historical examples. It checks BigQuery performance, account-wide inventory, Google Keyword Planner and US Google Trends. It prints a compact result without generating a campaign, exporting a file, sending a model request or changing the account.
- The automated tests substitute warehouse rows, Planner responses and Trends feeds. Run `python3 -B -m unittest -v test_account test_campaign` without credentials. A successful offline test establishes how Argus handles those inputs. Live permissions, upstream data quality and the actual warehouse queries still need verification.

## Before checking a real account

Arrange Google Ads reporting through Supermetrics into BigQuery. Build and reconcile the views below. Publish a completion record only after validating all expected source rows and refreshing enabled targeting and exclusions. Argus reads that record. It cannot confirm upstream accuracy by itself. Supermetrics setup, synchronization and the direct Ads targeting check are external work.

Use an authorized environment with the `bq` command, query permission and read access to only the required views. Each query has a one-billion-byte scan ceiling. Real queries can incur costs. Configure the project for [Keyword Planner access](https://developers.google.com/google-ads/api/docs/api-policy/access-levels) through an eligible Google Ads API project. Keep access tokens and account extracts outside the repository.

| Environment variable | Required value |
|---|---|
| `GOOGLE_ADS_ACCESS_TOKEN` | Authorized short-lived OAuth access token for the intended customer. |
| `GOOGLE_ADS_LOGIN_CUSTOMER_ID` | Ten-digit manager ID when the account uses one. |
| `ARGUS_CONVERSION_ID` | Numeric ID of the approved qualified demo conversion. |
| `ARGUS_DAILY_LIMIT_USD` | Approved ceiling for the average daily budget field in the paused file. Account-level spending controls still require separate setup. |

## Run the read-only check

Supply today's midnight in UTC as the exclusive reporting cutoff. Use one real comparison campaign from the performance view, its lowercase topic identifier, a public incident name and a candidate phrase containing that name. The command sends the identifiers and search aliases to BigQuery, the candidate to Google Ads and a US feed request to Google Trends. Only use authorized, non-sensitive inputs.

```sh
python3 -B google_ads.py --preflight \
  --as-of "$CUTOFF_UTC" --customer "$ADS_CUSTOMER_ID" \
  --campaign-id "$COMPARISON_CAMPAIGN_ID" --topic "$TOPIC_ID" \
  --alias "$INCIDENT_NAME" --keyword "$CANDIDATE_TERM" \
  --performance-view "$PERFORMANCE_VIEW" --inventory-view "$INVENTORY_VIEW"
```

A `pass` result means all four reads completed and the required data checks passed. The counts show comparable keywords, matching inventory rows, enabled matches, Planner ideas and matching trends. Zero matches are valid when inventory completeness is proven. A pass does not establish incremental demand, approve a campaign or certify tracking. A `hold` result contains a reason and returns exit code 1. Correct the underlying issue before retrying. Leave actual account integration testing separate from the reviewer demo.

## Reporting contract

Use one US customer, USD, UTC and the exact conversion label `Qualified demo request`. Use ISO timestamps with explicit UTC offsets inside JSON. Counts refer to days ending immediately before `as_of`. Keep observed searches separate from keyword metrics to avoid multiplying cost and conversions.

**Performance view.** Provide `replay_cutoff TIMESTAMP`, `customer_id STRING`, `topic_id STRING` and `snapshot_json STRING`. Return exactly one snapshot for that customer, topic and cutoff. Start with the [sample shape](../fixtures/search_evidence.json), replace all simulated values, remove `sample_interest`, set `sample` to false, identify `campaign_id` as the numeric comparison campaign ID stored as a string and include the shared metadata below.

Include eight weekly arrays per comparable keyword, oldest first. Each array contains impressions, clicks, qualified requests and ad spend in dollars. Keep the ad group label unique across campaigns. Use Exact, Phrase or Broad match. If providing return on investment, reconcile attributed revenue and other costs for the four latest weeks across keyword, weekly and report totals. Leave missing financial data unavailable.

**Inventory view.** Provide the following columns for each account keyword and cutoff. Scope the inventory to eligible US English Search traffic and keep historical records distinguishable from currently enabled targeting.

| Columns | BigQuery type |
|---|---|
| `replay_cutoff` | TIMESTAMP |
| `customer_id`, `load_id`, `keyword_id`, `keyword`, `match_type`, `ad_group` | STRING |
| `active` | BOOL |
| `observed_search_terms` | ARRAY&lt;STRING&gt; |
| `impressions`, `clicks` | INT64 |
| `qualified_leads` | FLOAT64 |
| `spend` | NUMERIC |

Use a unique `keyword_id` per row, such as the complete criterion resource name. Aggregate metrics over 28 complete days. Set `active` only when the campaign, ad group and keyword are enabled and eligible. A historical query alone cannot prove current coverage.

**Inventory completion view.** Append `_loads` to the inventory view name. Provide `replay_cutoff TIMESTAMP`, `customer_id STRING` and `load_json STRING`. Exactly one load record must exist for the customer and cutoff. In addition to the metadata below, record `targeting_verified: true` and `targeting_checked_at` only after an upstream check of current targeting and exclusions. This check must follow the inventory load and be less than or equal to one hour old.

**Shared metadata.** Include these fields in the performance snapshot and inventory completion record.

| Fields | Meaning |
|---|---|
| `as_of`, `loaded_at` | Current UTC midnight and the successful load time between that cutoff and now. |
| `load_id` | One nonempty identifier shared by both views, the completion record and every inventory row. |
| `customer_id`, `conversion_id` | Numeric identifiers stored as strings. Both must match the requested account and approved conversion. |
| `country`, `currency`, `time_zone` | US, USD, UTC. |
| `row_count` | Positive integer equal to the comparable keyword count in the snapshot or the complete inventory count in the load record. |
| `complete`, `tracking_verified`, `sample` | Boolean true, true and false, respectively. Verify conversion tracking upstream before marking it confirmed. |

## Rules before a connected campaign can be considered

The connected dashboard requires `--current-case`, `--bigquery-view`, `--bigquery-keyword-view`, `--keyword-planner-customer`, `--comparison-campaign-id` and `--google-trends` together. Use a separately reviewed incident package for today. The coverage and buyer checks must pass before account reads begin. The packaged examples remain disconnected.

Provide the ten-digit Google Ads customer ID and the related campaign's 1–19 digit numeric ID without separators or a leading zero on the campaign ID. Argus checks the performance snapshot against both IDs before asking for keyword demand and checks the IDs again at approval. The comparison campaign supplies historical results. It remains unchanged. Approval saves a separate paused campaign locally.

Missing or stale data, a partial load, more than 50 matching rows, unverified targeting and failed demand checks keep the incident on Watch. Successful checks still require buyer relevance. For connected data, an enabled keyword match suggests Reuse. Historical activity alone stays on Watch. A new term needs both positive Planner history and an exact match to a recent US trend title for automatic inclusion. Other supported terms can require manual selection as a Test. A trend title is directional evidence and cannot establish search volume.

Missing comparable requests, spend or conversion tracking blocks budget suggestions and export. The pilot spreads one target cost over three UTC calendar days within the configured daily ceiling. One to fourteen qualified requests use a manual cost-per-click estimate. Argus rounds the lower of the observed click cost and target-based estimate down to cents and holds bids below one cent. Fifteen or more requests use Maximize conversions. These are planning assumptions. Validate bidding, current targeting, claim accuracy, landing pages and conversion tracking in an unpublished review before any separate activation decision.
