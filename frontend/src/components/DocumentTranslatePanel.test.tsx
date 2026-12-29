import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { useDocumentTranslation } from "../hooks/useDocumentTranslation";
import { deferred, fakeBackend } from "../test/fakeBackend";
import { DocumentTranslatePanel } from "./DocumentTranslatePanel";

// PDF.js needs a real browser
vi.mock("../utils/pdfExtractor", () => ({
  extractTextFromPdf: async () => "Text of the PDF",
}));

const TEXT = "Ann Lee lives here. Mail ann@example.com.";
const NAME = { type: "PERSON_NAME", value: "Ann Lee", start: 0, end: 7, confidence: 0.9, source: "llm" };
const EMAIL = { type: "EMAIL", value: "ann@example.com", start: 25, end: 40, confidence: 0.95, source: "regex" };
const REDACTED = "[PERSON_NAME] lives here. Mail [EMAIL].";

function Panel() {
  return <DocumentTranslatePanel {...useDocumentTranslation("es", undefined)} />;
}

let container: HTMLElement;

beforeEach(() => {
  container = render(<Panel />).container;
});

function choose(text: string | Promise<string>, name = "letter.txt", type = "text/plain") {
  const file = new File([""], name, { type });
  file.text = async () => text;
  fireEvent.change(container.querySelector("input[type=file]")!, {
    target: { files: [file] },
  });
}

const click = async (name: string) =>
  fireEvent.click(await screen.findByRole("button", { name }));

const turnOnScan = async () =>
  fireEvent.click((await screen.findByText("Scan for PII before translating")).previousElementSibling!);

/** Lets everything that can finish, finish. */
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)));

const paths = (sent: { path: string }[]) => sent.map((r) => r.path);

describe("with the scan on", () => {
  test("only the redacted text is translated", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [NAME, EMAIL], degraded: false }),
      "/pii/redact": () => ({ redacted_text: REDACTED, redaction_count: 2 }),
      "/translate/": ({ contents }) => [`ES: ${contents[0]}`],
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan PII & Translate");
    await click("Redact & Translate");
    await screen.findByText(`ES: ${REDACTED}`);

    expect(paths(sent)).toEqual(["/pii/detect", "/pii/redact", "/translate/"]);
    expect(sent[1]!.body).toEqual({ text: TEXT, entities: [NAME, EMAIL], strategy: "mask" });
    expect(sent[2]!.body.contents).toEqual([REDACTED]);
  });

  test("a finding the user unticks is left alone", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [NAME, EMAIL], degraded: false }),
      "/pii/redact": () => ({ redacted_text: REDACTED, redaction_count: 1 }),
      "/translate/": () => ["ES"],
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan PII & Translate");
    fireEvent.click(await screen.findByRole("checkbox", { name: /Ann Lee/ }));
    await click("Redact & Translate");
    await screen.findByText("ES");

    expect(sent[1]!.body.entities).toEqual([EMAIL]);
  });

  test("nothing found: translates without asking", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [], degraded: false }),
      "/translate/": () => ["Hola"],
    });
    choose("Hello");
    await turnOnScan();
    await click("Scan PII & Translate");
    await screen.findByText("Hola");

    expect(paths(sent)).toEqual(["/pii/detect", "/translate/"]);
  });

  test("a failed scan translates nothing and says so", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => Response.json({ detail: "The model is down." }, { status: 503 }),
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan PII & Translate");
    const alert = await screen.findByRole("alert");
    await settle();

    expect(alert.textContent).toBe("PII scan failed, so nothing was translated: The model is down.");
    expect(paths(sent)).toEqual(["/pii/detect"]);
  });

  test("an incomplete scan warns, and waits for the user", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [], degraded: true }),
      "/translate/": () => ["Hola"],
    });
    choose("Hello");
    await turnOnScan();
    await click("Scan PII & Translate");
    const alert = await screen.findByRole("alert");
    await settle();

    expect(alert.textContent).toContain("Names may be missing");
    expect(paths(sent)).toEqual(["/pii/detect"]);

    await click("Translate Without Redacting");
    await screen.findByText("Hola");
  });

  test("failed redaction translates nothing", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [EMAIL], degraded: false }),
      "/pii/redact": () => Response.json({}, { status: 500 }),
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan PII & Translate");
    await click("Redact & Translate");
    const alert = await screen.findByRole("alert");
    await settle();

    expect(alert.textContent).toContain("Redaction failed, so nothing was translated");
    expect(paths(sent)).toEqual(["/pii/detect", "/pii/redact"]);
  });

  test("a PDF can't be sent whole, which would skip redaction", async () => {
    choose("", "letter.pdf", "application/pdf");
    await screen.findByRole("button", { name: "Translate with Formatting" });
    await turnOnScan();

    expect(screen.queryByRole("button", { name: "Translate with Formatting" })).toBeNull();
  });
});

describe("swapping files", () => {
  const remove = () =>
    fireEvent.click(screen.getByText(/KB$/).closest("div.flex")!.parentElement!.querySelector("button")!);

  test("a slow file doesn't replace the one picked after it", async () => {
    const slow = deferred<string>();
    choose(slow.promise, "first.txt");
    remove();
    choose("Second text", "second.txt");
    await screen.findByText("Second text");
    slow.resolve("First text");
    await settle();

    expect(screen.queryByText("First text")).toBeNull();
    screen.getByText("Second text");
  });

  test("a scan of the old file neither shows nor translates", async () => {
    const scan = deferred<unknown>();
    const sent = fakeBackend({ "/pii/detect": () => scan.promise });
    choose(TEXT, "first.txt");
    await turnOnScan();
    await click("Scan PII & Translate");
    remove();
    choose("Second text", "second.txt");
    await screen.findByText("Second text");
    scan.resolve({ entities: [], degraded: false });
    await settle();

    expect(paths(sent)).toEqual(["/pii/detect"]);
    expect(screen.queryByText("Scanning for PII...")).toBeNull();
  });

  test("a translation of the old file is cancelled", async () => {
    const reply = deferred<string[]>();
    const sent = fakeBackend({ "/translate/": () => reply.promise });
    choose("First text", "first.txt");
    await click("Translate Document");
    remove();
    choose("Second text", "second.txt");
    await screen.findByText("Second text");
    reply.resolve(["Primer texto"]);
    await settle();

    expect(sent[0]!.signal!.aborted).toBe(true);
    expect(screen.queryByText("Primer texto")).toBeNull();
    screen.getByRole("button", { name: "Translate Document" });
  });
});
