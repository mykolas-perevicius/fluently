import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { useDocumentTranslation } from "../hooks/useDocumentTranslation";
import { usePIIDetection } from "../hooks/usePIIDetection";
import { deferred, eventStream, fakeBackend, type SentRequest, translated } from "../test/fakeBackend";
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
  return (
    <DocumentTranslatePanel {...useDocumentTranslation("es", undefined)} pii={usePIIDetection()} />
  );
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
  fireEvent.click(await screen.findByRole("switch", { name: "Scan for personal data first" }));

/** Lets everything that can finish, finish. */
const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)));

const paths = (sent: { path: string }[]) =>
  sent.map((r) => r.path).filter((path) => path !== "/pii/status");

/** Requests to one path. */
const to = (path: string, sent: SentRequest[]) => sent.filter((r) => r.path === path);

describe("with the scan on", () => {
  test("only the redacted text is translated", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [NAME, EMAIL], degraded: false }),
      "/pii/redact": () => ({ redacted_text: REDACTED, redaction_count: 2 }),
      "/translate/stream": ({ contents }) => translated(`ES: ${contents[0]}`),
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan & Translate");
    await click("Redact & Translate");
    await screen.findByText(`ES: ${REDACTED}`);

    expect(paths(sent)).toEqual(["/pii/detect", "/pii/redact", "/translate/stream"]);
    expect(to("/pii/redact", sent)[0]!.body).toEqual({
      text: TEXT,
      entities: [NAME, EMAIL],
      strategy: "mask",
    });
    expect(to("/translate/stream", sent)[0]!.body.contents).toEqual([REDACTED]);
    expect(screen.getByTestId("sent-text").textContent).toBe(REDACTED);
  });

  test("a finding the user unticks is left alone", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [NAME, EMAIL], degraded: false }),
      "/pii/redact": () => ({ redacted_text: REDACTED, redaction_count: 1 }),
      "/translate/stream": () => translated("ES"),
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan & Translate");
    fireEvent.click(await screen.findByRole("checkbox", { name: /Ann Lee/ }));
    await click("Redact & Translate");
    await screen.findByText("ES");

    expect(to("/pii/redact", sent)[0]!.body.entities).toEqual([EMAIL]);
  });

  test("nothing found: translates without asking", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [], degraded: false }),
      "/translate/stream": () => translated("Hola"),
    });
    choose("Hello");
    await turnOnScan();
    await click("Scan & Translate");
    await screen.findByText("Hola");

    expect(paths(sent)).toEqual(["/pii/detect", "/translate/stream"]);
  });

  test("a failed scan translates nothing and says so", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => Response.json({ detail: "The model is down." }, { status: 503 }),
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan & Translate");
    const alert = await screen.findByRole("alert");
    await settle();

    expect(alert.textContent).toBe("PII scan failed, so nothing was translated: The model is down.");
    expect(paths(sent)).toEqual(["/pii/detect"]);
  });

  test("an incomplete scan warns, and waits for the user", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [], degraded: true }),
      "/translate/stream": () => translated("Hola"),
    });
    choose("Hello");
    await turnOnScan();
    await click("Scan & Translate");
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
    await click("Scan & Translate");
    await click("Redact & Translate");
    const alert = await screen.findByRole("alert");
    await settle();

    expect(alert.textContent).toContain("Redaction failed, so nothing was translated");
    expect(paths(sent)).toEqual(["/pii/detect", "/pii/redact"]);
  });

  test("the same finding is listed once, and unticked everywhere", async () => {
    const again = { ...NAME, start: 50, end: 57 };
    const longer = { ...NAME, value: "Annual", start: 60, end: 66, uncertain: true };
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [NAME, again, longer, EMAIL], degraded: false }),
      "/pii/redact": () => ({ redacted_text: REDACTED, redaction_count: 1 }),
      "/translate/stream": () => translated("ES"),
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan & Translate");
    expect(await screen.findAllByRole("checkbox")).toHaveLength(3);
    fireEvent.click(screen.getByRole("checkbox", { name: /Ann Lee.*×2/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Annual.*maybe/ }));
    await click("Redact & Translate");
    await screen.findByText("ES");

    expect(to("/pii/redact", sent)[0]!.body.entities).toEqual([EMAIL]);
  });

  test("with nothing ticked, the button says that nothing is redacted", async () => {
    fakeBackend({ "/pii/detect": () => ({ entities: [EMAIL], degraded: false }) });
    choose(TEXT);
    await turnOnScan();
    await click("Scan & Translate");
    await click("None");

    screen.getByRole("button", { name: "Translate Without Redacting" });
    expect(screen.queryByRole("button", { name: "Redact & Translate" })).toBeNull();
  });

  test("a model on another computer: says so, and offers no scan", async () => {
    const sent = fakeBackend({
      "/pii/status": () => ({ model_is_local: false, scan_allowed: false }),
    });
    choose(TEXT);
    await turnOnScan();
    await screen.findByText(/The scan is off\. Your AI model is on another computer/);
    await click("Scan & Translate");
    await settle();

    expect(paths(sent)).toEqual([]);
  });

  test("a model on another computer that is allowed: says what it gets", async () => {
    fakeBackend({ "/pii/status": () => ({ model_is_local: false, scan_allowed: true }) });
    choose(TEXT);
    await turnOnScan();
    await screen.findByText(/The scan sends it the original text/);
  });

  test("stopping and starting again scans again, and never sends the original", async () => {
    const stream = eventStream();
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [NAME, EMAIL], degraded: false }),
      "/pii/redact": () => ({ redacted_text: REDACTED, redaction_count: 2 }),
      "/translate/stream": () => stream.response,
    });
    choose(TEXT);
    await turnOnScan();
    await click("Scan & Translate");
    await click("Redact & Translate");
    await click("Stop");
    await click("Scan & Translate");
    await screen.findByRole("button", { name: "Redact & Translate" });

    expect(to("/translate/stream", sent).map((r) => r.body.contents)).toEqual([[REDACTED]]);
  });

  test("a PDF can't be sent whole, which would skip redaction", async () => {
    choose("", "letter.pdf", "application/pdf");
    await screen.findByRole("button", { name: "Translate with Formatting" });
    await turnOnScan();

    expect(screen.queryByRole("button", { name: "Translate with Formatting" })).toBeNull();
  });
});

