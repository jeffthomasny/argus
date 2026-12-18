// Optional developer regression test. Requires an existing Playwright + Chromium installation.
const {chromium} = require("playwright");
const {spawn} = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const assert = require("node:assert/strict");
const {once} = require("node:events");

const root = path.resolve(__dirname, "..");
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "argus-browser-"));
const output = path.join(dir, "review.csv");
const server = spawn(process.env.PYTHON || "python3", ["-B", "dashboard.py", "--port", "0", "--output", output], {
  cwd: root, stdio: ["ignore", "pipe", "pipe"],
  env: {PATH: process.env.PATH, HOME: dir, LANG: "en_US.UTF-8"}
});
server.stderr.on("data", (buf) => { if (!buf.toString().includes("127.0.0.1")) process.stderr.write(buf); });
let browser;
async function main() {
  const started = await Promise.race([
    once(server.stdout, "data"), once(server, "exit").then(() => {throw new Error("Dashboard failed to start");})
  ]);
  const base = started[0].toString().match(/http:\/\/127\.0\.0\.1:\d+/)[0];
  browser = await chromium.launch({headless: true, channel: process.env.ARGUS_BROWSER_CHANNEL});
  const blocked = [], errors = [];
  const context = await browser.newContext({viewport:{width:1400, height:1040}});
  await context.route("**/*", route => {
    const url = route.request().url();
    if (new URL(url).origin === base) return route.continue();
    blocked.push(url);
    return route.abort();
  });
  const page = await context.newPage();
  page.setDefaultTimeout(4500);
  page.on("pageerror", error => errors.push(error.message));
  const see = selector => page.locator(selector).waitFor({state:"visible"});
  const click = selector => page.locator(selector).click();
  const snap = async (name, height) => {
    await page.evaluate(() => window.scrollTo(0,0));
    if (process.env.ARGUS_SCREENSHOT_DIR) {
      await page.screenshot({path:path.join(process.env.ARGUS_SCREENSHOT_DIR, name+".png"),
                             clip:{x:0,y:0,width:1400,height}, animations:"disabled"});
    }
  };
  await page.goto(base);
  await see("#queue-pending-title");
  assert.equal(await page.locator("#mode").inputValue(), "mock");
  assert.equal(await page.locator("#export").isVisible(),false);
  await click("#run"); await see("#opportunity-artex");
  assert.equal(await page.locator(".queue-lane.decline #opportunity-parcel").count(),1);
  assert.equal(fs.existsSync(output),false);
  await snap("queue",Math.ceil(await page.locator(".queue-lane.fit").evaluate(el=>el.getBoundingClientRect().bottom))+14);
  await click("#preview"); await see(".queue-lane.hold #opportunity-artex");
  await click("#return-review"); await see("#continue-review");
  await see("#search-evidence-provenance");
  assert.match(await page.locator("#search-evidence-title").innerText(),/Sample.*2026/);
  assert.match(await page.locator("#search-evidence-content").innerText(),/31.5%/);
  await snap("evidence",Math.ceil(await page.locator(".evidence-overview").evaluate(el=>el.getBoundingClientRect().bottom))+10);
  await click("#continue-review"); await see("#approve");
  assert.match(await page.locator("#export-counts").innerText(), /2 ad groups · 5 keywords · 4 ads/);
  await click("#ad-group-1 + p + details summary");
  await snap("campaign",Math.ceil(await page.locator(".keyword-choice").nth(1).evaluate(el=>el.getBoundingClientRect().bottom))+1);
  await click("#draft [data-upload-preview]"); await see("#upload-preview[open]");
  await click("#upload-preview button");
  assert.equal(fs.existsSync(output),false);
  await click("#approve"); await see("#export-link");
  await page.reload(); await see("#export-link");
  assert.match(await page.locator("#export-meta").innerText(), /ARTEX/);
  await click("#export details summary");
  await snap("approved",Math.min(930,await page.locator("#export").evaluate(el=>Math.ceil(el.getBoundingClientRect().bottom+30))));
  const [download] = await Promise.all([page.waitForEvent("download"),click("#export-link")]);
  const original = fs.readFileSync(output);
  assert.deepEqual(fs.readFileSync(await download.path()), original);
  await click('nav[aria-label="Workspace"] [data-view-link="queue"]');
  await page.selectOption("#scenario", "okta");
  await click("#run"); await see("#opportunity-okta");
  await click("#opportunity-okta [data-open-opportunity]"); await see("#continue-review");
  assert.match(await page.locator("#search-evidence-title").innerText(), /Sample.*2023/);
  await page.setViewportSize({width:390,height:844});
  const fits = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  assert.ok(await fits(),"Evidence exceeds mobile width");
  await click("#continue-review"); await see("#approve");
  assert.ok(await fits(),"Campaign exceeds mobile width");
  assert.match(await page.locator("#export-counts").innerText(), /2 ad groups · 4 keywords · 4 ads/);
  await click("#decline"); await see(".queue-lane.decline #opportunity-okta");
  assert.deepEqual(original, fs.readFileSync(output));
  assert.deepEqual(errors,[]); assert.deepEqual(blocked,[]);
  await verifyCurrent();
  console.log("PASS. Both scenarios, preview, restore, evidence, selection, approval, refresh, download and decline. No off-device requests.");
}
main().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{
  if (browser) await browser.close();
  server.kill();
  fs.rmSync(dir, {recursive:true,force:true});
});

