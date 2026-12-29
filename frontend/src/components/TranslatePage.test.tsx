import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { deferred, eventStream, fakeBackend, translated } from "../test/fakeBackend";
import { TranslatePage } from "./TranslatePage";

vi.mock("../utils/pdfExtractor", () => ({ extractTextFromPdf: vi.fn() }));

const source = () => screen.getByTestId<HTMLTextAreaElement>("source-textarea");
const output = () => screen.getByTestId("translation-output").textContent;
const type = (value: string) => fireEvent.change(source(), { target: { value } });
/** Lets time pass, and everything that is due by then happen. */
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

const EMPTY = "Translation will appear here";

beforeEach(() => {
  vi.useFakeTimers();
  render(<TranslatePage />);
});

describe("streaming", () => {
  test("shows the translation as it arrives", async () => {
    const stream = eventStream();
    const sent = fakeBackend({ "/translate/stream": () => stream.response });
    type("Hel");
    await wait(400);
    type("Hello, you");
    await wait(499);
    expect(sent).toHaveLength(0);
    await wait(1);
    expect(sent.map((r) => r.body)).toEqual([
      { contents: ["Hello, you"], targetLanguageCode: "es" },
    ]);
    expect(output()).toBe("Translating...");

    stream.send({ index: 0, delta: "Hola" });
    await wait(1);
    expect(output()).toBe("Hola");
    expect(screen.queryByTestId("copy-button")).toBeNull();

    stream.send({ index: 0, delta: "," }, { index: 0, delta: " tú" });
    await wait(1);
    expect(output()).toBe("Hola, tú");

    stream.send({ done: true });
    await wait(1);
    expect(output()).toBe("Hola, tú");
    screen.getByTestId("copy-button");
    expect(screen.queryByTestId("stop-button")).toBeNull();
    expect(sent).toHaveLength(1);
  });

  test("copes with chunks that end inside an event or a character", async () => {
    const stream = eventStream();
    fakeBackend({ "/translate/stream": () => stream.response });
    type("Hello");
    await wait(500);

    const bytes = new TextEncoder().encode('data: {"index":0,"delta":"こんにちは"}\n\ndata: {"done":true}\n\n');
    for (const byte of bytes) stream.sendBytes(new Uint8Array([byte]));
    await wait(1);
    expect(output()).toBe("こんにちは");
    screen.getByTestId("copy-button");
  });

  test("Stop cancels, and keeps what has arrived", async () => {
    const stream = eventStream();
    const sent = fakeBackend({ "/translate/stream": () => stream.response });
    type("Hello, you");
    await wait(500);
    stream.send({ index: 0, delta: "Hola" });
    await wait(1);

    fireEvent.click(screen.getByTestId("stop-button"));
    expect(sent[0]!.signal!.aborted).toBe(true);
    stream.send({ index: 0, delta: ", tú" }, { done: true });
    await wait(2000);

    expect(output()).toBe("Hola");
    screen.getByTestId("copy-button");
    expect(sent).toHaveLength(1);
  });

  test("Stop during the pause after an edit sends nothing more", async () => {
    const stream = eventStream();
    const sent = fakeBackend({ "/translate/stream": () => stream.response });
    type("Hello");
    await wait(500);
    type("Hello, you");
    fireEvent.click(screen.getByTestId("stop-button"));
    await wait(2000);

    expect(sent).toHaveLength(1);
    expect(output()).toBe(EMPTY);
  });

  test("clearing the text drops the translation on its way", async () => {
    const stream = eventStream();
    const sent = fakeBackend({ "/translate/stream": () => stream.response });
    type("Hello, you");
    await wait(500);
    stream.send({ index: 0, delta: "Hola" });
    await wait(1);

    fireEvent.click(screen.getByTitle("Clear"));
    expect(sent[0]!.signal!.aborted).toBe(true);
    expect(output()).toBe(EMPTY);

    stream.send({ index: 0, delta: ", tú" }, { done: true });
    await wait(2000);
    expect(output()).toBe(EMPTY);
    expect(sent).toHaveLength(1);
  });

  test("a late piece doesn't end up in the translation of newer text", async () => {
    const [first, second] = [eventStream(), eventStream()];
    fakeBackend({
      "/translate/stream": ({ contents }) =>
        (contents[0] === "One" ? first : second).response,
    });
    type("One");
    await wait(500);
    type("Two");
    await wait(500);
    second.send({ index: 0, delta: "Dos" });
    first.send({ index: 0, delta: "Uno" }, { done: true });
    await wait(1);
    expect(output()).toBe("Dos");
  });
});

