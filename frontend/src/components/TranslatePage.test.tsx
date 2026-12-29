import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { deferred, eventStream, fakeBackend } from "../test/fakeBackend";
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

test("swapping languages before there is a translation keeps the text", async () => {
  fakeBackend({ "/translate/stream": () => eventStream().response });
  fireEvent.click(screen.getByTestId("source-language-selector").querySelector("button")!);
  fireEvent.click(screen.getByRole("button", { name: /^English/ }));
  type("Hello");
  await wait(500);
  fireEvent.click(screen.getByTestId("swap-languages"));
  expect(source().value).toBe("Hello");
});