describe("as it arrives", () => {
  const output = () => screen.getByTestId("document-output").textContent;

  test("a long text comes piece by piece, with the breaks between them", async () => {
    const [one, two] = ["One. ".repeat(700).trim(), "Two. ".repeat(700).trim()];
    const stream = eventStream();
    const sent = fakeBackend({ "/translate/stream": () => stream.response });
    choose(`${one}\n\n${two}`);
    await click("Translate Document");
    await settle();
    expect(sent[0]!.body.contents).toEqual([one, two]);

    stream.send({ index: 0, delta: "U" }, { index: 0, delta: "no" });
    await settle();
    expect(output()).toBe("Uno");
    screen.getByText("0/2 parts");

    stream.send({ index: 1, delta: "Dos" });
    await settle();
    expect(output()).toBe("Uno\n\nDos");
    screen.getByText("1/2 parts");

    stream.send({ done: true });
    await settle();
    expect(output()).toBe("Uno\n\nDos");
    screen.getByRole("button", { name: "Copy" });
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  test("more pieces than fit in a request keep the language of the first", async () => {
    const text = "Un mot. ".repeat(27_000); // 54 pieces
    const sent = fakeBackend({
      "/translate/stream": ({ contents, sourceLanguageCode }) => {
        const stream = eventStream();
        if (!sourceLanguageCode) stream.send({ source: { code: "fr", detected: true } });
        stream.send(...contents.map((_: string, index: number) => ({ index, delta: "." })));
        stream.send({ done: true });
        return stream.response;
      },
    });
    choose(text);
    await click("Translate Document");
    await screen.findByRole("button", { name: "Copy" });

    expect(sent.map((r) => [r.body.contents.length, r.body.sourceLanguageCode])).toEqual([
      [50, undefined],
      [expect.any(Number), "fr"],
    ]);
    const pieces = sent.flatMap((r) => r.body.contents);
    expect(output()!.replace(/\s/g, "")).toBe(".".repeat(pieces.length));
  });

  test("Stop cancels, keeps what has arrived and says it isn't all", async () => {
    const stream = eventStream();
    const sent = fakeBackend({ "/translate/stream": () => stream.response });
    choose("Hello, you");
    await click("Translate Document");
    stream.send({ index: 0, delta: "Hola" });
    await screen.findByText("Hola");
    await click("Stop");

    expect(sent[0]!.signal!.aborted).toBe(true);
    stream.send({ index: 0, delta: ", tú" }, { done: true });
    await settle();
    expect(output()).toBe("Hola");
    screen.getByText(/only the first part/);
    screen.getByRole("button", { name: "Translate Again" });
  });

  test("a failure partway keeps the first part, with the reason", async () => {
    const stream = eventStream();
    fakeBackend({ "/translate/stream": () => stream.response });
    choose("Hello, you");
    await click("Translate Document");
    stream.send({ index: 0, delta: "Hola" }, { error: "The model stopped.", incomplete: true });
    await screen.findByText(/The model stopped\. This is only the first part/);
    expect(output()).toBe("Hola");
  });

  test("a formatted PDF shows its pages, then its formats", async () => {
    const stream = eventStream();
    const sent = fakeBackend({ "/translate/document/stream": () => stream.response });
    choose("", "letter.pdf", "application/pdf");
    await click("Translate with Formatting");
    stream.send({ pages: 2, source: { code: "fr", detected: true } }, { page: 1, text: "Uno\n" });
    await settle();
    expect(output()).toBe("Uno\n");
    screen.getByText("1/2 pages");

    stream.send(
      { page: 2, text: "Dos\n" },
      { done: true, plaintext: "Uno Dos", markdown: "# Uno", latex: "x", page_count: 2, block_count: 2 },
    );
    await screen.findByText("Uno Dos");
    await click("Markdown");
    screen.getByText("# Uno");
    expect(sent).toHaveLength(1);
  });
});

describe("swapping files", () => {
  const remove = () =>
    fireEvent.click(screen.getByRole("button", { name: "Remove file" }));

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

  test("dropping a file on another leaves nothing of the first to send", async () => {
    choose("First text", "first.txt");
    await screen.findByText("First text");
    const slow = deferred<string>();
    remove();
    choose(slow.promise, "second.txt");
    await settle();
    expect(screen.queryByRole("button", { name: "Translate Document" })).toBeNull();
    slow.resolve("Second text");
    await screen.findByText("Second text");
  });

  test("a scan of the old file neither shows nor translates", async () => {
    const scan = deferred<unknown>();
    const sent = fakeBackend({ "/pii/detect": () => scan.promise });
    choose(TEXT, "first.txt");
    await turnOnScan();
    await click("Scan & Translate");
    remove();
    choose("Second text", "second.txt");
    await screen.findByText("Second text");
    scan.resolve({ entities: [], degraded: false });
    await settle();

    expect(paths(sent)).toEqual(["/pii/detect"]);
    expect(screen.queryByText("Scanning for personal data...")).toBeNull();
  });

  test("a translation of the old file is cancelled", async () => {
    const reply = deferred<Response>();
    const sent = fakeBackend({ "/translate/stream": () => reply.promise });
    choose("First text", "first.txt");
    await click("Translate Document");
    remove();
    choose("Second text", "second.txt");
    await screen.findByText("Second text");
    reply.resolve(translated("Primer texto"));
    await settle();

    expect(sent[0]!.signal!.aborted).toBe(true);
    expect(screen.queryByText("Primer texto")).toBeNull();
    screen.getByRole("button", { name: "Translate Document" });
  });
});
