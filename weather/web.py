"""Fetches from the providers' addresses."""

import time
import urllib.request
from collections.abc import Callable
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode

type Get = Callable[[str], bytes]

SERVER_ERROR = 500
TRIES = 3


def get(url: str, form: dict[str, str] | None = None, token: str = "") -> bytes:
    """Fetch one address. The providers often let a connection hang, so try again."""
    request = urllib.request.Request(  # noqa: S310, every address is fixed in sources/
        url,
        data=urlencode(form).encode() if form else None,
        headers={"User-Agent": "weather-feed"},
    )
    if token:
        # why: not sent on if the provider passes us to another address.
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    for left in reversed(range(TRIES)):
        try:
            with urllib.request.urlopen(request, timeout=10) as reply:  # noqa: S310
                return reply.read()
        except (OSError, HTTPException) as error:
            refused = isinstance(error, HTTPError) and error.code < SERVER_ERROR
            if refused or not left:
                raise
        time.sleep(2)
    raise AssertionError
