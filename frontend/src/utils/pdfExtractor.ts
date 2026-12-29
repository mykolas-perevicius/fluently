import { getDocument, GlobalWorkerOptions } from "pdfjs-dist";
import type { TextItem } from "pdfjs-dist/types/src/display/api";

// Use the bundled worker from pdfjs-dist
GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.mjs",
  import.meta.url,
).toString();

/**
 * Joins lines that go on, as a paragraph does. A break after a sentence stays,
 * and so does one after a hyphen, which may be inside a name.
 */
export function joinLines(text: string): string {
  return text.replace(/([^\s.!?:;。！？\-\u2010\u00ad])\n(?=\S)/g, "$1 ");
}

export async function extractTextFromPdf(file: File): Promise<string> {
  const arrayBuffer = await file.arrayBuffer();
  const pdf = await getDocument({ data: arrayBuffer }).promise;

  const pages: string[] = [];
  for (let i = 1; i <= pdf.numPages; i++) {
    const page = await pdf.getPage(i);
    const content = await page.getTextContent();
    // Items can end inside a word, and spaces are items of their own. A space
    // between all of them would break up names, and hide them from the scan.
    const pageText = content.items
      .filter((item): item is TextItem => "str" in item)
      .map((item) => item.str + (item.hasEOL ? "\n" : ""))
      .join("");
    if (pageText.trim()) {
      pages.push(joinLines(pageText.trim()));
    }
  }

  return pages.join("\n\n");
}
