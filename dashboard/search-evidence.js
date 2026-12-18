const searchNumber = new Intl.NumberFormat("en-US", {maximumFractionDigits: 2});
const searchPercent = new Intl.NumberFormat("en-US", {style: "percent", maximumFractionDigits: 1});
const searchChange = new Intl.NumberFormat("en-US", {style: "percent", maximumFractionDigits: 1, signDisplay: "exceptZero"});
const searchDate = new Intl.DateTimeFormat("en-US", {month: "short", day: "numeric", timeZone: "UTC"});
const searchPeriod = new Intl.DateTimeFormat("en-US", {month: "short", day: "numeric", year: "numeric", timeZone: "UTC"});
const searchDay = 86_400_000;
const performanceColumns = ["Impressions", "Clicks", "Qualified leads", "Ad spend", "Cost per qualified lead", "ROI"];
let reportedRequest = null;
let loadingRequest = null;

async function loadSearchEvidence(context, frozen) {
  if (frozen) {
    loadingRequest = reportedRequest = null;
    renderSearchEvidence(frozen.search, frozen.error, frozen.origin, frozen.keyword_pull, frozen.mining);
    return;
  }
  const request = "/search-evidence?" + new URLSearchParams(context);
  if (request === reportedRequest || request === loadingRequest) return;
  loadingRequest = request;
  reportedRequest = null;
  renderSearchEvidence(null, "Loading paid-search evidence…");
  try {
    const response = await fetch(request);
    if (!response.ok) throw new Error("Paid-search evidence is unavailable.");
    const {search, error, origin, keyword_pull: pull, mining} = await response.json();
    if (loadingRequest !== request) return;
    if (search || pull?.origin) reportedRequest = request;
    renderSearchEvidence(search, error, origin, pull, mining);
  } catch {
    if (loadingRequest === request) renderSearchEvidence(null, "Paid-search evidence is unavailable.");
  } finally {
    if (loadingRequest === request) loadingRequest = null;
  }
}

function totalSearchStats(rows) {
  return rows.reduce((total, row) => total.map((value, index) => value + row[index]), [0, 0, 0, 0]);
}

function searchRatio(numerator, denominator, format) {
  return numerator != null && denominator > 0 ? format(numerator / denominator) : "—";
}

function searchROI(revenue, spend, otherCosts, unavailable = "—") {
  if (revenue == null || otherCosts == null || spend + otherCosts <= 0) return unavailable;
  const totalCost = spend + otherCosts;
  return searchPercent.format((revenue - totalCost) / totalCost);
}

function performanceCells([impressions, clicks, leads, spend], money, revenue, otherCosts) {
  return [
    searchNumber.format(impressions), searchNumber.format(clicks), searchNumber.format(leads), money(spend),
    searchRatio(spend, leads, money), searchROI(revenue, spend, otherCosts, "Unavailable"),
  ].map((value) => node("td", value));
}

function sumSearchFinancials(rows) {
  if (!rows?.length || !rows.every(Boolean)) return [];
  return rows.reduce(([revenue, costs], [value, cost]) => [revenue + value, costs + cost], [0, 0]);
}

function searchKeywordTable(search, money) {
  const panel = node("div", undefined, "search-panel");
  const wrapper = node("div", undefined, "search-table-scroll");
  wrapper.tabIndex = 0;
  wrapper.setAttribute("role", "region");
  wrapper.setAttribute("aria-label", "Keyword overlap table");
  const table = node("table", undefined, "search-table");
  const header = table.createTHead().insertRow();
  for (const column of ["Existing keyword", "Keyword match type", "Campaign / ad group", "Observed search term", ...performanceColumns]) {
    const cell = node("th", column);
    cell.scope = "col";
    header.append(cell);
  }
  const body = table.createTBody();
  for (const keyword of search.keywords) {
    const totals = totalSearchStats(keyword.weekly.slice(4));
    const [weeklyRevenue, weeklyCosts] = sumSearchFinancials(keyword.weekly_financials);
    const row = body.insertRow();
    const name = node("th", keyword.keyword);
    name.scope = "row";
    row.append(name, node("td", keyword.match), node("td", keyword.group),
      node("td", keyword.query || "No term reported"),
      ...performanceCells(totals, money, keyword.attributed_revenue ?? weeklyRevenue, keyword.other_costs ?? weeklyCosts));
  }
  panel.append(node("h3", "Existing keyword coverage"),
    node("p", "Match type shows how each keyword is set up in Google Ads. The observed search term is what someone typed when the ad was shown.", "search-note"));
  if (search.keywords.length) {
    wrapper.append(table);
    const hint = node("p", "Scroll the table to see all columns.", "search-table-hint search-note");
    hint.id = "keyword-table-hint";
    wrapper.setAttribute("aria-describedby", hint.id);
    panel.append(hint, wrapper);
    panel.append(node("p", "Keyword ROI uses the revenue and costs attributed to that keyword for the activity period. Unavailable means there is too little data to calculate it.", "search-note"));
  } else {
    panel.append(node("p", "No matching keyword rows in this snapshot.", "search-note"));
  }
  if (search.unmatched_terms?.length) {
    panel.append(node("p", "No match observed for " + search.unmatched_terms.join(", ") +
      ". Low-volume searches may be missing from search-term reports.", "search-note"));
  }
  return panel;
}