// Exercise the protected browser flow with the same in-memory fakes as the HTTP tests.
// Only a temporary port and random test password travel over the child process pipe.
async function verifyCurrent() {
  const script = `
import json, sys
from test_current_review import CurrentReviewTests
case = CurrentReviewTests()
try:
    case.setUp()
    print(json.dumps([case.server.server_port, case.server.password]), flush=True)
    sys.stdin.readline()
finally:
    case.doCleanups()
`;
  const child = spawn(process.env.PYTHON || "python3", ["-B", "-c", script], {
    cwd:root, stdio:["pipe","pipe","inherit"], env:{PATH:process.env.PATH,HOME:dir,LANG:"en_US.UTF-8"}
  });
  const done = once(child, "exit");
  try {
    const [data] = await Promise.race([
      once(child.stdout,"data"), done.then(()=>{throw new Error("Account test server did not start");})
    ]);
    const [port,password] = JSON.parse(data.toString());
    const base = "http://127.0.0.1:"+port;
    const context = await browser.newContext({httpCredentials:{username:"argus",password,origin:base}});
    const errors = [];
    await context.route("**/*", route=>{
      if (new URL(route.request().url()).origin === base) return route.continue();
      errors.push("External request");
      return route.abort();
    });
    const page = await context.newPage();
    page.on("pageerror", e=>errors.push(e.message));
    page.setDefaultTimeout(5000);
    await page.goto(base);
    await page.waitForSelector("#queue-pending-title");
    assert.equal(await page.locator("#run").innerText(),"Run review");
    assert.equal(await page.locator("#mode").isDisabled(),true);
    assert.equal(await page.locator("#model-notice").isVisible(),true);
    await page.click("#run");
    await page.click("#opportunity-northwind-identity [data-open-opportunity]");
    await page.waitForSelector("#continue-review");
    assert.match(await page.locator("#search-evidence-title").innerText(),/Northwind/);
    await page.click("#continue-review");
    await page.waitForSelector("#approve");
    assert.match(await page.locator("#campaign-case").innerText(), /0000.*987/);
    assert.match(await page.locator("#campaign-settings").innerText(), /2031-02-01.*2031-02-03.*UTC/);
    assert.match(await page.locator("#budget-reason").innerText(), /75 USD.*25 USD/);
    await page.fill("#daily-budget","26");
    assert.ok(await page.locator("#approve").isDisabled());
    await page.fill("#daily-budget","20");
    assert.match(await page.locator("#planned-spend").innerText(),/60 USD/);
    await page.click("#approve");
    await page.waitForSelector("#export-link");
    await page.reload();
    await page.waitForSelector("#export-link");
    const [file] = await Promise.all([page.waitForEvent("download"),page.click("#export-link")]);
    assert.match(fs.readFileSync(await file.path(),"utf8"), /Northwind incident/);
    assert.deepEqual(errors,[]);
    await context.close();
    console.log("PASS. Simulated current incident, protected review, account, UTC dates, budget limit, verified download.");
  } finally {
    child.stdin.end();
    await done;
  }
}
