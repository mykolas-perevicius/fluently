"""A stand-in for Ollama: "translates" by upper-casing, one slow word at a time.

It finds the names in NAMES when asked to scan a text, and remembers every
prompt, so that a test can check what the model was given.
"""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECONDS_PER_WORD = 0.2
# Invented. What a scan finds, if the text has it with any white space.
NAMES = ["Ann Lee", "Bo Ekström"]
# A text with this word gets a finding without a value
BLANK = "blankfinding"

cancelled = 0
prompts: list[dict[str, str]] = []


def scan(text: str) -> str:
    plain = " ".join(text.split())
    found = [
        {"type": "PERSON_NAME", "value": name, "confidence": 0.9}
        for name in NAMES
        if name in plain
    ]
    if BLANK in plain:
        found.append({"type": "PERSON_NAME", "value": " ", "confidence": 0.9})
    return json.dumps(found)


class Handler(BaseHTTPRequestHandler):
    def _send(self, kind: str, body: object = None) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        if body is not None:
            self.wfile.write(json.dumps(body).encode())

    def do_GET(self) -> None:
        self._send(
            "application/json", prompts if self.path == "/prompts" else cancelled
        )

    def do_DELETE(self) -> None:
        prompts.clear()
        self._send("application/json", {})

    def do_POST(self) -> None:
        global cancelled
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))

        if self.path == "/api/show":
            self.send_error(404)  # No vision model
            return
        if self.path != "/v1/responses":
            self._send("application/json", {})
            return

        prompt: str = request["input"]
        is_scan = "personally identifiable information" in prompt
        prompts.append({"kind": "scan" if is_scan else "translate", "text": prompt})
        if is_scan:
            answer = scan(prompt.split("Text to analyze:\n", 1)[1])
        else:
            answer = prompt.split(":\n\n\n", 1)[1].upper()

        if not request.get("stream"):
            text = {"type": "output_text", "text": answer, "annotations": []}
            message = {"type": "message", "role": "assistant", "content": [text]}
            self._send("application/json", {"object": "response", "output": [message]})
            return

        self._send("text/event-stream")
        try:
            for i, word in enumerate(answer.split(" ")):
                delta = word if i == 0 else f" {word}"
                self._event({"type": "response.output_text.delta", "delta": delta})
                time.sleep(SECONDS_PER_WORD)
            self._event({"type": "response.completed", "response": {}})
        except ConnectionError:
            cancelled += 1

    def _event(self, data: dict) -> None:
        self.wfile.write(f"event: {data['type']}\ndata: {json.dumps(data)}\n\n".encode())


ThreadingHTTPServer(("", 11434), Handler).serve_forever()
