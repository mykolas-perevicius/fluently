export interface Piece {
  text: string;
  /** The white space between this piece and the next, for joining translations. */
  after: string;
}

/** The API takes at most 5,000 characters per text. */
const MAX_PIECE = 4000;

/** Best at the end of a paragraph, then of a sentence or line, then of a word. */
const BREAKS = [/\n\s*\n/g, /[.!?](?=\s)|[。！？]|\n/g, /\s/g];

function findCut(text: string): number {
  const slice = text.slice(0, MAX_PIECE);
  for (const pattern of BREAKS) {
    let cut = 0;
    for (const match of slice.matchAll(pattern)) cut = (match.index ?? 0) + match[0].length;
    if (cut > MAX_PIECE * 0.3) return cut;
  }
  // Don't cut a character in half (an emoji is two units long)
  const last = slice.charCodeAt(MAX_PIECE - 1);
  return last >= 0xd800 && last <= 0xdbff ? MAX_PIECE - 1 : MAX_PIECE;
}

/**
 * Splits a text of any length into pieces the API accepts. Put together, the
 * pieces and what comes after them are the text again.
 */
export function splitText(text: string): Piece[] {
  if (text.length <= MAX_PIECE) return [{ text, after: "" }];

  const pieces: Piece[] = [];
  let rest = text;
  while (rest) {
    const cut = rest.length <= MAX_PIECE ? rest.length : findCut(rest);
    const piece = rest.slice(0, cut).trimEnd();
    const after = /^\s*/.exec(rest.slice(piece.length))![0];
    const last = pieces[pieces.length - 1];
    if (piece || !last) pieces.push({ text: piece, after });
    else last.after += after;
    rest = rest.slice(piece.length + after.length);
  }
  // Only when the text begins with a lot of white space
  return pieces[0]!.text ? pieces : pieces.slice(1);
}