function searchTrafficChart(title, history, cutoff, metric, current, previous) {
  const figure = node("figure", undefined, "search-panel search-trend");
  const top = Math.max(...history, 2);
  const magnitude = 10 ** Math.max(0, Math.floor(Math.log10(top)) - 1);
  const ceiling = Math.ceil(top / (2 * magnitude)) * 2 * magnitude;
  const total = node("p", searchNumber.format(current[metric]), "search-value");
  const change = previous[metric] ? searchChange.format(current[metric] / previous[metric] - 1) + " vs prior 28 days"
    : "Prior 28 days: " + searchNumber.format(previous[metric]);
  const chart = node("div", undefined, "search-trend-plot");
  const scale = node("div", undefined, "search-trend-scale");
  scale.setAttribute("aria-hidden", "true");
  scale.append(...[ceiling, ceiling / 2, 0].map((tick) => node("span", searchNumber.format(tick))));
  const bars = node("div", undefined, "search-trend-bars");
  const dates = node("div", undefined, "search-trend-dates");
  const descriptions = [];
  history.forEach((value, index) => {
    const end = cutoff - (1 + (history.length - index - 1) * 7) * searchDay;
    const date = searchDate.format(end);
    const bar = node("div", undefined, "search-trend-bar");
    bar.style.height = 100 * value / ceiling + "%";
    bar.title = "Week ending " + date + ": " + searchNumber.format(value);
    bars.append(bar);
    dates.append(node("span", date));
    descriptions.push(bar.title);
  });
  chart.setAttribute("role", "img");
  chart.setAttribute("aria-label", title + ". " + descriptions.join(". "));
  chart.append(scale, bars, dates);
  figure.append(node("figcaption", title), total, node("p", change, "search-note"), chart,
    node("p", "Week ending (UTC)", "search-note"));
  return figure;
}

function weeklySearchTable(weeks, cutoff, keywords, money) {
  const details = node("details", undefined, "search-weekly");
  const wrapper = node("div", undefined, "search-table-scroll");
  wrapper.tabIndex = 0;
  wrapper.setAttribute("role", "region");
  wrapper.setAttribute("aria-label", "Weekly performance table");
  const table = node("table", undefined, "search-weekly-table");
  const header = table.createTHead().insertRow();
  for (const label of ["Week ending (UTC)", ...performanceColumns]) {
    const cell = node("th", label);
    cell.scope = "col";
    header.append(cell);
  }
  const body = table.createTBody();
  weeks.forEach((totals, index) => {
    const end = cutoff - (1 + (weeks.length - index - 1) * 7) * searchDay;
    const date = node("th", searchDate.format(end));
    date.scope = "row";
    const [revenue, otherCosts] = sumSearchFinancials(keywords.map((keyword) => keyword.weekly_financials?.[index]));
    body.insertRow().append(date, ...performanceCells(totals, money, revenue, otherCosts));
  });
  wrapper.append(table);
  details.append(node("summary", "View weekly performance"),
    node("p", "Weekly ROI is available when revenue and other costs are attributed to that week for all matched keywords.", "search-note"),
    wrapper);
  return details;
}