describe("falling back to the plain request", () => {
  const cases: [string, () => unknown][] = [
    ["the backend has no such endpoint", () => new Response("Not Found", { status: 404 })],
    [
      "the model stops partway",
      () => {
        const stream = eventStream();
        stream.send({ index: 0, delta: "Ho" }, { error: "The model reported an error." });
        return stream.response;
      },
    ],
    [
      "the connection ends early",
      () => {
        const stream = eventStream();
        stream.send({ index: 0, delta: "Ho" });
        stream.close();
        return stream.response;
      },
    ],
  ];

  test.each(cases)("when %s", async (_, reply) => {
    const sent = fakeBackend({
      "/translate/stream": reply,
      "/translate/": () => ["Hola"],
    });
    type("Hello");
    await wait(500);
    await wait(1);

    expect(sent.map((r) => r.path)).toEqual(["/translate/stream", "/translate/"]);
    expect(sent[1]!.body).toEqual(sent[0]!.body);
    expect(output()).toBe("Hola");
  });

  test("clearing the text drops that one too", async () => {
    const reply = deferred<string[]>();
    const sent = fakeBackend({ "/translate/": () => reply.promise });
    type("Hello");
    await wait(500);
    await wait(1);
    fireEvent.click(screen.getByTitle("Clear"));
    reply.resolve(["Hola"]);
    await wait(2000);

    expect(sent[1]!.signal!.aborted).toBe(true);
    expect(output()).toBe(EMPTY);
  });

  test("shows the server's reason when that fails as well", async () => {
    fakeBackend({
      "/translate/": () =>
        Response.json({ detail: "Check that Ollama is running." }, { status: 503 }),
    });
    type("Hello");
    await wait(500);
    await wait(1);
    expect(output()).toBe("Check that Ollama is running.");
  });
});

test("a text the model cut off stays, with the reason, and isn't asked for again", async () => {
  const stream = eventStream();
  const sent = fakeBackend({ "/translate/stream": () => stream.response });
  type("Hello, you");
  await wait(500);
  stream.send({ index: 0, delta: "Hola" }, { error: "Part is missing.", incomplete: true });
  await wait(1);
  expect(output()).toBe("Part is missing.Hola");
  expect(sent).toHaveLength(1);
});

test("a text of any length is taken, and sent in pieces that fit", async () => {
  const sent = fakeBackend({
    "/translate/stream": ({ contents }) => translated(...contents.map(() => "x")),
  });
  const text = "Many words here. ".repeat(1000);
  type(text);
  await wait(500);
  await wait(1);
  expect(source().value).toBe(text);
  const { contents } = sent[0]!.body;
  expect(contents.length).toBeGreaterThan(4);
  expect(contents.every((c: string) => c.length <= 5000)).toBe(true);
  expect(contents.join(" ")).toBe(text.trim());
  screen.getByText("17,000 characters");
});

describe("detected language", () => {
  test.each([
    [{ code: "fr", detected: true }, "Detected: French"],
    [{ code: "en", detected: false }, "Language unclear, treated as English"],
  ])("%o", async (detected, label) => {
    const stream = eventStream();
    fakeBackend({ "/translate/stream": () => stream.response });
    type("Bonjour");
    await wait(500);
    stream.send({ source: detected }, { index: 0, delta: "Hola" }, { done: true });
    await wait(1);
    expect(screen.getByTestId("detected-language").textContent).toBe(label);
    expect(output()).toBe("Hola");

    fireEvent.click(screen.getByTitle("Clear"));
    expect(screen.queryByTestId("detected-language")).toBeNull();
  });
});

