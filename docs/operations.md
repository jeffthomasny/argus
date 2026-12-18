# Operating Argus

The default configuration is a private, single-computer demonstration. The [presentation](Argus.pdf) describes the proposed hosted service. Keep the local server on the loopback address. Python’s [HTTP server documentation](https://docs.python.org/3/library/http.server.html) recommends a separate production server.

## Code map

| Responsibility | Source |
|---|---|
| Count and qualify incidents | [argus.py](../argus.py), [signal_feed.py](../signal_feed.py), [connected_case.py](../connected_case.py) |
| Extract and group search ideas | [article_terms.py](../article_terms.py), [incident profiles](../fixtures/incident_replays.json) |
| Compare account data and demand | [search_evidence.py](../search_evidence.py), [keyword_planner.py](../keyword_planner.py) |
| Select keywords, validate ads and build entity rows | [google_ads.py](../google_ads.py), [search assets](../fixtures/search_campaign.json) |
| Present and review evidence | [dashboard.py](../dashboard.py), [page](../dashboard/index.html), [controls](../dashboard/app.js), [metrics](../dashboard/search-evidence.js), [styles](../dashboard/style.css) |
| Save and verify approved versions | [approvals.py](../approvals.py), [history_check.py](../history_check.py) |

## Files and approval

The browser gives each tab a separate review ID. Starting another run in the same tab supersedes its prior pending decision. Preview preserves it. Continuing from Evidence records that step. The server checks the selected terms, budget, dates and one-use approval against the frozen campaign. A tab ID separates reviews on one computer. It does not authenticate a person.

A pending review lasts up to an hour. Restarting the server expires pending reviews. Changes to account configuration, source inputs or example reports isolate previous approvals. Use one running server per output location.

Approval writes a private SQLite receipt and exact bytes before replacing the CSV. A restart or refresh finishes an interrupted delivery from the committed record. The last verified approval is available from **Saved export**. Each link points to its own approval. Superseded links cannot return a newer file. Decline and preview preserve the previous export.

The application compares the receipt, file contents and SHA-256 fingerprint on each read. This detects accidental changes. Anyone who controls both the app and its database also controls that history. Store the output in a private directory. The database retains previous approved versions even when the CSV is replaced. Do not publish or commit the output folder.

- **To rehearse separately**, run `python3 -B dashboard.py --port 8767 --output output/rehearsal/review.csv` and open the printed address.
- **If a CSV cannot be verified**, preserve that folder and start with a new, empty output location. Never relabel a previous export as approved.
- **After a failed save**, check disk access and refresh Saved export before trying again. Confirm the campaign, date and approval ID. If there is no verified file, start a fresh review.
- **If the server was stopped**, restart it using the same inputs and output location. Refresh the page. Pending reviews must be started again.
- **Before sharing files**, check the account, approval receipt and sample labels. The three-day window uses the computer’s date for sample data and UTC dates for a configured account. Regenerate the CSV when testing an import on a later date.

## Current reviews and data separation

An authorized operator can follow the [reviewed incident instructions](signals.md#separately-reviewed-current-incident) after preparing the [required account data](account.md). The private command opens only on this computer. Enter **argus** and the temporary password shown in the terminal. Avoid saving it in the browser, recording the terminal or forwarding the port. Stop the server to invalidate the password. This limits access to the local session. It cannot distinguish individual reviewers or enforce team roles.

Before choosing **Run review**, confirm that you can share the public report summary and brief with Codex. A fit enables BigQuery reads and sends proposed terms to Google Ads Keyword Planner. The US Trends feed is compared locally. Model and warehouse requests can incur charges. Check the account suffix, comparison campaign, daily limit and UTC period before approval.

The default output for a current review is `output/current/<UTC date>-<input fingerprint>/google-ads-editor.csv`. A different account, case or review date starts in a separate directory. Custom demo inputs go under `output/custom/`. A normal demo continues to use `output/approved/`. An explicit `--output` overrides these locations. Use a new private directory when changing configurations.

## Check and recover an approval

Stop the dashboard first. Run the first command to compare every receipt with its stored bytes and check the latest CSV. A nonzero exit signals a missing approval, a failed check or unfinished delivery. The summary reports approved, failed, held and declined reviews. It omits names and account data. Use the second command to create a backup or to recover the last committed approval in an unused directory.

```sh
python3 -B history_check.py output/approved/google-ads-editor.approvals.sqlite3
python3 -B history_check.py output/approved/google-ads-editor.approvals.sqlite3 --snapshot output/recovered
```

For a previous day’s account review, substitute the database path from the private output folder. The snapshot operation can complete an interrupted save from verified records even after the reporting date changes. It makes no external calls, preserves the source, expires unfinished reviews in the copy and refuses an existing destination. If it fails, keep the original and disregard the incomplete copy. Compare the restored fingerprint with your original approval receipt. A restored historical file remains historical. Run a new review for new campaign dates.

For the offline demo, reopen the recovered file using `python3 -B dashboard.py --output output/recovered/google-ads-editor.csv`. Store backups outside the repository in restricted storage. The local database retains earlier approved bytes until you retire that archive. Agree on retention and deletion with the account owner before using real data.

## Verification

From the repository root, run the standard-library tests with `python3 -B -m unittest discover -v`. They use temporary local directories and loopback ports. They exercise the demo, source rules, account response substitutes, budget choices, concurrent approval attempts, restart, interrupted delivery and the release file list. No account credentials are necessary.

With Node and Playwright already available, `node checks/browser.cjs` runs an optional browser check. Set `ARGUS_BROWSER_CHANNEL=chrome` to use installed Chrome. It blocks external page requests, checks the default review and a narrow layout, approves an isolated file, verifies a refreshed download, then declines the second campaign. It also checks a password-protected local review with a fictional current incident, substituted provider results, a daily limit and a refreshed download. Set `ARGUS_SCREENSHOT_DIR` to an existing empty folder only if you want fresh screenshots.

The proposed [GitHub Actions workflow](../.github/workflows/test.yml) runs the offline tests and checks the tracked file list. It uses read-only repository access. The browser run is separate. Before the first push, inspect the entire staged diff including binary assets, verify ownership and redistribution permissions, and run `python3 -B test_release.py --tracked` against the staged index. Repeat after changes. A name or pattern check cannot identify every confidential fact.

## Conditions for real operations

| Owner | Evidence required before enabling the next step |
|---|---|
| Growth and source reviewer | Approved sources, stable incident IDs, review of the underlying reports, historical false-positive and missed-opportunity rates, and a measured polling cadence |
| Data owner | Confirm both warehouse views and the load record with an authorized account. Reconcile account and conversion IDs, spend, counts, reporting dates and freshness. Retain explicit missing-data states. |
| Paid search owner | Verify Planner and Trends responses. Review form tracking and landing pages. In an unpublished Ads Editor import, verify one paused campaign, correct budget, language, physical geography, bids, dates, match types, exclusions, URLs, associations and no unexpected updates. Resolve import errors before a separate launch approval. |
| Service owner | Authenticate each user, enforce team and role boundaries, persist versioned approvals and private files across instances, test backups and restoration and monitor errors, stale data and failed exports. |
| Measurement owner | Define qualified requests and attribution windows. Reconcile sales records before reporting pipeline or revenue. Use a controlled comparison before claiming incremental results. |

No hosted service, continuous news poller, Supermetrics load, direct campaign posting or sales connector is included. The optional account preflight can check authorized readers independently of the historical scenarios. Keep that result separate from proof of a live end-to-end service.
