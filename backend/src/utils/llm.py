"""The connection to the model: where it goes, and whether an answer is whole."""

from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from openai import AsyncOpenAI, DefaultAsyncHttpxClient

# What Docker and Podman call the computer that runs the container
_HOST_NAMES = {"host.docker.internal", "host.containers.internal"}
# The service in docker-compose.yml. Only trusted inside a container, because
# elsewhere it would be some machine on the network that is called this.
_COMPOSE_SERVICE = "ollama"


class IncompleteAnswerError(Exception):
    """The model stopped before the end, so part of its answer is missing."""


def answer_text(response: Any) -> str:
    """The text of a finished answer. Raises if the model was cut off."""
    if getattr(response, "status", None) in ("incomplete", "failed", "cancelled"):
        raise IncompleteAnswerError
    return response.output_text


def _in_container() -> bool:
    return any(Path(p).exists() for p in ("/.dockerenv", "/run/.containerenv"))


def is_on_this_computer(base_url: str) -> bool:
    """Whether text sent to this address stays on the computer.

    Anything that isn't plainly this computer counts as another one.
    """
    try:
        host = (urlsplit(base_url).hostname or "").rstrip(".")
    except ValueError:
        return False
    if host == "localhost" or host.endswith(".localhost") or host in _HOST_NAMES:
        return True
    if host == _COMPOSE_SERVICE:
        return _in_container()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    # 0.0.0.0 as a destination means this computer as well
    return address.is_loopback or address.is_unspecified


def create_client(base_url: str, api_key: str) -> AsyncOpenAI:
    """A client that talks to this address and nowhere else.

    By default it would follow a redirect to another machine, and send even
    requests for localhost through a proxy set in HTTP_PROXY.
    """
    return AsyncOpenAI(
        base_url=base_url,
        api_key=api_key,
        max_retries=0,
        http_client=DefaultAsyncHttpxClient(
            follow_redirects=False,
            trust_env=not is_on_this_computer(base_url),
        ),
    )
