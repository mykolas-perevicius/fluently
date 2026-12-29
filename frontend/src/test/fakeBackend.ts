import { vi } from "vitest";

/* eslint-disable-next-line @typescript-eslint/no-explicit-any --
   Tests look into the JSON they expect, whatever its shape */
type Json = any;

export interface SentRequest {
  path: string;
  body: Json;
  signal?: AbortSignal | null;
}

/** Answers with JSON, or with the Response it returns. May be slow, or throw. */
export type Route = (body: Json) => unknown;

/**
 * Replaces fetch with a backend that answers per path, and returns the list of
 * requests it has received so far. Like fetch, it gives up when aborted.
 */
export function fakeBackend(routes: Record<string, Route>): SentRequest[] {
  const sent: SentRequest[] = [];

  vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
    const path = url.replace(/^\/api/, "");
    const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    const { signal } = init;
    sent.push({ path, body, signal });

    const route = routes[path];
    if (!route) return new Response("Not Found", { status: 404 });

    const aborted = new Promise<never>((_, reject) => {
      signal?.addEventListener("abort", () =>
        reject(new DOMException("Aborted", "AbortError")),
      );
    });
    const reply = await Promise.race([route(body), aborted]);
    return reply instanceof Response ? reply : Response.json(reply);
  });

  return sent;
}

/** A promise to settle by hand, for replies that arrive late. */
export function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

/** A finished reply from /translate/stream. */
export function translated(...texts: string[]): Response {
  const stream = eventStream();
  stream.send(...texts.map((delta, index) => ({ index, delta })), { done: true });
  stream.close();
  return stream.response;
}

/** A reply from /translate/stream, sent piece by piece. */
export function eventStream() {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c;
    },
  });
  const encoder = new TextEncoder();

  return {
    response: new Response(body, { headers: { "Content-Type": "text/event-stream" } }),
    send(...events: object[]) {
      const text = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");
      controller.enqueue(encoder.encode(text));
    },
    sendBytes: (bytes: Uint8Array) => controller.enqueue(bytes),
    close: () => controller.close(),
  };
}
