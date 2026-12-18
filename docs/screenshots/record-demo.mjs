// Records OpsPilot AI's demo video (OPS-97): about 2 minutes, captions, no sound.
//
// Needs a FRESH OpsPilot (Docker Compose) with the sample data only, an admin
// user, Microsoft Edge (or Chrome: change `channel`) and Node.js 22.
//
//   mkdir record; cd record; npm init -y; npm install playwright-core
//   copy record-demo.mjs here, then (PowerShell):
//   $env:DEMO_EMAIL = "admin@example.com"; $env:DEMO_PASSWORD = "..."
//   node record-demo.mjs http://localhost:8080 video
//
// The video is written to <videoDir>/<random>.webm, 1440 x 900. A screenshot
// is saved at every caption (<videoDir>/frames/NN.png) to check the video for
// personal data without playing it.
import { chromium } from "playwright-core";
import { mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const [base = "http://localhost:8080", videoDir = "video"] =
  process.argv.slice(2);
const repo =
  process.env.OPSPILOT_REPO ||
  path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const LOGS = path.join(repo, "sample_data/logs/INC-10025");
const { DEMO_EMAIL: email, DEMO_PASSWORD: password } = process.env;
if (!email || !password)
  throw new Error(
    "Set DEMO_EMAIL and DEMO_PASSWORD (an admin of this OpsPilot).",
  );
mkdirSync(`${videoDir}/frames`, { recursive: true });

const W = 1440,
  H = 900;
const browser = await chromium.launch({ channel: "msedge", headless: true });
const ctx = await browser.newContext({
  viewport: { width: W, height: H },
  recordVideo: { dir: videoDir, size: { width: W, height: H } },
});
const page = await ctx.newPage();
page.setDefaultTimeout(30000);
page.on("dialog", (d) => d.accept());
const errors = [];
page.on("pageerror", (e) => errors.push(String(e)));
page.on(
  "response",
  (r) => r.status() >= 500 && errors.push(`HTTP ${r.status()} ${r.url()}`),
);
let frame = 0;
const log = [];

async function caption(text, ms = 3500) {
  await page.evaluate((t) => {
    let el = document.getElementById("demo-caption");
    if (!el) {
      el = document.createElement("div");
      el.id = "demo-caption";
      Object.assign(el.style, {
        position: "fixed",
        left: "50%",
        bottom: "24px",
        transform: "translateX(-50%)",
        zIndex: 99999,
        maxWidth: "80%",
        padding: "12px 20px",
        borderRadius: "10px",
        background: "rgba(17,24,39,0.88)",
        color: "#fff",
        font: "500 18px/1.4 system-ui, sans-serif",
        textAlign: "center",
        pointerEvents: "none",
      });
      document.body.appendChild(el);
    }
    el.textContent = t;
  }, text);
  frame += 1;
  await page.screenshot({
    path: `${videoDir}/frames/${String(frame).padStart(2, "0")}.png`,
  });
  log.push(`${frame}: ${text}`);
  await page.waitForTimeout(ms);
}
const tab = (name) => page.getByRole("tab", { name }).click();
const scrollTo = (locator) =>
  locator
    .first()
    .scrollIntoViewIfNeeded()
    .catch(() => {});

try {
  // 1. Sign in
  await page.goto(`${base}/incidents`, { waitUntil: "networkidle" });
  await page.getByRole("heading", { name: "Sign in to OpsPilot AI" }).waitFor();
  await caption(
    "OpsPilot AI: an open-source, self-hosted copilot for production support. All data here is fictional.",
    4500,
  );
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await caption(
    "Sign in with roles: viewers read, engineers investigate and act, admins manage users.",
    3000,
  );
  await page.getByRole("button", { name: "Sign in" }).click();

  // 2. Incidents
  await page.locator("table tbody tr").first().waitFor();
  await page.waitForTimeout(800);
  await caption(
    "Incidents with search and filters. Every change is recorded in an audit log.",
    3500,
  );
  await page
    .getByRole("searchbox")
    .or(page.getByLabel(/search/i))
    .first()
    .fill("POS transactions");
  await page.waitForTimeout(1200);
  await page
    .getByRole("link", { name: /POS transactions failing intermittently/ })
    .first()
    .click();
  await page.waitForURL(/\/incidents\/\d+/);
  await page.locator('[aria-label="Similar incidents"]').first().waitFor();
  await page.waitForTimeout(1500);
  await scrollTo(page.locator('[aria-label="Similar incidents"]'));
  await caption(
    "INC-10025: card payments time out at the tills. A similar past incident with a validated resolution ranks first.",
    4500,
  );

  // 3. Logs
  await page.evaluate(() => window.scrollTo(0, 0));
  await tab("Logs");
  for (const f of ["payment-gateway.log", "pos-terminals.jsonl"]) {
    await page
      .getByLabel("Upload a log file")
      .setInputFiles(path.join(LOGS, f));
    await page.getByRole("button", { name: "Upload", exact: true }).click();
    await page
      .getByText(new RegExp(`Uploaded ${f.replace(".", "\\.")}`))
      .waitFor({ timeout: 60000 });
  }
  await page.waitForTimeout(3000); // the worker parses them
  await page.reload({ waitUntil: "networkidle" });
  await page.locator('[aria-label="Error groups"]').waitFor();
  await scrollTo(page.locator('[aria-label="Error groups"]'));
  await caption(
    "Two log files, parsed in the background. Thousands of lines become a few distinct errors, spikes first.",
    4500,
  );

  // 4. Timeline
  await page.evaluate(() => window.scrollTo(0, 0));
  await tab("Timeline");
  await page
    .getByText(/Change found in the logs/)
    .first()
    .waitFor();
  await scrollTo(page.getByText(/Change found in the logs/));
  await caption(
    "The timeline: first errors, spikes, and changes found in the logs, such as a config change.",
    4000,
  );

  // 5. Investigate
  await page.evaluate(() => window.scrollTo(0, 0));
  await tab("Investigations");
  await caption(
    "Investigate: the evidence is redacted first. Only then do the AI, the knowledge base and external tools see it.",
    3500,
  );
  await page.getByRole("button", { name: "Investigate", exact: true }).click();
  await page.waitForTimeout(1500);
  await caption(
    "Each step runs as a background job, live. Steps that are not needed are skipped, with the reason.",
    3000,
  );
  await page
    .locator('[aria-label="RCA report"]')
    .first()
    .waitFor({ timeout: 120000 });
  await page.waitForTimeout(800);
  await scrollTo(page.getByText(/^Citations:/));
  await caption(
    "The report (mock model: no AI provider was called). Every claim links to its evidence, and every citation is checked.",
    5000,
  );

  // 6. A cited passage and a tool result
  await page
    .locator('[aria-label="RCA report"]')
    .getByRole("button", { name: /SOP-PAY-07/ })
    .first()
    .click();
  await page.locator(".reference-panel").waitFor();
  await caption(
    "A citation opens exactly what the model was shown: here an SOP passage, redacted and treated as data.",
    4000,
  );
  await page.keyboard.press("Escape");
  const tools = page.getByRole("heading", { name: "External tools" });
  await scrollTo(tools);
  await caption(
    "External tools through MCP and integrations: deployments, alerts and metrics from monitoring, past Jira issues.",
    4500,
  );

  // 7. Root cause review
  const form = page
    .locator("form", { has: page.getByLabel("New status") })
    .first();
  await scrollTo(form);
  await form.getByLabel("New status").selectOption({ label: "Rejected" });
  await form
    .locator("textarea")
    .first()
    .fill("Placeholder from the mock provider");
  await caption(
    "The AI can only suggest causes, as Suspected. Only an engineer confirms or rejects them, with a note.",
    4500,
  );
  await form.locator("button[type=submit]").click();
  await page.waitForTimeout(1500);

  // 8. Approved actions
  await page
    .getByRole("button", { name: "Draft a work note and a defect" })
    .click();
  await page.getByRole("button", { name: "Approve" }).first().waitFor();
  await scrollTo(page.getByRole("button", { name: "Approve" }));
  await caption(
    "The AI drafts a work note and a Jira defect. Nothing is sent before an engineer approves it.",
    4000,
  );
  const note = page
    .locator("li, article, section", { hasText: /work note/i })
    .filter({ has: page.getByRole("button", { name: "Approve" }) })
    .last();
  await note.getByRole("button", { name: "Approve" }).click();
  await page.getByRole("button", { name: "Send", exact: true }).first().click();
  await page.getByText(/MOCK-/).first().waitFor({ timeout: 15000 });
  await scrollTo(page.getByText(/MOCK-/));
  await caption(
    "Approved, then sent. Every write to another system goes through an approved action, and is audited.",
    4000,
  );

  // 9. Knowledge base
  await page.goto(`${base}/knowledge`, { waitUntil: "networkidle" });
  await page
    .getByLabel("Your question")
    .fill("How do I renew the TLS certificate of the API gateway?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await page.locator(".answer").waitFor();
  await caption(
    "Ask the knowledge base: answers come only from your SOPs and past RCAs, with citations.",
    4000,
  );
  await page.getByLabel("Your question").fill("What is the capital of France?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await page.locator(".answer--empty").waitFor();
  await caption("Nothing relevant? It says so instead of guessing.", 3500);

  // 10. The end
  await page.goto(`${base}/incidents`, { waitUntil: "networkidle" });
  await page.locator("table tbody tr").first().waitFor();
  await caption(
    "OpsPilot AI v1.0: open source, runs locally with mocks and no paid services. Engineers stay in control.",
    5000,
  );
} catch (e) {
  log.push(`ERROR: ${String(e.message || e).split("\n")[0]}`);
  await page
    .screenshot({ path: `${videoDir}/frames/_error.png` })
    .catch(() => {});
}
const video = page.video();
await ctx.close();
console.log(log.join("\n"));
console.log("video:", video ? await video.path() : "none");
console.log("errors:", errors.length ? errors : "none");
await browser.close();
