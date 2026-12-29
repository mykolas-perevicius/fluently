"""Tests for the connection to the model (utils/llm)."""

import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import openai
import pytest

from utils import llm
from utils.llm import create_client, is_on_this_computer


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434/v1/",
        "http://LOCALHOST:11434",
        "http://127.0.0.1:11434/v1/",
        "http://127.8.8.8/",
        "http://[::1]:11434/v1/",
        "http://0.0.0.0:11434/v1/",
        "http://host.docker.internal:11434/v1/",
    ],
)
def test_this_computer(url):
    assert is_on_this_computer(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com/v1/",
        "http://192.168.1.20:11434/v1/",
        "http://10.0.0.5:11434/v1/",
        "http://gpu-box:11434/v1/",
        "http://localhost.example.com/v1/",
        "http://localhost@example.com/v1/",
        "http://127.0.0.1.example.com/v1/",
        "http://example.com/localhost",
        "localhost:11434",
        "http://[broken",
        "",
    ],
)
def test_another_computer(url):
    assert not is_on_this_computer(url)


@pytest.mark.parametrize("in_container", [True, False])
def test_compose_service_counts_only_inside_a_container(monkeypatch, in_container):
    monkeypatch.setattr(llm, "_in_container", lambda: in_container)
    assert is_on_this_computer("http://ollama:11434/v1/") is in_container


@pytest.fixture
def server():
    """Starts servers that note what they are sent. A redirect goes to `to`."""
    running = []

    def start(to: str | None = None) -> tuple[str, list[str]]:
        received: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                size = int(self.headers["Content-Length"])
                received.append(self.rfile.read(size).decode())
                self.send_response(307 if to else 200)
                if to:
                    self.send_header("Location", to + self.path)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *_) -> None:
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        running.append(httpd)
        return f"http://127.0.0.1:{httpd.server_port}", received

    yield start
    for httpd in running:
        httpd.shutdown()
        httpd.server_close()


def _plain_client(base_url: str, api_key: str) -> openai.AsyncOpenAI:
    return openai.AsyncOpenAI(base_url=base_url, api_key=api_key, max_retries=0)


async def _ask(url: str, create=create_client) -> None:
    client = create(f"{url}/v1/", "key")
    try:
        await client.responses.create(model="m", input="Ann Lee")
    finally:
        await client.close()


async def test_text_for_this_computer_skips_the_proxy(server, monkeypatch):
    model, at_model = server()
    proxy, at_proxy = server()
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, proxy)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)

    await _ask(model)
    assert "Ann Lee" in at_model[0]
    assert at_proxy == []

    # Why create_client() is needed
    await _ask(model, _plain_client)
    assert "Ann Lee" in at_proxy[0]


async def test_a_redirect_is_not_followed(server):
    elsewhere, at_elsewhere = server()
    model, at_model = server(to=elsewhere)

    with pytest.raises(openai.APIStatusError):
        await _ask(model)
    assert len(at_model) == 1
    assert at_elsewhere == []

    # Why create_client() is needed
    await _ask(model, _plain_client)
    assert "Ann Lee" in at_elsewhere[0]
