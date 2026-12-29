import { expect, test as base, type Page } from "@playwright/test";
import { makePdf } from "./pdf";

const MODEL = "http://localhost:11434";

/** What the stand-in for Ollama has been given since the test began. */
async function prompts(kind: "scan" | "translate"): Promise<string[]> {
  const all = (await (await fetch(`${MODEL}/prompts`)).json()) as { kind: string; text: string }[];
  return all.filter((p) => p.kind === kind).map((p) => p.text);
}

const noSidewaysScroll = async (page: Page) => {
  const width = await page.evaluate(() =>
    // A phone zooms out to fit what is too wide, so innerWidth grows as well
    Math.max(document.documentElement.scrollWidth, document.body.scrollWidth, window.innerWidth),
  );
  expect(width, "the page scrolls sideways").toBeLessThanOrEqual(page.viewportSize()!.width);
};

const test = base.extend<{ snap: (name: string) => Promise<void> }>({
  page: async ({ page }, use) => {
    const problems: string[] = [];
    page.on("pageerror", (error) => problems.push(`page error: ${error.message}`));
    page.on("console", (message) => {
      if (message.type() === "error") problems.push(`console: ${message.text()}`);
    });
    page.on("request", (request) => {
      const url = request.url();
      if (!/^(http:\/\/localhost:5173\/|blob:|data:)/.test(url)) problems.push(`request to ${url}`);
    });
    await fetch(`${MODEL}/prompts`, { method: "DELETE" });
    await use(page);
    expect(problems).toEqual([]);
  },
  snap: async ({ page }, use, info) => {
    await use(async (name) => {
      await noSidewaysScroll(page);
      await page.screenshot({
        path: `screenshots/${info.project.name}-${name}.png`,
        fullPage: true,
      });
    });
  },
});

async function openApp(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "Open App" }).click();
  await expect(page.getByTestId("source-textarea")).toBeVisible();
}

const source = (page: Page) => page.getByTestId("source-textarea");
const output = (page: Page) => page.getByTestId("translation-output");
const turnOnScan = (page: Page) =>
  page.getByRole("switch", { name: "Scan for personal data first" }).click();

async function upload(page: Page, buffer: Buffer) {
  await page.getByTestId("tab-document").click();
  await page
    .locator("input[type=file]")
    .setInputFiles({ name: "letter.pdf", mimeType: "application/pdf", buffer });
}

test("landing page", async ({ page, snap }) => {
  await page.goto("/");
  await expect(page.getByText("Unlimited characters")).toBeAttached();
  // Sections appear as they are scrolled to
  const height = await page.evaluate(() => document.body.scrollHeight);
  for (let y = 0; y < height; y += 500) {
    await page.evaluate((top) => window.scrollTo(0, top), y);
    await page.waitForTimeout(60);
    await noSidewaysScroll(page);
  }
  await page.waitForTimeout(1000);
  await snap("landing");
});

test("translates as you type, names the language and keeps nothing", async ({ page, snap }) => {
  await openApp(page);
  await source(page).fill("un deux trois quatre cinq");
  await expect(output(page)).toContainText("UN DEUX");
  await expect(output(page)).toHaveAttribute("aria-busy", "true");
  await expect(page.getByTestId("detected-language")).toHaveText("Detected: French");
  await expect(output(page)).toHaveText("UN DEUX TROIS QUATRE CINQ");
  await expect(output(page)).toHaveAttribute("aria-busy", "false");
  await snap("text");

  const kept = await page.evaluate(async () => ({
    local: localStorage.length,
    session: sessionStorage.length,
    databases: (await indexedDB.databases()).length,
    caches: (await caches.keys()).length,
    cookies: document.cookie,
    url: location.href,
  }));
  expect(kept).toEqual({
    local: 0,
    session: 0,
    databases: 0,
    caches: 0,
    cookies: "",
    url: "http://localhost:5173/",
  });
  // Chrome would send the page to Google to translate it
  await expect(page.locator("html")).toHaveAttribute("translate", "no");
});

test("Stop keeps the part that arrived and stops the model", async ({ page }) => {
  const cancelled = async () => (await fetch(`${MODEL}/cancelled`)).json();
  const before = await cancelled();
  await openApp(page);
  await source(page).fill(Array(200).fill("one").join(" "));
  await expect(output(page)).toContainText("ONE ONE ONE");
  await page.getByTestId("stop-button").click();
  const part = await output(page).innerText();
  expect(part.split(" ").length).toBeLessThan(50);
  await expect.poll(cancelled).toBe(before + 1);
  expect(await output(page).innerText()).toBe(part);
  await expect(page.getByTestId("copy-button")).toBeVisible();
});

