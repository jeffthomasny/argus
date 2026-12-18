// Isolate pending decisions in separate tabs. Local workspace IDs do not identify people.
const workspace = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
let currentCase = false;
let dataSource = "Simulated account activity";
const byId = (id) => document.getElementById(id);
const runButton = byId("run");
const previewButton = byId("preview");
const approveButton = byId("approve");
const declineButton = byId("decline");
const offlineButton = byId("offline");
const returnButton = byId("return-review");
const modeSelect = byId("mode");
const scenarioSelect = byId("scenario");
const viewLinks = document.querySelectorAll("[data-view-link]");
let currentReview = null;
let reviewOutcome = null;
let inPreview = false;
let reviewedDraftEvidence = false;
let seedCases = [];
let activeRun = null;
let lastOpportunity = null;
let renderedOpportunity = null;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function sourceLink(source, label = source.link_label || "Open source report") {
  const link = node("a", label);
  link.href = source.url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

async function post(path, payload) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Argus-Review": workspace },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function applyView(focus = false) {
  const requested = location.hash.slice(1);
  const selected = activeRun?.selected;
  let destination = requested;
  if (requested === "draft" && (!reviewedDraftEvidence || byId("draft").hidden)) {
    destination = selected ? "case-" + selected.id : "queue";
    history.replaceState(null, "", "#" + destination);
  }
  const item = activeRun?.cases.find((entry) => destination === "case-" + entry.id);
  const view = item ? "results" : ["draft", "export"].includes(destination) && !byId(destination).hidden ? destination : "queue";
  const main = document.querySelector("main");
  const previousView = main.dataset.view;
  main.dataset.view = view;
  renderBreadcrumb(view, selected);
  if (item) {
    lastOpportunity = item.id;
    if (renderedOpportunity !== item.id) renderOpportunity(item);
    byId("review-error").hidden = true;
    if (!byId("paid-search").hidden && (!currentCase || currentReview?.evidence)) loadSearchEvidence({
      as_of: activeRun.as_of, topic: item.id, scenario: activeRun.scenario, preview: activeRun.preview ? "1" : "0",
    }, (selected?.id === item.id || item.account_hold) && !inPreview ? currentReview?.evidence : null);
  }
  for (const link of viewLinks) {
    const page = link.dataset.viewLink;
    if (byId(page).hidden) {
      link.removeAttribute("href");
      link.tabIndex = 0;
      link.setAttribute("aria-disabled", "true");
      link.setAttribute("aria-description", link.dataset.unavailable);
      link.title = link.dataset.unavailable;
    } else {
      link.href = "#" + page;
      link.removeAttribute("tabindex");
      link.removeAttribute("aria-disabled");
      link.removeAttribute("aria-description");
      link.removeAttribute("title");
    }
    if (page === view) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (!focus) return;
  const previousCard = view === "queue" && previousView !== "queue" && byId("opportunity-" + lastOpportunity);
  if (previousCard) {
    previousCard.querySelector("[data-open-opportunity]").focus({preventScroll: true});
    previousCard.scrollIntoView({block: "start"});
  } else {
    byId(view + "-title").focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
}

function renderBreadcrumb(view, selected) {
  const paths = {
    results: [["Evidence and audience"]],
    draft: [["Evidence and audience", "#case-" + selected?.id], ["Campaign review"]],
    export: [["Saved export"]],
  };
  const path = paths[view];
  byId("review-path").hidden = !path;
  document.title = "Argus | " + (path ? path.at(-1)[0] : "Opportunities");
  if (!path) return;

  byId("review-path-items").replaceChildren(...[["Opportunities", "#queue"], ...path].map(([label, href]) => {
    const crumb = node("li");
    const content = node(href ? "a" : "span", label);
    if (href) content.href = href;
    else content.setAttribute("aria-current", "page");
    crumb.append(content);
    return crumb;
  }));
}

function navigate(view) {
  if (location.hash !== "#" + view) history.pushState(null, "", "#" + view);
  applyView(true);
}

function queueCard(item, run, showDraft, outcome) {
  const card = node("article", undefined, "card opportunity");
  const source = item.source?.provenance || "Demo scenario";
  const date = item.source?.published_date;
  const meta = date ? source + " · " + new Intl.DateTimeFormat("en-US", {
    dateStyle: "medium", timeZone: "UTC",
  }).format(new Date(date)) : source;
  const states = {
    fit: showDraft ? [outcome === "approved" ? "CSV saved" : "Ready for review", "fit", "Review evidence and audience"] :
      [outcome === "declined" ? "Campaign declined" : "Fits the buyer", outcome === "declined" ? "decline" : "fit",
        "View decision"],
    hold: ["Watching", "hold", "See what’s missing"],
    decline: ["Skipped", "decline", "Why it was skipped"],
  };
  const [label, style, action] = run ? states[item.decision] : ["Ready to review", "neutral"];
  const layout = node("div", undefined, "opportunity-layout");
  const summary = node("div", undefined, "opportunity-summary");
  const heading = node("div", undefined, "case-heading");
  heading.append(node("h3", item.title), node("span", label, "tag " + style));
  summary.append(node("p", meta, "opportunity-source"), heading);
  layout.append(summary);
  card.append(layout);
  if (run) {
    card.id = "opportunity-" + item.id;
    card.dataset.opportunity = item.id;
    summary.append(node("p", item.assessment_source, "search-note"), node("p", item.reason, "opportunity-reason"));
    const link = node("a", action, "button-link" + (showDraft ? " primary" : ""));
    link.href = "#case-" + item.id;
    link.dataset.openOpportunity = "";
    link.setAttribute("aria-label", action + " for " + item.title);
    summary.append(link);
    layout.append(pulseChart(item, run));
  } else if (item.source?.url) {
    summary.append(sourceLink(item.source));
  }
  return card;
}

function renderQueue(items, run = null, showDraft = false, outcome = null) {
  const status = run?.preview ? "Preview with incident evidence removed" : (currentCase ? "Operator-reviewed incident · " : "Saved reports · ") + dataSource;
  byId("queue-context").textContent = status + " · " +
    (run ? run.cases[0].assessment_source : "Ready to run");
  const queue = byId("opportunities");
  if (!run) {
    const pending = node("section", undefined, "queue-pending");
    const heading = node("h2", currentCase ? "Incident to review" : "Stories in this demo", "queue-lane-title");
    heading.id = "queue-pending-title";
    pending.setAttribute("aria-labelledby", heading.id);
    const cards = node("div", undefined, "case-grid");
    cards.append(...items.map((item) => queueCard(item)));
    pending.append(heading, cards);
    queue.replaceChildren(pending);
    return;
  }

  const groups = [
    {
      decision: "fit",
      title: "Build",
      description: "These stories had a spike in coverage, and the evidence shows why they matter to the target buyer. Start with the evidence and recommended audience.",
      empty: "No stories recommended for a campaign.",
    },
    {
      decision: "hold",
      title: "Watch",
      description: "These stories need more coverage, stronger evidence, or a completed buyer-fit review before a campaign can move forward. Open a story to see what’s missing.",
      empty: "No stories waiting for more coverage or evidence.",
    },
    {
      decision: "decline",
      title: "Skip",
      description: "These stories fall outside the target buyer’s needs or were declined in review.",
      empty: "No stories ruled out.",
    },
  ];
  const lanes = node("div", undefined, "queue-lanes");
  for (const {decision, title, description, empty} of groups) {
    const lane = node("section", undefined, "queue-lane " + decision);
    const heading = node("h2", title, "queue-lane-title");
    heading.id = "queue-lane-" + decision;
    lane.setAttribute("aria-labelledby", heading.id);
    const explanation = node("p", description, "queue-lane-description");
    const cards = node("div", undefined, "queue-lane-cards");
    for (const item of items) {
      const selected = item.id === run.selected?.id;
      const itemOutcome = selected ? outcome : null;
      const queueDecision = itemOutcome === "declined" ? "decline" : item.decision;
      if (queueDecision === decision) cards.append(queueCard(item, run, showDraft && selected, itemOutcome));
    }
    const count = cards.childElementCount;
    const laneHeading = node("div", undefined, "queue-lane-heading");
    laneHeading.append(heading, node("span", count + (count === 1 ? " story" : " stories"), "lane-count"));
    if (!count) cards.append(node("p", empty, "queue-lane-empty"));
    lane.append(laneHeading, explanation, cards);
    lanes.append(lane);
  }
  queue.replaceChildren(lanes);
}

function pulseChart(item, run, detailed = false) {
  const history = item.previous_daily_counts ?? run.previous_daily_counts;
  const median = item.median;
  const imported = item.coverage_source === "imported";
  const sampleFeed = item.coverage_source === "sample_feed";
  if (item.coverage_error || median == null || history.length !== 7) {
    const incomplete = node("figure", undefined, "pulse-chart");
    incomplete.append(node("figcaption", "Coverage unavailable"), node("p", item.coverage_error ||
      "Seven complete days are needed to compare coverage. Keep this story on Watch."));
    return incomplete;
  }
  const threshold = Math.max(run.minimum_items, Math.ceil(run.minimum_multiple * median));
  const maximum = Math.max(threshold, ...history, ...run.cases.map((entry) => entry.count));
  const step = Math.max(1, Math.ceil(maximum / 5));
  const ceiling = Math.ceil((maximum + 1) / step) * step;
  const ticks = Array.from({length: ceiling / step + 1}, (_, index) => index * step);
  const counts = [...history, item.count];
  const utcDate = new Intl.DateTimeFormat("en-US", {month: "numeric", day: "numeric", timeZone: "UTC"});
  const days = counts.map((_, index) => new Date(Date.parse(run.as_of) - (counts.length - index) * 86_400_000));
  const dates = days.map((date) => utcDate.format(date));
  const singleMonth = days[0].getUTCMonth() === days.at(-1).getUTCMonth();
  const figure = node("figure", undefined, "pulse-chart" + (detailed ? " pulse-detail" : ""));
  const caption = node("figcaption", undefined, "pulse-caption");
  const label = detailed ? (item.id === "artex" ? "ARTEX" : item.id === "parcel" ? "Parcel scam" : item.title) :
    (imported ? "Imported news activity" : sampleFeed ? "Simulated report feed" : "Sample news activity");
  caption.append(node("span", label), node("span", item.spike ? "Coverage flagged" : "Coverage on Watch", "pulse-state"));
  const canvas = node("canvas");
  canvas.width = 840;
  canvas.height = detailed ? 240 : 142;
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", item.title + (imported ? ". Imported" : ". Sample") + " news articles by date (UTC), on a 0 to " +
    ceiling + " scale: " + dates.map((date, index) => date + ": " + counts[index]).join("; ") +
    ". Trigger: " + threshold + " articles.");
  const inset = 12;
  const zero = canvas.height - inset;
  const x = (index) => inset + index * (canvas.width - 2 * inset) / (counts.length - 1);
  const y = (value) => zero - value / ceiling * (zero - inset);
  const paint = canvas.getContext("2d");
  if (paint) {
    const theme = getComputedStyle(document.documentElement);
    const color = (variable) => theme.getPropertyValue(variable).trim();
    paint.lineWidth = 2;
    paint.strokeStyle = color("--line");
    for (const level of new Set([...ticks, threshold])) {
      paint.beginPath();
      paint.moveTo(inset, y(level));
      paint.lineTo(canvas.width - inset, y(level));
      if (level === threshold) {
        paint.strokeStyle = color("--gold");
        paint.setLineDash([7, 8]);
      }
      paint.stroke();
      paint.setLineDash([]);
      paint.strokeStyle = color("--line");
    }
    paint.beginPath();
    paint.moveTo(inset, inset);
    paint.lineTo(inset, zero);
    paint.lineTo(canvas.width - inset, zero);
    paint.strokeStyle = color("--muted");
    paint.stroke();
    const trace = new Path2D();
    counts.forEach((value, index) => index ? trace.lineTo(x(index), y(value)) : trace.moveTo(x(index), y(value)));
    const area = new Path2D(trace);
    area.lineTo(x(counts.length - 1), zero);
    area.lineTo(inset, zero);
    area.closePath();
    paint.fillStyle = color("--pulse-fill");
    paint.fill(area);
    paint.lineWidth = 4;
    paint.lineJoin = "round";
    paint.strokeStyle = color("--accent");
    paint.stroke(trace);
    paint.beginPath();
    paint.arc(x(counts.length - 1), y(item.count), 6, 0, 2 * Math.PI);
    paint.fillStyle = color("--accent");
    paint.fill();
  }
  const plot = node("div", undefined, "pulse-plot");
  const countAxis = node("div", undefined, "pulse-count-axis");
  const dateAxis = node("div", undefined, "pulse-date-axis");
  plot.append(countAxis, canvas, dateAxis);
  countAxis.setAttribute("aria-hidden", "true");
  dateAxis.setAttribute("aria-hidden", "true");
  for (const value of ticks) {
    const tick = node("span", value);
    tick.style.top = 100 * y(value) / canvas.height + "%";
    countAxis.append(tick);
  }
  dates.forEach((date, index) => {
    const tick = node("span", singleMonth ? days[index].getUTCDate() : date);
    tick.style.left = 100 * x(index) / canvas.width + "%";
    if (index === dates.length - 1) tick.className = "pulse-replay-tick";
    dateAxis.append(tick);
  });
  const month = new Intl.DateTimeFormat("en-US", {month: "short", year: "numeric", timeZone: "UTC"});
  const axisTitle = node("p", (singleMonth ? month.format(days[0]) : month.formatRange(days[0], days.at(-1))) +
    " UTC · last date is the day under review", "pulse-date-title");
  const reading = node("div", undefined, "pulse-reading");
  reading.append(node("strong", item.multiple == null ? "Baseline is zero · minimum count applies" : searchNumber.format(item.multiple) + "× the baseline"),
    node("span", "Trigger: " + threshold + " articles", "pulse-trigger"));
  const sources = node("div", undefined, "pulse-sources");
  const entries = node("details");
  const count = item.count + (imported ? " imported " : " sample ") + (item.count === 1 ? "article" : "articles");
  entries.append(node("summary", count));
  if (item.replay_coverage_items.length) {
    const time = new Intl.DateTimeFormat("en-GB", {hour: "2-digit", minute: "2-digit", timeZone: "UTC"});
    entries.append(node("p", (imported ? "Imported" : "Simulated") + " entries counted on " + dates.at(-1) + " (UTC)."));
    const log = node("ul");
    for (const report of item.replay_coverage_items) {
      const row = node("li", time.format(new Date(report.published_at || report.available_at)) + " · ");
      if (imported && report.url) row.append(sourceLink(report, report.publisher));
      else row.append([report.id, report.publisher].filter(Boolean).join(" · "));
      log.append(row);
    }
    entries.append(log);
  } else {
    entries.append(node("p", "No news items in these 24 hours."));
  }
  if (item.publisher_count != null) entries.append(node("p", "Distinct publishers in this period · " + item.publisher_count));
  sources.append(entries);
  for (const evidence of item.evidence) {
    if (evidence.url) sources.append(sourceLink(evidence));
    else if (evidence.provenance === "Synthetic scenario") {
      const scenario = node("details");
      scenario.append(node("summary", "Read the simulated scenario"), node("p", evidence.summary));
      sources.append(scenario);
    }
  }
  figure.append(caption, node("p", imported ? "Imported articles" : "Sample articles", "pulse-count-title"), plot, axisTitle, reading, sources);
  return figure;
}

function renderOpportunity(item) {
  const run = activeRun;
  renderedOpportunity = item.id;
  const declined = item.id === run.selected?.id && reviewOutcome === "declined" && !run.preview;
  const decision = declined ? "decline" : item.decision;
  const canDraft = item.id === run.selected?.id && !byId("draft").hidden;
  const [status, heading, audience] = {
    fit: ["Build", "Why this opportunity fits", "Recommended audience"],
    hold: ["Watch", "What needs confirming", "Audience being evaluated"],
    decline: ["Skip", "Why this opportunity was skipped", "Audience considered"],
  }[decision];
  byId("results-title").textContent = item.title;
  const cutoff = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" });
  byId("cutoff").textContent = "Reports available through " + cutoff.format(new Date(run.as_of)) +
    " UTC · " + item.assessment_source;
  byId("opportunity-decision").textContent = status;
  byId("opportunity-decision").className = "tag " + decision;
  byId("case-decision-title").textContent = declined ? "Campaign declined" : heading;
  const evidencePanel = byId("case-evidence");
  evidencePanel.replaceChildren();
  if (declined) evidencePanel.append(node("p", "A reviewer declined this campaign. The original assessment follows."));
  evidencePanel.append(node("p", item.reason));
  if (item.supporting_quote) evidencePanel.append(node("p", "Matched in the saved report summary", "muted"),
    node("blockquote", item.supporting_quote, "source-quote"));
  if (decision === "hold") {
    const nextStep = item.account_hold ? "Check the account data and keyword decisions below before building." :
      item.coverage_error ? "Check the reports and their publication dates before running again." :
      item.id === run.selected?.id && !canDraft ? "Review the terms below before considering a new campaign." :
      !item.spike ? "Revisit when coverage reaches the trigger shown below." :
      run.error ? "Run the review again to check buyer fit." :
        "Revisit when a source connects the story to the target buyer’s work and the offer.";
    evidencePanel.append(node("p", nextStep, "watch-next muted"));
  }
  for (const evidence of item.evidence) {
    const detail = node("details");
    detail.append(node("summary", evidence.provenance === "Synthetic scenario" ?
      "Read the simulated scenario" : "Read the public evidence"), node("p", evidence.summary));
    if (evidence.url) detail.append(sourceLink(evidence));
    evidencePanel.append(detail);
  }
  const kind = item.coverage_source === "imported" ? "Imported counts." : "Simulated counts.";
  byId("threshold").textContent = kind + " " + (item.median == null || item.coverage_error ?
    (item.coverage_error || "Coverage needs seven complete days of history.") : item.median === 0 ?
      "The seven-day median is zero. The minimum of " + run.minimum_items + " articles applies." :
      "A flag requires at least " + run.minimum_items + " articles and " + run.minimum_multiple +
      "× the previous seven days’ median (" + item.median + " articles per day).");
  byId("coverage").replaceChildren(pulseChart(item, run, true));
  byId("audience").hidden = false;
  byId("audience-title").textContent = audience;
  byId("buyer").replaceChildren(node("p", run.advertiser.buyer), definitions([
    ["Artemis offer", run.advertiser.offer],
    ["Campaign goal", run.advertiser.conversion_goal],
  ]));
  renderArticleReview(item.article_review);
  byId("paid-search").hidden = decision === "decline" || !item.article_review.terms.length ||
    (currentCase && (inPreview || !currentReview?.evidence));
  byId("evidence-destination").hidden = !canDraft;
  byId("next-review").hidden = !canDraft;
}

function renderArticleReview(review) {
  const content = byId("article-terms-content");
  const count = review.sources_reviewed;
  if (!count) {
    content.replaceChildren(node("p", "No article text is available to review for this story.", "muted"));
    return;
  }
  const kind = review.excerpts_only ? "source excerpts" : "article records";
  const description = count === 1 ? "Argus checked text from 1 source." : "Argus checked text from " + count + " sources.";
  content.replaceChildren(node("p", description + " This review uses " + kind +
    " available by the end of the period shown. Coverage counts are calculated separately.", "search-note"));
  if (!review.terms.length) {
    content.append(node("p", "No supported search themes were found in that text.", "muted"));
    return;
  }
  const terms = node("ul", undefined, "article-terms-list");
  for (const term of review.terms) {
    const row = node("li");
    const sources = node("span", undefined, "article-term-sources");
    term.sources.forEach((source, index) => {
      if (index) sources.append(document.createTextNode(" · "));
      sources.append(source.url ? sourceLink(source, source.title) : node("span", source.title));
      if (source.published_date) sources.append(document.createTextNode(" (" + source.published_date + ")"));
    });
    row.append(node("strong", term.phrase), sources);
    terms.append(row);
  }
  if (review.incident_aliases.length) {
    const names = node("p", "Incident names used in the lookup: " + review.incident_aliases.map((entry) => entry.alias).join(", "), "search-note");
    content.append(names);
  }
  content.append(terms);
}

function list(values) {
  const ul = node("ul");
  ul.append(...values.map((value) => node("li", value)));
  return ul;
}

function definitionRows(entries) {
  return entries.map(([label, value]) => {
    const item = node("div");
    item.append(node("dt", label), node("dd", value));
    return item;
  });
}

function definitions(entries) {
  const dl = node("dl", undefined, "plain-definitions");
  dl.append(...definitionRows(entries));
  return dl;
}

function keywordChoice(item, selected) {
  const row = node("div", undefined, "keyword-choice");
  const label = node("label");
  const input = node("input");
  input.type = "checkbox";
  input.value = item.keyword;
  input.checked = selected.has(item.keyword);
  input.disabled = !["Include", "Test"].includes(item.decision);
  if (input.disabled) input.dataset.locked = "true";
  input.addEventListener("change", () => {
    if (input.checked) selected.add(item.keyword);
    else selected.delete(item.keyword);
    updateSelection();
  });
  const tag = node("span", item.decision, "tag " + {Include:"fit", Test:"hold", Watch:"neutral", Reuse:"neutral"}[item.decision]);
  label.append(input, node("strong", item.keyword), tag);
  const evidence = node("p", item.match + " match · " + item.origin + " · ", "keyword-origin");
  const source = item.evidence.sources[0];
  evidence.append(source.url ? sourceLink(source, item.evidence.phrase) : node("span", item.evidence.phrase));
  const volume = item.planner?.average_monthly_searches;
  const cpc = item.planner?.average_cpc_micros;
  const demand = volume == null ? "" : searchNumber.format(volume) + " searches/month";
  const cost = cpc == null ? "" : searchNumber.format(cpc / 1000000) + " per click (account currency)";
  row.append(label, evidence);
  if (demand || cost) row.append(node("p", [demand, cost].filter(Boolean).join(" · "), "keyword-origin"));
  row.append(node("p", item.reason));
  return row;
}

function renderAdGroup(group, index, selected) {
  const card = node("article", undefined, "card draft-group");
  const heading = node("h3");
  heading.append(node("span", "Ad group: ", "draft-group-label"), document.createTextNode(group.name));
  heading.id = "ad-group-" + (index + 1);
  card.setAttribute("aria-labelledby", heading.id);
  card.append(heading, node("p", group.search_intent, "draft-guide"));

  const keywords = node("details", undefined, "draft-group-part");
  keywords.append(node("summary", "", "choice-summary"));
  for (const item of group.candidates) keywords.append(keywordChoice(item, selected));
  card.append(keywords);

  const ads = node("section", undefined, "draft-group-part");
  ads.append(node("h4", "Responsive search ads"));
  for (const ad of group.ads) {
    const details = node("details");
    const preview = node("div", undefined, "ad-preview");
    preview.append(node("small", "Example combination"), node("p", "artemissecurity.com › " + group.path),
      node("strong", [ad.headlines[0], ad.headlines[Math.min(3, ad.headlines.length - 2)], ad.headlines.at(-1)].join(" | ")),
      node("p", ad.descriptions[0]));
    details.append(node("summary", ad.theme + " · View ad copy"), preview,
      node("h5", ad.headlines.length + " headline options"), list(ad.headlines),
      node("h5", ad.descriptions.length + " descriptions"), list(ad.descriptions));
    const destination = node("p", undefined, "draft-guide");
    destination.append("Landing page · ", sourceLink({url: ad.final_url}, ad.final_url));
    ads.append(details, destination);
  }
  card.append(ads);
  return card;
}

function updateSelection() {
  if (!currentReview?.campaign || inPreview) return;
  const {campaign, selection} = currentReview;
  const groups = [];
  const tests = [];
  const conflicts = [];
  let adCount = 0;
  campaign.groups.forEach((group, index) => {
    const chosen = group.candidates.filter(item => selection.has(item.keyword));
    const card = byId("groups").children[index];
    card.querySelector(".choice-summary").textContent = "Keywords · " + chosen.length + " of " +
      group.candidates.length + " selected" + (chosen.length ? "" : " · Group omitted");
    if (!chosen.length) return;
    groups.push(group);
    adCount += group.ads.length;
    for (const item of chosen) {
      if (item.decision === "Test") tests.push(item);
      if (Object.keys(campaign.negative_keywords).some(term => (" " + item.keyword + " ").includes(" " + term.toLowerCase() + " "))) {
        conflicts.push(item.keyword);
      }
    }
  });
  const budget = byId("daily-budget");
  const amount = budget.valueAsNumber;
  currentReview.budget = budget.value;
  const money = value => searchNumber.format(value) + " " + (campaign.currency || "in account currency");
  byId("campaign-config").querySelector("summary").textContent = "Campaign settings and budget · " +
    [campaign.start_date, campaign.end_date].map(day => searchPeriod.format(new Date(day + "T00:00:00Z"))).join(" – ") +
    (budget.validity.valid ? " · " + money(amount) + "/day" : "");
  byId("planned-spend").textContent = budget.validity.valid ?
    money(amount * campaign.days) + " planned across " + campaign.days + " days. Actual daily spend may vary." :
    "Enter an average daily budget.";
  byId("campaign-totals").replaceChildren(...definitionRows([
    ["Ad groups", groups.length], ["Selected keywords", selection.size],
    ["Exploratory tests", tests.length], ["Search ads", adCount],
  ]));
  const issue = conflicts.length ? "An exclusion blocks " + conflicts.join(", ") + "." :
    !selection.size ? "Select at least one Include or Test keyword to export a campaign." :
    !budget.validity.valid ? "Enter a valid daily budget in Campaign settings." : "";
  const saved = reviewOutcome === "approved";
  const ready = saved ? "CSV saved" : issue ? "Needs review" : "Ready for approval";
  byId("draft-status").textContent = ready;
  byId("draft-status").className = "tag " + (issue ? "hold" : "fit");
  byId("export-counts").textContent = issue || "1 paused campaign · " + groups.length + " ad group" +
    (groups.length === 1 ? "" : "s") + " · " + selection.size + (selection.size === 1 ? " keyword · " : " keywords · ") + adCount + " ads";
  byId("validation-message").textContent = issue ? "Resolve the selection before approval." :
    "Ad lengths, destinations and negative keyword conflicts checked. " +
    (tests.length ? tests.length + " selected for exploratory testing with incomplete demand evidence." : "No exploratory tests selected.");
  approveButton.disabled = Boolean(issue) || !currentReview.token || runButton.disabled;
}

function renderCampaign(result) {
  const {campaign, run, evidence} = result;
  if (!result.selection) result.selection = new Set(campaign.groups.flatMap(group => group.keywords.map(([term]) => term)));
  const money = value => value == null ? "Unavailable" : searchNumber.format(value) + " " + campaign.currency;
  byId("draft-opportunity").textContent = run.selected.title;
  byId("campaign-case").textContent = run.selected.reason + (campaign.sample ? "" :
    " Google Ads account ending in " + campaign.customer_id.slice(-4) + " · Comparison campaign " +
    campaign.comparison_campaign_id + ". Approval saves a new local file only.");
  byId("demand-status").textContent = demandSummary(evidence.mining, evidence.keyword_pull);
  byId("campaign-settings").replaceChildren(...definitionRows([
    ["Campaign name", campaign.name],
    ["Campaign goal", campaign.goal],
    ["Ad offer", campaign.offer],
    ["Network and audience", "Google Search · " + campaign.location + " · English"],
    ["Initial review period", campaign.start_date + " to " + campaign.end_date + (campaign.sample ? " · local dates" : " · UTC")],
    ["Bid strategy", campaign.max_cpc ? "Manual cost per click · maximum " + money(campaign.max_cpc) :
      campaign.bidding + " · confirm qualified demo tracking"],
    ["Qualified demos in the previous 28 days", campaign.qualified_demos ?? "Unavailable"],
    ["28-day cost per click", money(campaign.observed_cpc)],
    ["Affordable cost per click at target", money(campaign.max_economic_cpc)],
  ]));
  byId("budget-label").textContent = "Average daily budget · " + (campaign.currency || "account currency");
  byId("daily-budget").max = campaign.daily_limit ?? 1000000;
  if (campaign.daily_limit) byId("budget-label").textContent += " · maximum " + money(campaign.daily_limit);
  byId("daily-budget").value = result.budget ?? campaign.daily_budget ?? "";
  byId("daily-budget").oninput = updateSelection;
  byId("budget-reason").textContent = campaign.target_cpl ?
    (campaign.sample ? "Simulated performance. " : "") +
    "The target cost per qualified demo is " + money(campaign.target_cpl) + ". " +
    (campaign.daily_limit && campaign.daily_limit * campaign.days < campaign.target_cpl ?
      "The account limit reduces the three-day suggestion to " + money(campaign.daily_budget * campaign.days) +
      " (" + money(campaign.daily_budget) + " per day). " :
      "The suggested daily budget divides that target over three days. ") + (campaign.conversion_rate == null ? "" :
    "The click cost threshold uses the prior 28-day conversion rate of " + searchPercent.format(campaign.conversion_rate) + ".") :
    "No comparable demo target was available. Enter a budget in your account currency.";
  if (campaign.max_cpc) {
    byId("budget-reason").textContent += " With fewer than 15 qualified demos, the pilot caps bids at the lower of the observed click cost and the target-based estimate.";
  }
  if (campaign.max_economic_cpc != null && campaign.observed_cpc > campaign.max_economic_cpc) {
    byId("budget-reason").textContent += " Observed clicks cost more than the target supports.";
  }
  byId("campaign-config").open = !campaign.sample || !campaign.daily_budget || (campaign.max_economic_cpc != null && campaign.observed_cpc > campaign.max_economic_cpc);
  const destinations = byId("evidence-destination-content");
  destinations.replaceChildren();
  for (const group of campaign.groups) {
    const links = node("p", group.name + " · ", "draft-guide");
    group.ads.forEach((ad, i) => {
      if (i) links.append(" · ");
      links.append(sourceLink({url: ad.final_url}, ad.theme));
    });
    destinations.append(links);
  }
  byId("groups").replaceChildren(...campaign.groups.map((group, index) => renderAdGroup(group, index, result.selection)));
  const negatives = node("details");
  negatives.append(node("summary", "Campaign-wide negative keywords · " + Object.keys(campaign.negative_keywords).length),
    node("p", "Negative phrase match excludes searches containing these words in this order.", "draft-guide"),
    definitions(Object.entries(campaign.negative_keywords)));
  byId("negative-keywords").replaceChildren(negatives);
  const assets = node("details");
  assets.append(node("summary", "Sitelinks, callouts and tracking"), node("h4", "Sitelinks"));
  for (const [label, url] of Object.entries(campaign.sitelinks)) {
    const row = node("p");
    row.append(sourceLink({url}, label), " · " + url);
    assets.append(row);
  }
  assets.append(node("h4", "Callouts"), node("p", campaign.callouts.join(" · ")),
    node("h4", "Tracking suffix"), node("code", campaign.tracking));
  byId("supporting-assets").replaceChildren(assets);
  byId("draft").hidden = false;
  updateSelection();
}

function renderExport(saved) {
  byId("export").hidden = !saved;
  applyView();
  if (!saved) {
    byId("export-link").removeAttribute("href");
    return;
  }
  const savedAt = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
  const terms = saved.groups.reduce((total, group) => total + group.keywords.length, 0);
  byId("export-meta").textContent = saved.campaign + " · Approved " + savedAt.format(new Date(saved.saved_at)) + " (" + savedAt.resolvedOptions().timeZone + ")";
  byId("export-context").textContent = "One paused Google Search campaign · " + saved.groups.length +
    (saved.groups.length === 1 ? " ad group" : " ad groups") + " · " + terms + (terms === 1 ? " keyword" : " keywords") +
    " · " + (saved.context.sample ? "Simulated account data" : "Account snapshot");
  byId("receipt").replaceChildren(definitions([
    ["Advertiser", saved.context.advertiser], ["Incident", saved.context.incident],
    ["Analysis", saved.context.assessment],
    ...(saved.context.account_last_four ? [["Account ending in", saved.context.account_last_four],
      ["Comparison campaign", saved.context.comparison_campaign_id]] : []),
    ["Evidence cutoff", new Date(saved.context.as_of).toLocaleString("en-US", {timeZone: "UTC"}) + " UTC"], ["Daily budget", saved.daily_budget + " " + saved.currency],
    ...saved.groups.map(group => [group.name, group.keywords.map(([term, match]) => term + " (" + match + ")").join(", ")]),
    ["Approval ID", saved.id], ["File fingerprint (SHA-256)", saved.sha256],
  ]));
  byId("export-link").href = saved.download;
}

function setBusy(busy) {
  for (const control of [runButton, previewButton, offlineButton, returnButton, modeSelect, scenarioSelect]) {
    control.disabled = busy || control.dataset.fixed === "true";
  }
  for (const button of [approveButton, declineButton]) {
    button.disabled = busy || inPreview || !currentReview?.token;
  }
  if (!byId("draft").hidden && currentReview?.selection) {
    for (const input of byId("draft").querySelectorAll("input:not([data-locked])")) {
      input.disabled = busy || !currentReview.token;
    }
    if (!busy) updateSelection();
  }
}

function renderRun(result) {
  const {run, campaign} = result;
  byId("status").removeAttribute("data-error");
  byId("delivery-error").hidden = true;
  activeRun = run;
  renderedOpportunity = null;
  byId("results").hidden = false;

  const outcome = run.preview ? null : reviewOutcome;
  const showDraft = Boolean(campaign) && outcome !== "declined";
  byId("draft").hidden = !showDraft;
  const approved = outcome === "approved";
  byId("draft-status").textContent = approved ? "CSV saved" : "Ready for approval";
  byId("draft-status").className = approved ? "tag fit" : "tag hold";
  byId("campaign-saved-link").hidden = !approved;
  byId("local-export-copy").textContent = approved ? "The approved campaign is saved as a paused CSV." :
    "Approve to save one paused campaign as a CSV. This replaces the previous saved export.";
  byId("review-actions").hidden = !result.token;
  offlineButton.hidden = currentCase || !run.error || run.model !== "live";
  returnButton.hidden = !run.preview || !currentReview;
  previewButton.hidden = run.preview || !showDraft;
  previewButton.textContent = "Preview " + run.incident_name + " without its source report";
  returnButton.textContent = "Restore " + run.incident_name + " review";
  renderQueue(run.cases, run, showDraft, outcome);

  if (showDraft) renderCampaign(result);
  byId("status").textContent = run.error ?
    (currentCase ? "This review could not be verified. Check the incident and connection, then run again." : run.model === "live" ? "Codex couldn’t finish this run. Try again or use simulated results." :
      "Argus couldn’t finish the demo. Select Run demo to try again.") :
    run.preview ? run.incident_name + " moves to Watch when its report is removed. Restore the review to return to the campaign." :
    outcome === "approved" ? "Saved one paused campaign. Download the CSV from Saved export." :
    outcome === "declined" ? "Campaign declined. Return to Opportunities to start a new review." :
    showDraft ? "One story qualifies. Start with its evidence and recommended audience." :
    "No stories qualify for a campaign. Open a story to review the decision.";
  applyView();
}

async function runReplay(preview, model = modeSelect.value) {
  if (!preview) {
    currentReview = null;
    reviewOutcome = null;
    reviewedDraftEvidence = false;
  }
  inPreview = preview;
  activeRun = null;
  modeSelect.value = model;
  modelNotice();
  setBusy(true);
  byId("draft").hidden = true;
  byId("results").hidden = true;
  offlineButton.hidden = true;
  returnButton.hidden = !preview || !currentReview;
  previewButton.hidden = true;
  if (seedCases.length) renderQueue(seedCases);
  applyView();
  runButton.textContent = currentCase ? "Reviewing…" : "Running demo…";
  byId("opportunities").setAttribute("aria-busy", "true");
  byId("status").textContent = preview ? "Checking the incident without its source report…" : currentCase ? "Reviewing the current report and account evidence…" : "Checking both stories for buyer fit…";
  try {
    const result = await post("/run", { model, preview, scenario: scenarioSelect.value });
    if (!preview) currentReview = result;
    renderRun(result);
    if (document.querySelector("main").dataset.view === "results") applyView(true);
  } catch (error) {
    byId("status").textContent = error.message || "The review couldn’t start. Try again from Opportunities.";
  } finally {
    runButton.textContent = currentCase ? "Run review" : "Run demo";
    byId("opportunities").removeAttribute("aria-busy");
    setBusy(false);
  }
}

async function decide(action) {
  if (inPreview || !currentReview?.token) return;
  const notice = byId("delivery-error");
  notice.hidden = true;
  setBusy(true);
  let nextFocus;
  try {
    const payload = {token: currentReview.token};
    if (action === "approve") {
      payload.keywords = [...currentReview.selection];
      payload.daily_budget = Number(currentReview.budget);
    }
    const result = await post("/" + action, payload);
    currentReview.token = null;
    reviewOutcome = action === "approve" ? "approved" : "declined";
    if (result.export) renderExport(result.export);
    renderRun(currentReview);
    navigate(result.export ? "export" : "queue");
    if (result.export) nextFocus = byId("export-link");
  } catch (error) {
    notice.textContent = error instanceof TypeError ?
      "Argus couldn’t reach the local server. Check the connection, then try again." : error.message;
    notice.hidden = false;
  } finally {
    setBusy(false);
    if (nextFocus) nextFocus.focus();
  }
}

function modelNotice() {
  byId("model-notice").hidden = modeSelect.value !== "live";
}
modeSelect.value = "mock";
modeSelect.addEventListener("change", modelNotice);
byId("continue-review").addEventListener("click", async (event) => {
  event.preventDefault();
  const review = currentReview;
  if (inPreview || !review?.campaign) return;
  try {
    if (review.token) await post("/reviewed", {token: review.token});
    if (review !== currentReview || inPreview) return;
    reviewedDraftEvidence = true;
    navigate("draft");
  } catch (error) {
    byId("review-error").textContent = error.message;
    byId("review-error").hidden = false;
  }
});
runButton.addEventListener("click", () => runReplay(false));
previewButton.addEventListener("click", () => runReplay(true));
offlineButton.addEventListener("click", () => runReplay(inPreview, "mock"));
returnButton.addEventListener("click", () => {
  if (!currentReview) return;
  inPreview = false;
  modeSelect.value = currentReview.run.model;
  modelNotice();
  renderRun(currentReview);
  setBusy(false);
  navigate(currentReview.run.selected ? "case-" + currentReview.run.selected.id : "queue");
});
byId("opportunities").addEventListener("click", (event) => {
  if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
      event.target.closest("a, button, summary, details") || window.getSelection()?.toString()) return;
  const card = event.target.closest("[data-opportunity]");
  if (card) navigate("case-" + card.dataset.opportunity);
});
byId("skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  const main = byId("main-content");
  main.focus({preventScroll: true});
  main.scrollIntoView({block: "start"});
});
approveButton.addEventListener("click", () => decide("approve"));
declineButton.addEventListener("click", () => decide("decline"));
for (const button of document.querySelectorAll("[data-upload-preview]")) {
  button.addEventListener("click", () => byId("upload-preview").showModal());
}
window.addEventListener("hashchange", () => applyView(true));
scenarioSelect.addEventListener("change", () => {
  activeRun = null;
  currentReview = null;
  reviewOutcome = null;
  inPreview = false;
  reviewedDraftEvidence = false;
  lastOpportunity = null;
  seedCases = [];
  for (const id of ["results", "draft", "preview", "offline", "return-review"]) byId(id).hidden = true;
  byId("status").textContent = "Select Run demo to review this incident and the parcel-scam comparison.";
  if (location.hash !== "#queue") navigate("queue");
  loadOpportunities();
});