describe("with the scan on", () => {
  const TEXT = "Ann Lee called.";
  const NAME = { type: "PERSON_NAME", value: "Ann Lee", start: 0, end: 7, confidence: 0.9, source: "llm" };
  const REDACTED = "[PERSON_NAME] called.";
  const turnOnScan = () =>
    fireEvent.click(screen.getByRole("switch", { name: "Scan for personal data first" }));
  const click = async (name: string) => {
    fireEvent.click(screen.getByRole("button", { name }));
    // The reply, the state it leads to, the request that follows, its reply
    for (let i = 0; i < 4; i++) await wait(1);
  };
  /** Everything that was asked to be translated. */
  const toTranslate = (sent: ReturnType<typeof fakeBackend>) =>
    sent.filter((r) => r.path.startsWith("/translate")).flatMap((r) => r.body.contents);

  const backend = () =>
    fakeBackend({
      "/pii/detect": ({ text }) => ({
        entities: text.includes("Ann Lee") ? [NAME] : [],
        degraded: false,
      }),
      "/pii/redact": () => ({ redacted_text: REDACTED, redaction_count: 1 }),
      "/translate/stream": ({ contents }) => translated(`ES ${contents[0]}`),
    });

  test("it is off until asked for", () => {
    expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe("false");
  });

  test("typing sends nothing, and only the approved text is translated", async () => {
    const sent = backend();
    turnOnScan();
    type(TEXT);
    await wait(5000);
    expect(toTranslate(sent)).toEqual([]);

    await click("Scan & Translate");
    expect(toTranslate(sent)).toEqual([]);
    await click("Redact & Translate");
    expect(output()).toBe(`ES ${REDACTED}`);
    expect(toTranslate(sent)).toEqual([REDACTED]);
  });

  test("switching it on within the pause after typing is in time", async () => {
    const sent = backend();
    type(TEXT);
    await wait(499);
    turnOnScan();
    await wait(5000);
    expect(toTranslate(sent)).toEqual([]);
  });

  test("an edit takes the approval back", async () => {
    const sent = backend();
    turnOnScan();
    type(TEXT);
    await click("Scan & Translate");
    await click("Redact & Translate");
    type(`${TEXT} So did Bo Ek.`);
    await wait(5000);
    expect(output()).toBe("Nothing is translated until you scan the text");
    expect(toTranslate(sent)).toEqual([REDACTED]);
  });

  test("an edit while the scan runs drops its result", async () => {
    const reply = deferred<unknown>();
    const sent = fakeBackend({ "/pii/detect": () => reply.promise });
    turnOnScan();
    type("Hello");
    await click("Scan & Translate");
    type("Hello, Ann Lee");
    reply.resolve({ entities: [], degraded: false });
    await wait(5000);
    expect(toTranslate(sent)).toEqual([]);
    screen.getByRole("button", { name: "Scan & Translate" });
  });

  test("another target language gets the redacted text too", async () => {
    const sent = backend();
    turnOnScan();
    type(TEXT);
    await click("Scan & Translate");
    await click("Redact & Translate");
    fireEvent.click(screen.getByTestId("target-language-selector").querySelector("button")!);
    fireEvent.click(screen.getByRole("button", { name: "German" }));
    await wait(5000);
    expect(toTranslate(sent)).toEqual([REDACTED, REDACTED]);
  });

  test("a failed stream asks again with the redacted text", async () => {
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [NAME], degraded: false }),
      "/pii/redact": () => ({ redacted_text: REDACTED, redaction_count: 1 }),
      "/translate/": () => ["Plain"],
    });
    turnOnScan();
    type(TEXT);
    await click("Scan & Translate");
    await click("Redact & Translate");
    await wait(1);
    expect(output()).toBe("Plain");
    expect(toTranslate(sent)).toEqual([REDACTED, REDACTED]);
  });

  test("after Stop, scanning the same text translates it again", async () => {
    const stream = eventStream();
    const sent = fakeBackend({
      "/pii/detect": () => ({ entities: [], degraded: false }),
      "/translate/stream": () => stream.response,
    });
    turnOnScan();
    type("Hello");
    await click("Scan & Translate");
    fireEvent.click(screen.getByTestId("stop-button"));
    await click("Scan & Translate");
    expect(toTranslate(sent)).toEqual(["Hello", "Hello"]);
  });

  test("a failed scan translates nothing and says so", async () => {
    const sent = fakeBackend({});
    turnOnScan();
    type(TEXT);
    await click("Scan & Translate");
    expect(screen.getByRole("alert").textContent).toContain("so nothing was translated");
    expect(toTranslate(sent)).toEqual([]);
  });

  test("the switch for documents survives a change of tabs", async () => {
    fakeBackend({});
    fireEvent.click(screen.getByTestId("tab-document"));
    const input = document.querySelector("input[type=file]")!;
    const file = new File([""], "a.txt", { type: "text/plain" });
    file.text = async () => TEXT;
    fireEvent.change(input, { target: { files: [file] } });
    await wait(1);
    turnOnScan();
    fireEvent.click(screen.getByTestId("tab-text"));
    fireEvent.click(screen.getByTestId("tab-document"));
    expect(screen.getByRole("switch").getAttribute("aria-checked")).toBe("true");
  });
});

test("swapping languages before there is a translation keeps the text", async () => {
  fakeBackend({ "/translate/stream": () => eventStream().response });
  fireEvent.click(screen.getByTestId("source-language-selector").querySelector("button")!);
  fireEvent.click(screen.getByRole("button", { name: /^English/ }));
  type("Hello");
  await wait(500);
  fireEvent.click(screen.getByTestId("swap-languages"));
  expect(source().value).toBe("Hello");
});
