import { expect, test } from "vitest";
import { splitText } from "./splitText";

const cases: [string, string][] = [
  ["nothing", ""],
  ["a short text", "  Hello.\n"],
  ["sentences", "One two three. ".repeat(1000)],
  ["paragraphs", `${"One two three.\n\n".repeat(900)}end`],
  ["no sentences", "word ".repeat(3000)],
  ["Japanese", "これは文です。".repeat(2000)],
  ["one long word", "x".repeat(10_001)],
  ["emoji", "😀".repeat(5000)],
  ["emoji out of step", `x${"😀".repeat(5000)}`],
  ["a wide gap", `a${" ".repeat(9000)}b`],
  ["a wide end", `a${"\n".repeat(9000)}`],
];

test.each(cases)("%s", (_, text) => {
  const pieces = splitText(text);
  expect(pieces.map((p) => p.text + p.after).join("")).toBe(text);
  for (const { text: piece } of pieces) {
    expect(piece.length).toBeLessThanOrEqual(5000);
    // Half an emoji can't be sent
    expect(piece).not.toMatch(/[\ud800-\udbff]$|^[\udc00-\udfff]/);
    if (text) expect(piece.trim()).not.toBe("");
  }
});

test("cuts at the end of a sentence", () => {
  const pieces = splitText("One two three. ".repeat(1000));
  expect(pieces.length).toBeGreaterThan(3);
  for (const { text } of pieces) expect(text.endsWith(".")).toBe(true);
});
