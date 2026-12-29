"""Check that a running frontend serves the page and everything the page loads.

Usage: python3 scripts/ci/check_frontend.py http://localhost:5173
"""

import re
import sys
import time
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import urlopen


def fetch(url: str) -> tuple[str, bytes]:
    with urlopen(url, timeout=10) as reply:
        return reply.headers.get_content_type(), reply.read()


def wait_for(url: str) -> None:
    for _ in range(20):
        try:
            urlopen(url, timeout=2).close()
            return
        except (URLError, ConnectionError):
            time.sleep(0.5)
    sys.exit(f"{url} is not answering")


def check(url: str, *expected_types: str) -> str:
    """Fetch url, check its type and return its text."""
    kind, body = fetch(url)
    print(f"{kind:24} {len(body):>8} {url}")
    # The server answers unknown paths with the page itself, so a missing file
    # shows up as text/html
    assert kind in expected_types, f"{url} is {kind}, expected {expected_types}"
    return body.decode("utf-8", "replace")


def main(base: str) -> None:
    wait_for(base)
    page = check(base, "text/html")
    assert 'id="root"' in page

    loaded = re.findall(r'<(?:script|link)[^>]+(?:src|href)="([^"]+)"', page)
    assert all(path.startswith("/") for path in loaded), f"outside files: {loaded}"

    scripts = [urljoin(base, p) for p in loaded if p.endswith(".js")]
    styles = [urljoin(base, p) for p in loaded if p.endswith(".css")]
    assert scripts and styles, loaded

    code = "".join(
        check(s, "application/javascript", "text/javascript") for s in scripts
    )
    # Browsers refuse a module worker that has any other type
    workers = set(re.findall(r"/assets/pdf\.worker[^\"'`]*\.mjs", code))
    assert workers, "no PDF worker in the script"
    for worker in workers:
        check(urljoin(base, worker), "text/javascript")

    for style in styles:
        fonts = re.findall(r"url\([\"']?([^)\"']+)", check(style, "text/css"))
        fonts = [f for f in fonts if not f.startswith("data:")]
        assert fonts, "no fonts in the stylesheet"
        assert all(f.startswith("/") for f in fonts), "a font comes from outside"
        check(urljoin(base, fonts[0]), "font/woff2")


if __name__ == "__main__":
    main(sys.argv[1])
