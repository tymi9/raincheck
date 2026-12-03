// Real use 2026-12-03, fix 3: the advisor summary download, checked in Chromium.
//
// Opens an escalated run, clicks "Download the summary for your advisor (text file)" and prints
// the file name Chromium would save (Playwright's suggestedFilename, taken from the
// Content-Disposition header), the media response headers, the saved file's first line and the
// copyable summary box. Exits 1 when the name is not raincheck-summary.txt, the type is not
// "text/plain; charset=utf-8", or the box text differs from the file.
//
// Replay (free):  streamlit run app.py --server.port 8501
//                 node tests/browser/summary_download.js http://localhost:8501 <outdir>
// Live screen on the scripted harness (free, no API): RAINCHECK_DEMO_PASSCODE=local-screens
//                 streamlit run evals/scripted_app.py --server.port 8503
//                 node tests/browser/summary_download.js http://localhost:8503 <outdir> --live
//
// Needs playwright-core and a Chromium: PW_CORE=<path to playwright-core> PW_CHROMIUM=<chromium binary>
// (both optional when playwright is installed with its browsers). Not part of pytest: it needs a
// running server and a browser.
const { chromium } = require(process.env.PW_CORE || "playwright-core");
const fs = require("fs");
const path = require("path");

const WANT_NAME = "raincheck-summary.txt";
const WANT_TYPE = "text/plain; charset=utf-8";

async function openEscalatedReplay(page) {
  await page.getByRole("button", { name: "Get started" }).click();
  const box = page.locator('[data-testid="stSelectbox"]').filter({ hasText: "Saved run" });
  const option = page.getByRole("option", { name: /expert review/ });
  await box.waitFor();
  await page.waitForTimeout(1000);  // let the rerun after "Get started" settle, or it closes the list
  for (let tries = 0; tries < 3 && !(await option.isVisible()); tries++) {
    await box.click();
    await option.waitFor({ timeout: 5000 }).catch(() => {});
  }
  await option.click();
}

async function runLiveNoWater(page) {
  // The scripted harness answers like the agent; "No water" is a real escalation trigger.
  await page.getByRole("radiogroup").first().getByText(/Live/).click();
  await page.getByLabel("Passcode for live analysis").fill("local-screens");
  await page.getByRole("button", { name: "Unlock" }).click();
  await page.getByRole("button", { name: "Get started" }).click();
  await page.getByLabel("Latitude").fill("52.41");
  await page.getByLabel("Longitude").fill("16.93");
  await page.getByLabel("Longitude").press("Tab");
  await page.waitForTimeout(2500);
  await page.getByLabel("Field size (ha)").fill("50");
  await page.getByLabel("Field size (ha)").press("Tab");
  await page.locator('[data-testid="stSelectbox"]').filter({ hasText: "Water source" }).click();
  await page.keyboard.type("No water");
  await page.keyboard.press("Enter");
  await page.waitForTimeout(500);
  await page.getByRole("button", { name: "Check my field" }).click();
  const approve = page.getByRole("button", { name: "Approve and calculate" });
  const download = page.getByRole("button", { name: /Download the summary/ });
  await Promise.race([approve.waitFor({ timeout: 60000 }), download.waitFor({ timeout: 60000 })]);
  if (await approve.isVisible()) await approve.click();
}

(async () => {
  const url = process.argv[2] || "http://localhost:8501";
  const outdir = process.argv[3] || ".";
  const live = process.argv.includes("--live");
  const browser = await chromium.launch({ headless: !process.env.HEADED, executablePath: process.env.PW_CHROMIUM });
  const context = await browser.newContext({ acceptDownloads: true, viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  const media = [];
  page.on("response", (r) => {
    if (r.url().includes("/media/"))
      media.push({ url: r.url(), status: r.status(), disposition: r.headers()["content-disposition"],
                   type: r.headers()["content-type"] });
  });
  await page.goto(url);
  await (live ? runLiveNoWater(page) : openEscalatedReplay(page));
  const button = page.getByRole("button", { name: /Download the summary/ });
  await button.waitFor({ timeout: 60000 });
  await page.waitForTimeout(1000);
  const [download] = await Promise.all([page.waitForEvent("download", { timeout: 20000 }), button.click()]);
  const name = download.suggestedFilename();
  const saved = path.join(outdir, (live ? "live_" : "replay_") + name);
  await download.saveAs(saved);
  await page.waitForTimeout(1000);
  const text = fs.readFileSync(saved, "utf8");
  const box = page.locator('[data-testid="stCode"]').filter({ hasText: text.split("\n")[0] });
  const boxText = (await box.count()) ? (await box.first().locator("code").innerText()) : null;
  const copyButton = (await box.count()) ? await box.first().locator("button").count() : 0;
  if (process.env.SHOT) {
    await box.first().scrollIntoViewIfNeeded();
    await page.screenshot({ path: process.env.SHOT });
  }
  // the media response is fetched by the download; ask for it again for its headers if it was not seen
  if (!media.some((m) => m.url === download.url())) {
    const r = await page.request.get(download.url());
    media.push({ url: r.url(), status: r.status(), disposition: r.headers()["content-disposition"],
                 type: r.headers()["content-type"] });
  }
  const served = media.find((m) => m.url === download.url()) || {};
  const result = {
    suggestedFilename: name, downloadUrl: download.url(), saved, firstLine: text.split("\n")[0],
    contentType: served.type, contentDisposition: served.disposition,
    copyBox: boxText === null ? "missing" : boxText.trim() === text.trim() ? "same text as the file" : "differs",
    copyButtons: copyButton,
  };
  console.log(JSON.stringify(result, null, 2));
  await browser.close();
  const ok = name === WANT_NAME && served.type === WANT_TYPE && result.copyBox === "same text as the file";
  process.exit(ok ? 0 : 1);
})().catch((e) => { console.error(e); process.exit(1); });
