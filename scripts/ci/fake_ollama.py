"""A stand-in for Ollama: "translates" by upper-casing, one slow word at a time."""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECONDS_PER_WORD = 0.2
cancelled = 0


class Handler(BaseHTTPRequestHandler):
    def _send(self, kind: str, body: object = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        if body is not None:
            self.wfile.write(json.dumps(body).encode())

    def do_GET(self) -> None:
        self._send("application/json", cancelled)

    def do_POST(self) -> None:
        global cancelled
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))

        if self.path == "/api/show":
            self.send_error(404)  # No vision model
            return
        if self.path != "/v1/responses":
            self._send("application/json", {})
            return

        words = request["input"].rsplit("\n", 1)[-1].upper().split(" ")
        if not request.get("stream"):
            text = {"type": "output_text", "text": " ".join(words), "annotations": []}
            message = {"type": "message", "role": "assistant", "content": [text]}
            self._send("application/json", {"object": "response", "output": [message]})
            return

        self._send("text/event-stream")
        try:
            for i, word in enumerate(words):
                delta = word if i == 0 else f" {word}"
                self._event({"type": "response.output_text.delta", "delta": delta})
                time.sleep(SECONDS_PER_WORD)
            self._event({"type": "response.completed", "response": {}})
        except ConnectionError:
            cancelled += 1

    def _event(self, data: dict) -> None:
        self.wfile.write(f"event: {data['type']}\ndata: {json.dumps(data)}\n\n".encode())


ThreadingHTTPServer(("", 11434), Handler).serve_forever()
