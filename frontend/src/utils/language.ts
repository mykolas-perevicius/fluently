/** What the server says about a source language that wasn't given. */
export interface SourceLanguage {
  code: string;
  /** False if the text didn't tell, so that `code` is an assumption. */
  detected: boolean;
}

const names = new Intl.DisplayNames(["en"], { type: "language" });

export function describeSource({ code, detected }: SourceLanguage): string {
  const name = names.of(code) ?? code;
  return detected ? `Detected: ${name}` : `Language unclear, treated as ${name}`;
}