const needsReplay = location.hash === "#draft" || location.hash.startsWith("#case-");
if (location.hash === "#case-okta") scenarioSelect.value = "okta";
if (location.hash && !["#queue", "#export"].includes(location.hash)) {
  history.replaceState(null, "", "#queue");
}
if (needsReplay) {
  byId("status").textContent = "Start a new review to reopen the campaign. Approved files are available under Saved export.";
}
applyView();

function loadOpportunities() {
  const scenario = scenarioSelect.value;
  byId("opportunities").replaceChildren(node("p", "Loading opportunities…"));
  fetch("/opportunities?" + new URLSearchParams({scenario}))
  .then((response) => {
    if (!response.ok) throw new Error("Opportunities could not be loaded.");
    return response.json();
  })
  .then((data) => {
    if (scenario !== scenarioSelect.value) return;
    seedCases = data.opportunities;
    dataSource = data.source;
    if (!currentCase && dataSource !== "Simulated account activity" && !activeRun) {
      byId("status").textContent = dataSource + ". Analysis mode controls buyer fit only. Review the source dates before relying on any account figures.";
    }
    if (byId("results").hidden && !runButton.disabled) renderQueue(seedCases);
  })
  .catch(() => {
    if (scenario === scenarioSelect.value && byId("results").hidden && !runButton.disabled) {
      byId("opportunities").replaceChildren(node("p", "Argus couldn’t load the story list. Refresh to try again."));
    }
  });
}

