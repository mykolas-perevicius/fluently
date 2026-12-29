import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { deferred, fakeBackend } from "../test/fakeBackend";
import { TranslatePage } from "./TranslatePage";

vi.mock("../utils/pdfExtractor", () => ({ extractTextFromPdf: vi.fn() }));

const source = () => screen.getByTestId<HTMLTextAreaElement>("source-textarea");
const output = () => screen.getByTestId("translation-output").textContent;
const type = (value: string) => fireEvent.change(source(), { target: { value } });
/** Lets time pass, and everything that is due by then happen. */
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

beforeEach(() => {
  vi.useFakeTimers();
  render(<TranslatePage />);
});

test("translates once the user stops typing", async () => {
  const sent = fakeBackend({ "/translate/": () => ["Hola"] });
  type("Hel");
  await wait(400);
  type("Hello");
  await wait(499);
  expect(sent).toHaveLength(0);

  await wait(1);
  expect(sent.map((r) => r.body)).toEqual([{ contents: ["Hello"], targetLanguageCode: "es" }]);
  expect(output()).toBe("Hola");
});

test("clearing the text drops the translation on its way", async () => {
  const reply = deferred<string[]>();
  const sent = fakeBackend({ "/translate/": () => reply.promise });
  type("Hello");
  await wait(500);
  expect(output()).toBe("Translating...");

  fireEvent.click(screen.getByTitle("Clear"));
  expect(sent[0]!.signal!.aborted).toBe(true);
  expect(output()).toBe("Translation will appear here");

  reply.resolve(["Hola"]);
  await wait(2000);
  expect(output()).toBe("Translation will appear here");
  expect(sent).toHaveLength(1);
});

test("a late reply doesn't replace the translation of newer text", async () => {
  const first = deferred<string[]>();
  fakeBackend({
    "/translate/": ({ contents }) => (contents[0] === "One" ? first.promise : ["Dos"]),
  });
  type("One");
  await wait(500);
  type("Two");
  await wait(500);
  first.resolve(["Uno"]);
  await wait(0);
  expect(output()).toBe("Dos");
});

test("shows the server's reason when translation fails", async () => {
  fakeBackend({
    "/translate/": () => Response.json({ detail: "Check that Ollama is running." }, { status: 503 }),
  });
  type("Hello");
  await wait(500);
  expect(output()).toBe("Check that Ollama is running.");
});
