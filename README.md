# Argus

Argus helps growth teams decide which cybersecurity stories warrant a Google Search campaign. The [Artemis brief](fixtures/demo.json) calls for qualified demo requests from enterprise security teams. In the demo, ARTEX and a parcel scam each get eight simulated reports. Only ARTEX qualifies.

[Read the nine-slide presentation](docs/Argus.pdf) · [See the evidence](docs/evidence.png) · [Inspect the campaign](docs/campaign.png) · [View the approval receipt](docs/approved.png)

![Argus flags ARTEX after eight sample reports, four times the typical daily count.](docs/queue.png)

## What to notice

CrowdStrike reported that attackers using ARTEX targeted enterprise identity systems. That gives security teams a reason to investigate suspicious sign-ins. Argus puts ARTEX in **Build**. A rule sends the parcel scam to **Skip** because it targets individual shoppers. Remove the CrowdStrike report and ARTEX moves to **Watch**.

The offline demo uses saved reports, simulated news counts, a saved buyer assessment and sample account data. The returns come from comparable sample keywords. The proposed campaign has no results.

Before approving a campaign, you can review the source, buyer, existing keyword coverage and proposed ads. Approval saves one paused campaign as a CSV. Argus can’t publish ads or spend your ad budget.

## Run the dashboard

Use Python 3.9 or later and a modern browser. The demo needs no account, API keys or package installation. Open a terminal in this folder and run the following command.

```sh
python3 -B dashboard.py
```

Open [Argus on this computer](http://127.0.0.1:8765). On Windows, use `py -3` in place of `python3`. If another app uses that port, add `--port 8767` and open the address printed in the terminal.

1. Leave **ARTEX** and **Use simulated results** selected. Click **Run demo**. Compare the buyer for the story in **Build** with the audience for the story in **Skip**.
2. Click **Preview ARTEX without its source report**. The news count stays at eight. The missing evidence blocks a campaign. Click **Restore ARTEX review**.
3. Check the source, intended buyer, dates and comparable keyword results. Click **Review campaign**. Expand the budget, keyword selections, ad copy and exclusions.
4. Select **Approve and save CSV** or **Decline campaign**. Approval saves exactly one paused campaign. After a refresh, open **Saved export** to retrieve the same file and receipt. Declining leaves any prior approval intact.
5. Return to **Opportunities**, select **Okta support incident** and click **Run demo**. Open **Review evidence and audience**, then **Review campaign**. Compare the ad groups, keywords, copy and budget with ARTEX.

| Default selection | ARTEX | Okta support incident |
|---|---:|---:|
| Proposed keywords | 15 | 12 |
| Selected keywords | 5 | 4 |
| Ad groups | 2 | 2 |
| Responsive search ads | 4 | 4 |
| Campaign exclusions | 5 | 5 |
| Daily budget in the three-day example | $33.33 | $40.00 |
| Approved campaigns per file | 1 paused | 1 paused |

The [ARTEX example](docs/campaign.png) separates investigation from containment. If you clear every keyword in one ad group, Argus leaves that group and its ads out of the export. Keep at least one keyword selected across the campaign. The CSV also includes rows for location, keywords, ads, exclusions, sitelinks and callouts.

## What runs and what remains open

| Step | In this repository | Before live use |
|---|---|---|
| Monitor coverage | Two historical incidents, a consumer comparison and an import for a reviewed current incident with duplicate checks | Connect permitted sources, confirm independent reporting and measure false alerts |
| Assess relevance | Checks the report, quoted evidence and buyer task. A current review requires a fresh Codex assessment | Evaluate against additional incidents and human decisions |
| Check the account | Sample reports by default. The separate current review requires BigQuery, Keyword Planner and US Trends | Verify current account data, freshness and conversion tracking with authorized access |
| Build the campaign | Source-backed rules select eligible groups, terms, templates and landing pages | Review claims, import the file into Ads Editor without posting, and confirm targeting and tracking |
| Approve and save | Local SQLite history, a verified CSV, recovery checks and an upload preview | Add authenticated roles, shared storage and a separate launch decision |

The [presentation](docs/Argus.pdf) records the walkthrough as presented. Since then, the local app has gained persistent approval records and stricter evidence checks. Slide 9's hosted architecture remains a proposal.

For a current incident, an authorized operator can [supply a reviewed incident](docs/signals.md#separately-reviewed-current-incident) and [configure the account checks](docs/account.md). This requires a separate startup command and a temporary local password. Codex and BigQuery requests can incur charges. Tests used simulated provider responses. The historical examples never use real account credentials to read performance. Continuous monitoring, hosted access and direct ad upload remain outside this build.

## Where to look

- [Evidence and incident decisions](docs/signals.md) covers the public sources, [buyer brief](fixtures/demo.json), [incident profiles](fixtures/incident_replays.json), coverage thresholds and command-line alternatives.
- [Account reporting and demand checks](docs/account.md) explains the data requirements, sample metrics, limitations and optional preflight.
- [Operation, testing and recovery](docs/operations.md) covers the one-file guarantee, review history and deployment prerequisites.

Use **Analyze with Codex** only if you want a fresh assessment of saved material. That selection sends the brief and eligible story evidence to the signed-in Codex client. It does not discover new stories. The default path stays offline unless you follow a public link.

The approved dashboard file is saved at `output/approved/google-ads-editor.csv`. The next approval replaces that file. Use **Control-C** in the terminal to stop the dashboard.