runButton.disabled = true;
fetch("/settings").then(response => response.json()).then(settings => {
  currentCase = Boolean(settings.current);
  if (currentCase) {
    scenarioSelect.replaceChildren(new Option(settings.name, settings.feed));
    modeSelect.value = "live";
    modeSelect.dataset.fixed = "true";
    modeSelect.disabled = true;
    document.querySelector(".advertiser-name").textContent = "Account review";
    document.querySelector('label[for="scenario"]').textContent = "Incident";
    byId("model-notice").textContent = "Run review sends the eligible brief and report summary to Codex. A qualifying story can trigger BigQuery, Keyword Planner and US Trends reads. Queries may incur charges.";
    modelNotice();
    byId("status").textContent = "Review the source before starting. No campaign can be published here.";
    runButton.textContent = "Run review";
  }
  if (settings.feed) {
    scenarioSelect.value = settings.feed;
    scenarioSelect.dataset.fixed = "true";
    scenarioSelect.disabled = true;
  }
  dataSource = settings.source;
  runButton.disabled = false;
  loadOpportunities();
}).catch(() => {
  byId("status").textContent = "Argus couldn’t load the review settings. Restart the dashboard and refresh this page.";
});

function refreshExport() {
  const outcome = reviewOutcome;
  return fetch("/export-status")
  .then((response) => {
    if (!response.ok) throw new Error("Could not check for a saved export.");
    return response.json();
  })
  .then((data) => {
    if (outcome === reviewOutcome) {
      byId("saved-warning").hidden = !data.unverified;
      renderExport(data.export);
    }
  })
  .catch(() => {
    if (!currentReview && !runButton.disabled) {
      byId("status").textContent = "Could not verify the saved export. Refresh to try again.";
    }
  });
}
refreshExport();
window.addEventListener("focus", () => {
  if (document.querySelector("main").dataset.view === "export") refreshExport();
});
