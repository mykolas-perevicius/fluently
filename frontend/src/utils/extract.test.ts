import { expect, test, vi } from "vitest";

// PDF.js needs a real browser
vi.mock("pdfjs-dist", () => ({ getDocument: vi.fn(), GlobalWorkerOptions: {} }));

const { extractDocument } = await import("./documentExtractor");
const { joinLines } = await import("./pdfExtractor");

test("HTML: neighbouring cells and paragraphs don't run together", async () => {
  const html = `<style>p {}</style><table><tr><td>Ann</td><td>Lee</td></tr></table>
    <p>Hello <b>Jo</b>hn</p><p>Bye<br>now</p><script>var x</script>`;
  const file = new File([""], "a.html", { type: "text/html" });
  file.text = async () => html;
  const { text } = await extractDocument(file);
  expect(text.split(/\n+/).map((line) => line.trim()).filter(Boolean)).toEqual([
    "Ann",
    "Lee",
    "Hello John",
    "Bye",
    "now",
  ]);
});

test("PDF: a paragraph is one line again", () => {
  expect(joinLines("Signed by Ann\nLee on Monday.\nThe end\n\nNext")).toBe(
    "Signed by Ann Lee on Monday.\nThe end\n\nNext",
  );
  expect(joinLines("Ann Smi-\nth")).toBe("Ann Smi-\nth");
});
