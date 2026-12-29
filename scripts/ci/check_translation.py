"""Check translation through nginx, the backend and the fake Ollama.

Usage: python3 scripts/ci/check_translation.py
"""

import json
import time
from http.client import HTTPConnection, HTTPResponse
from urllib.request import urlopen

TEXT = "zanzibar one two three four five"


def post(path: str, text: str) -> tuple[HTTPConnection, HTTPResponse]:
    connection = HTTPConnection("localhost", 5173, timeout=30)
    body = json.dumps({"contents": [text], "targetLanguageCode": "es"})
    connection.request("POST", path, body, {"Content-Type": "application/json"})
    reply = connection.getresponse()
    assert reply.status == 200, (reply.status, reply.read())
    return connection, reply


def next_event(reply: HTTPResponse) -> dict:
    line, blank = reply.readline(), reply.readline()
    assert line.startswith(b"data: ") and blank == b"\n", (line, blank)
    return json.loads(line.removeprefix(b"data: "))


def main() -> None:
    _, reply = post("/api/translate/", TEXT)
    assert json.load(reply) == [TEXT.upper()]
    print("plain request: ok")

    _, reply = post("/api/translate/stream", TEXT)
    source = next_event(reply)
    assert source == {"source": {"code": "en", "detected": True}}, source
    start = time.monotonic()
    received, times = "", []
    while "delta" in (event := next_event(reply)):
        received += event["delta"]
        times.append(time.monotonic() - start)
    assert event == {"done": True}
    assert received == TEXT.upper()
    # The words are 0.2 s apart. If anything collects them, they come at once.
    print("pieces arrived after", [f"{t:.1f}s" for t in times])
    assert times[-1] - times[0] > 0.5, "the reply was not streamed"

    connection, reply = post("/api/translate/stream", " ".join(["word"] * 300))
    next_event(reply)  # The language
    next_event(reply)  # The first word, so the model is at work
    reply.close()
    connection.close()
    deadline = time.monotonic() + 10
    while json.load(urlopen("http://localhost:11434/cancelled")) != 1:
        assert time.monotonic() < deadline, "the model kept going after a cancel"
        time.sleep(0.2)
    print("cancel reached the model")


if __name__ == "__main__":
    main()
