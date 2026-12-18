# Argus

**Which cybersecurity stories deserve a paid search campaign?** Argus helps a growth team decide when to build, when to wait and when to pass. The reviewer sees the source report, the buyer, existing keyword coverage and proposed ads before approving one paused Google Search campaign.

[Read the nine-slide presentation](docs/Argus.pdf) · [See the evidence](docs/evidence.png) · [Inspect the campaign](docs/campaign.png) · [View the approval receipt](docs/approved.png)

![Argus flags ARTEX after eight sample reports, four times the typical daily count.](docs/queue.png)

## What to notice

The two stories receive equal attention in the example. ARTEX affects the company sign-in systems an enterprise security team investigates. The parcel scam concerns individual shoppers. The difference in buyer fit puts ARTEX in **Build** and the scam in **Skip**. Remove the ARTEX report and it moves to **Watch**.

The default demo runs locally with saved reports, simulated news counts, a saved buyer assessment and sample account results. The returns shown are for comparable sample keywords. The proposed campaign has no results. Argus cannot publish ads or spend money.

## Run the dashboard

Use Python 3.9 or later and a modern browser. The demo needs no account, API keys or package installation. Open a terminal in this folder and run the following command.

```sh
python3 -B dashboard.py
```

Open [Argus on this computer](http://127.0.0.1:8765). On Windows, use `py -3` in place of `python3`. If another app uses that port, add `--port 8767` and open the address printed in the terminal.

1. **Find the opportunity.** Leave **ARTEX** and **Use simulated results** selected. Click **Run demo**. Compare Build and Skip. The chart counts sample stories separately from the public evidence.
2. **Challenge the decision.** Click **Preview ARTEX without its source report**. The news count stays at eight. The missing evidence blocks a campaign. Click **Restore ARTEX review**.
3. **Inspect the evidence.** Check the source, intended buyer, reporting dates and comparable keyword results. Click **Review campaign**. Expand the budget, keyword selections, ad copy and exclusions.
4. **Make the decision.** Select **Approve and save CSV** or **Decline campaign**. Approval saves exactly one paused campaign. Refresh **Saved export** to retrieve the same file and receipt. Decline leaves any previous approved file intact.
5. **Try a different incident.** Go back to **Opportunities**, select **Okta support incident** and run again. Notice how the groups, keywords, messages and budget change.

| Default selection | ARTEX | Okta support incident |
|---|---:|---:|
| Proposed keywords | 15 | 12 |
| Selected keywords | 5 | 4 |
| Ad groups | 2 | 2 |
| Responsive search ads | 4 | 4 |
| Campaign exclusions | 5 | 5 |
| Daily budget in the three-day example | $33.33 | $40.00 |
| Approved campaigns per file | 1 paused | 1 paused |

The [ARTEX example](docs/campaign.png) separates investigation from containment. Clearing all selected keywords removes that group and its ads from the export. A file contains several rows because it also describes the location, keywords, ads, exclusions, sitelinks and callouts.

## What runs and what remains open

| Step | In this repository | Before live use |
|---|---|---|
| Monitor coverage | Two historical incidents, a consumer comparison and an import for a reviewed current incident with duplicate checks | Connect permitted sources, confirm independent reporting and measure false alerts |
| Assess relevance | Checks the report, quoted evidence and buyer task. A current review requires a fresh Codex assessment | Evaluate against additional incidents and human decisions |
| Check the account | Sample reports by default. The separate current review requires BigQuery, Keyword Planner and US Trends | Verify current account data, freshness and conversion tracking with authorized access |
| Build the campaign | Source-backed rules select eligible groups, terms, templates and landing pages | Review claims, import the file into Ads Editor without posting, and confirm targeting and tracking |
| Approve and save | Local SQLite history, a verified CSV, recovery checks and an upload preview | Add authenticated roles, shared storage and a separate launch decision |

The [presentation](docs/Argus.pdf) records the walkthrough as presented. Since then, the local app has gained persistent approval records and stricter evidence checks. Slide 9's hosted architecture remains a proposal.

**For a current incident**, an authorized operator can [supply a reviewed incident](docs/signals.md#separately-reviewed-current-incident) and [configure the account checks](docs/account.md). This path requires a separate startup command and a temporary local password. We tested the handoffs with simulated provider responses. The reviewed examples never use real account credentials to read performance. Continuous monitoring, hosted access and direct ad upload remain outside this build.

## Where to look

- [Evidence and incident decisions](docs/signals.md) covers the public sources, [buyer brief](fixtures/demo.json), [incident profiles](fixtures/incident_replays.json), coverage thresholds and command-line alternatives.
- [Account reporting and demand checks](docs/account.md) explains the data requirements, sample metrics, limitations and optional preflight.
- [Operation, testing and recovery](docs/operations.md) covers the one-file guarantee, review history and deployment prerequisites.

Use **Analyze with Codex** only if you want a fresh assessment of saved material. That selection sends the brief and eligible story evidence to the signed-in Codex client. It does not discover new stories. The default path stays offline unless you follow a public link.

The approved dashboard file is saved at `output/approved/google-ads-editor.csv`. The next approval replaces that file. Use **Control-C** in the terminal to stop the dashboard.