test("a text longer than one request may be", async ({ page }) => {
  await openApp(page);
  const text = `${"a".repeat(3000)}.\n\n${"b".repeat(3000)}.\n\n${"c".repeat(3000)}.`;
  await source(page).fill(text);
  await expect(page.getByTestId("copy-button")).toBeVisible();
  expect(await output(page).locator("p").textContent()).toBe(text.toUpperCase());
  expect(await prompts("translate")).toHaveLength(3);
});

test("text: the model translates only what the scan left", async ({ page, snap }) => {
  await openApp(page);
  await turnOnScan(page);
  await expect(page.getByTestId("scan-explanation")).toContainText("on this computer reads the original");
  await source(page).fill("Dear Ann Lee,\nANN  LEE and annlee@example.com, one two");
  await page.waitForTimeout(1500);
  expect(await prompts("translate"), "nothing before the scan").toEqual([]);

  await page.getByTestId("scan-button").click();
  await expect(page.getByTestId("pii-review")).toBeVisible();
  await snap("text-review");
  expect(await prompts("translate"), "nothing before the review").toEqual([]);

  await page.getByRole("button", { name: "Redact & Translate" }).click();
  await expect(page.getByTestId("copy-button")).toBeVisible();
  await expect(output(page)).toContainText("DEAR [PERSON_NAME],");
  await snap("text-redacted");

  const given = await prompts("translate");
  expect(given).toHaveLength(1);
  expect(given[0]).toContain("Dear [PERSON_NAME],\n[PERSON_NAME] and [EMAIL], one two");
  expect(given[0]).not.toMatch(/ann|lee/i);
});

test("a finding without a value stops the translation", async ({ page }) => {
  await openApp(page);
  await turnOnScan(page);
  await source(page).fill("blankfinding one two");
  await page.getByTestId("scan-button").click();
  await expect(page.getByRole("alert")).toContainText("Names may be missing");
  await page.waitForTimeout(1000);
  expect(await prompts("scan")).toHaveLength(1);
  expect(await prompts("translate")).toEqual([]);
});

test("PDF: the model translates only what the scan left", async ({ page, snap }) => {
  const bodies: string[] = [];
  page.on("request", (r) => {
    if (r.url().includes("/translate")) bodies.push(r.postData() ?? "");
  });

  await openApp(page);
  // The name is broken by a line, by a hyphen and by a page
  await upload(
    page,
    makePdf(
      ["Letter to Ann Lee.", "This is about Ann", "Lee, whose number is +370 612 34567.", "Copy to A. L. or Ann"],
      ["Lee. Her mail is ann.lee@example.com.", "Signed: ANN LEE"],
    ),
  );
  await turnOnScan(page);
  await expect(page.getByRole("button", { name: "Translate with Formatting" })).toHaveCount(0);
  await page.getByRole("button", { name: "Scan & Translate" }).click();
  await expect(page.getByTestId("pii-review")).toBeVisible();
  await snap("pdf-review");
  expect(await prompts("translate"), "nothing before the review").toEqual([]);

  await page.getByRole("button", { name: "Redact & Translate" }).click();
  await expect(page.getByRole("button", { name: "Copy" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("document-output")).toContainText("LETTER TO [PERSON_NAME].");
  await snap("pdf-redacted");

  const given = await prompts("translate");
  expect(given.length).toBeGreaterThan(0);
  for (const text of [...given, ...bodies]) {
    expect(text).not.toMatch(/ann|lee|612|34567/i);
  }
  expect(given.join("").match(/\[PERSON_NAME\]/g)).toHaveLength(4);
  // The scan did read the original, as the page says
  expect((await prompts("scan")).join("")).toContain("Ann Lee");
});

test("PDF with formatting: page by page, with Stop", async ({ page, snap }) => {
  await openApp(page);
  await upload(page, makePdf(["one two"], ["three four"]));
  await page.getByRole("button", { name: "Translate with Formatting" }).click();
  await page.getByRole("button", { name: "Markdown" }).click();
  await expect(page.locator("pre")).toContainText("THREE FOUR");
  await expect(page.getByTestId("detected-language")).toHaveText("Detected: English");
  await snap("pdf-formatted");

  await page.getByRole("button", { name: "Remove file" }).click();
  await upload(page, makePdf([Array(12).fill("one").join(" ")], ["two"]));
  await page.getByRole("button", { name: "Translate Document" }).click();
  await expect(page.getByTestId("document-output")).toContainText("ONE ONE");
  await page.getByTestId("stop-document").click();
  await expect(page.getByText("only the first part of the document")).toBeVisible();
  await expect(page.getByRole("button", { name: "Translate Again" })).toBeVisible();
  await snap("pdf-stopped");
});

test("image tab fits the screen", async ({ page, snap }) => {
  await openApp(page);
  await page.getByTestId("tab-image").click();
  await snap("image");
});