function searchCostChart(search, money) {
  const panel = node("div", undefined, "search-panel search-cost");
  const groups = new Map();
  for (const keyword of search.keywords) {
    const totals = groups.get(keyword.group) || [0, 0, 0, 0];
    groups.set(keyword.group, totalSearchStats([totals, ...keyword.weekly.slice(4)]));
  }
  const rows = [...groups].map(([group, [, , leads, spend]]) => ({group, leads, spend, cpl: leads ? spend / leads : null}));
  const target = search.target_cpl || null;
  const ceiling = Math.ceil(Math.max(1, target || 0, ...rows.map(({cpl}) => cpl || 0)) / 25) * 25;
  panel.append(node("h3", "Cost per qualified lead by ad group"),
    node("p", target ? "Target " + money(target) + " (dashed line) · scale " + money(0) + "–" + money(ceiling)
      : "Scale " + money(0) + "–" + money(ceiling), "search-note"));
  if (!rows.length) panel.append(node("p", "No ad group results in this snapshot.", "search-note"));
  for (const {group, leads, spend, cpl} of rows) {
    const row = node("div", undefined, "search-cost-row");
    const labels = node("div", undefined, "search-cost-labels");
    labels.append(node("strong", group), node("span",
      (cpl == null ? "No qualified leads" : money(cpl) + " per lead") + " · " +
      searchNumber.format(leads) + " leads · " + money(spend) + " spend"));
    row.append(labels);
    if (cpl != null) {
      const track = node("div", undefined, "search-cost-track");
      track.setAttribute("aria-hidden", "true");
      const bar = node("span", undefined, "search-cost-bar");
      bar.style.width = 100 * cpl / ceiling + "%";
      track.append(bar);
      if (target != null) {
        const marker = node("span", undefined, "search-cost-target");
        marker.style.left = 100 * target / ceiling + "%";
        track.append(marker);
      }
      row.append(track);
    }
    panel.append(row);
  }
  return panel;
}

function searchReturns(search, totals, money) {
  const [, clicks, leads, spend] = totals;
  const panel = node("div", undefined, "search-panel");
  const values = node("dl", undefined, "search-kpis");
  const revenue = search.attributed_revenue;
  for (const [label, value] of [
    ["Ad spend", money(spend)],
    ["Cost per qualified lead", searchRatio(spend, leads, money)],
    ["Click-to-lead rate", searchRatio(leads, clicks, searchPercent.format)],
    ["ROAS", searchRatio(revenue, spend, (ratio) => searchNumber.format(ratio) + "×")],
    ["ROI", searchROI(revenue, spend, search.other_costs)],
  ]) {
    const cell = node("div");
    cell.append(node("dt", label), node("dd", value));
    values.append(cell);
  }
  panel.append(node("h3", "Cost and return"), values);
  if (revenue != null) {
    panel.append(node("p", "Attributed revenue " + money(revenue) +
      (search.other_costs != null ? " · Other attributable costs " + money(search.other_costs) : ""), "search-note"));
  }
  panel.append(node("p", "Return on ad spend (ROAS) divides attributed revenue by ad spend. Return on investment (ROI) divides profit by ad spend plus other attributable costs. A dash means the data is unavailable.", "search-note"));
  return panel;
}

function renderKeywordPull(pull, asOf, currency) {
  const target = byId("article-keyword-pull");
  target.replaceChildren();
  if (!pull?.terms.length) return;
  const panel = node("section", undefined, "search-panel article-keyword-pull");
  panel.setAttribute("aria-labelledby", "article-keyword-pull-heading");
  const heading = node("h3", pull.origin === "demo" ? "Matching keywords in the sample account" : "Account keyword matches");
  heading.id = "article-keyword-pull-heading";
  const source = {
    bigquery: "BigQuery keyword inventory",
    snapshot: "Related phrases matched within a BigQuery snapshot",
    demo: "Simulated keyword inventory · BigQuery disconnected",
    file: "Local keyword snapshot",
  }[pull.origin];
  panel.append(heading);
  if (source) {
    const cutoff = Date.parse(asOf);
    const period = searchPeriod.formatRange(cutoff - 28 * searchDay, cutoff - searchDay);
    panel.append(node("p", source + " · " + period + " (UTC)", "search-note"));
  }
  if (pull.truncated) panel.append(node("p", "Showing the first 50 matches. Review the full inventory before adding terms.", "search-note"));
  const query = node("details");
  query.append(node("summary", "See the phrases used for the lookup"), list(pull.terms));
  panel.append(query);
  if (!pull.rows.length) {
    panel.append(node("p", pull.error || "No matches were found in the searched inventory.", "search-note"));
  } else {
    const wrap = node("div", undefined, "search-table-scroll");
    wrap.tabIndex = 0;
    wrap.setAttribute("role", "region");
    wrap.setAttribute("aria-label", "Keyword lookup results");
    const table = node("table", undefined, "keyword-pull-table");
    const header = table.createTHead().insertRow();
    for (const label of ["Keyword", "Match type", "Ad group", "Matching phrases", "Impressions", "Clicks", "Qualified leads", currency ? "Ad spend (" + currency + ")" : "Ad spend (account currency)"]) {
      const cell = node("th", label);
      cell.scope = "col";
      header.append(cell);
    }
    const body = table.createTBody();
    for (const row of pull.rows) {
      const keyword = node("th", row.keyword + (row.active === false ? " · historical" : row.active === true ? " · active" : ""));
      keyword.scope = "row";
      body.insertRow().append(keyword, ...[
        row.match_type, row.ad_group, row.matched_terms.join(", "),
        ...[row.impressions, row.clicks, row.qualified_leads, row.spend].map((value) => searchNumber.format(value)),
      ].map((value) => node("td", value)));
    }
    wrap.append(table);
    panel.append(wrap);
  }
  target.append(panel);
}

function demandSummary(mining, pull) {
  if (mining.hold_reason) return mining.hold_reason;
  const trends = mining.trends;
  const inventory = {
    demo: "Simulated account coverage", bigquery: "BigQuery account inventory",
    snapshot: "BigQuery snapshot", file: "Local account snapshot",
  }[pull.origin] || "Account coverage unavailable";
  if (trends.source === "demo") {
    return inventory + " and simulated search interest. Google Trends and Keyword Planner are disconnected.";
  }
  const interest = trends.source === "google-trends" ?
    "US Google Trends checked " + new Date(trends.checked_at).toLocaleString() + ". " +
      (trends.terms.length ? "Matching topics include " + trends.terms.slice(0, 3).join(", ") + "." : "No matching trend observed.") :
    trends.source === "unavailable" ? "Google Trends unavailable." : "Google Trends disconnected.";
  const planner = mining.planner_source === "google-ads" ? "Current Planner estimates cover a different period from the dates in this demo." :
    "Keyword Planner " + (mining.planner_source === "unavailable" ? "unavailable." : "disconnected.");
  return inventory + ". " + interest + " " + planner;
}

function renderKeywordMining(mining, pull) {
  const target = byId("keyword-mining");
  target.replaceChildren();
  if (!mining) return;
  const panel = node("section", undefined, "comparison search-evidence");
  panel.setAttribute("aria-labelledby", "keyword-mining-title");
  const header = node("div", undefined, "comparison-head");
  const title = node("h2", "Incident-specific keyword ideas");
  title.id = "keyword-mining-title";
  header.append(title);
  const date = mining.planner_checked_at && new Intl.DateTimeFormat("en-US", {
    dateStyle: "medium", timeStyle: "short", timeZone: "UTC",
  }).format(new Date(mining.planner_checked_at));
  panel.append(header, node("p", demandSummary(mining, pull), "search-note"));
  if (date) panel.append(node("p", "Keyword Planner checked " + date + " UTC.", "search-note"));
  if (!mining.candidates.length) {
    panel.append(node("p", "The reviewed reporting did not support an incident-specific keyword.", "search-note"));
    target.append(panel);
    return;
  }
  const groups = new Map();
  for (const candidate of mining.candidates) {
    if (!groups.has(candidate.ad_group)) groups.set(candidate.ad_group, []);
    groups.get(candidate.ad_group).push(candidate);
  }
  panel.append(node("p", mining.candidates.length + " candidate keywords across " + groups.size +
    " ad groups. Open a group to see the buyer intent, article links, and demand checks.", "search-note"));
  for (const [name, candidates] of groups) {
    const details = node("details");
    details.append(node("summary", "Ad group: " + name + " · " + candidates.length + " ideas"),
      renderCandidateTable(name, candidates, pull));
    panel.append(details);
  }
  target.append(panel);
}

function renderCandidateTable(name, candidates, pull) {
  const wrap = node("div", undefined, "search-table-scroll");
  wrap.tabIndex = 0;
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", name + " keyword evidence");
  const table = node("table", undefined, "incident-keyword-table");
  const header = table.createTHead().insertRow();
  for (const label of ["Candidate keyword", "Buyer intent and article evidence", "Account coverage", "Planner demand", "Recommendation"]) {
    const cell = node("th", label);
    cell.scope = "col";
    header.append(cell);
  }
  const body = table.createTBody();
  for (const candidate of candidates) {
    const keyword = node("th", candidate.keyword);
    keyword.scope = "row";
    keyword.append(node("small", candidate.match + " match"));
    const evidence = node("td", candidate.origin + " · " + candidate.intent);
    const source = candidate.evidence.sources[0];
    evidence.append(source.url ? sourceLink(source, candidate.evidence.phrase) : node("small", candidate.evidence.phrase));
    const identity = candidate.identity.sources[0];
    if (identity.url) evidence.append(sourceLink(identity, "Incident name in source"));
    const coverage = candidate.covered_by ?
      (pull?.origin === "demo" ? "Simulated match via " : "Matched via ") + candidate.covered_by :
      pull?.origin ? (pull.origin === "demo" ? "No match in sample account" : "No match observed") : "Account lookup unavailable";
    const searches = candidate.planner?.average_monthly_searches;
    const volume = searches == null ? "Unverified" : searchNumber.format(searches) + " avg. searches/month";
    const demand = node("td", volume);
    if (candidate.planner?.terms.length > 1) demand.append(node("small", "Planner grouped close variants."));
    body.insertRow().append(keyword, evidence, node("td", coverage), demand, node("td", candidate.decision + " · " + candidate.reason));
  }
  wrap.append(table);
  return wrap;
}

function renderSearchEvidence(search, error, origin, pull, mining) {
  const content = byId("search-evidence-content");
  const provenance = byId("search-evidence-provenance");
  const source = byId("search-evidence-source");
  renderKeywordMining(mining, pull);
  renderKeywordPull(pull, search?.as_of || pull?.as_of, pull?.origin === "bigquery" ? null : search?.currency);
  byId("search-evidence-title").textContent = search ?
    (search.sample ? "Sample Google Ads activity" : "Google Ads account snapshot") +
    " for keywords related to " + search.topic + " · " +
    searchPeriod.formatRange(Date.parse(search.as_of) - 28 * searchDay, Date.parse(search.as_of) - searchDay)
    : "Paid-search evidence";
  provenance.hidden = !search;
  if (!search) {
    const message = node("p", error || "Search performance is unavailable.", "search-note");
    message.setAttribute("role", "status");
    content.replaceChildren(message);
    return;
  }
  const cutoff = Date.parse(search.as_of);
  const fromBigQuery = origin === "bigquery" && !search.sample;
  const liveKeywordPull = pull?.origin === "bigquery";
  provenance.classList.toggle("sample", search.sample);
  source.textContent = search.sample ? (liveKeywordPull ? "Simulated performance snapshot" : "Simulated performance · BigQuery disconnected") :
    fromBigQuery ? "Google Ads account data · Retrieved from BigQuery" : "Google Ads account snapshot · Loaded from a local file";
  byId("search-evidence-scope").textContent = search.sample ?
    (liveKeywordPull ? "The account lookup above came from BigQuery. The performance charts below use simulated figures." :
      "These figures describe comparable keywords, including terms without a direct incident match. The proposed campaign has no results.") :
    (fromBigQuery ? "Argus queried BigQuery for related keywords already in the Google Ads account. " :
      "This file contains reporting data for related keywords already in the Google Ads account. ") +
    "The figures reflect the reporting periods below. Source: " + search.source + ".";
  const dateRange = (start, end) => searchPeriod.formatRange(cutoff - start * searchDay, cutoff - end * searchDay);
  const money = new Intl.NumberFormat("en-US", {style: "currency", currency: search.currency, maximumFractionDigits: 2}).format;
  const weeks = Array.from({length: 8}, (_, index) => totalSearchStats(search.keywords.map((keyword) => keyword.weekly[index])));
  const current = totalSearchStats(weeks.slice(4));
  const previous = totalSearchStats(weeks.slice(0, 4));
  const trends = node("div", undefined, "search-trends");
  const trendHeading = node("h3", "Traffic and qualified leads");
  const [impressions, clicks] = current;
  const ctr = searchRatio(clicks, impressions, searchPercent.format);
  trends.append(...["Impressions", "Clicks", "Qualified leads"].map((title, index) =>
    searchTrafficChart(title, weeks.slice(4).map((week) => week[index]), cutoff, index, current, previous)));
  const periods = node("dl", undefined, "search-periods");
  periods.append(...definitionRows([
    ["Activity period (UTC)", dateRange(28, 1)],
    ["Comparison period (UTC)", dateRange(56, 29)],
  ]));
  const scope = node("p", "28 days per period · Google Search · " + search.currency + " · Conversion: " + search.conversion, "search-note");
  content.replaceChildren(periods, scope);
  if (search.recommendation) content.append(node("p", search.recommendation, "search-recommendation"));
  content.append(searchReturns(search, current, money), searchKeywordTable(search, money), trendHeading, trends,
    node("p", "Click-through rate " + ctr + " · Each chart uses its own numbered scale.", "search-note"),
    weeklySearchTable(weeks.slice(4), cutoff, search.keywords, money), searchCostChart(search, money));
}
