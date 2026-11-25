"""Small client for the public TVmaze API (https://www.tvmaze.com/api). No key needed.

Three things make it polite and robust:
  * one requests.Session (re-uses the connection, sends the same User-Agent every time)
  * a rate limiter: at most 2 calls per second, far below TVmaze's limit of 20 per 10 seconds
  * retries with backoff for network errors, 5xx and 429 ("slow down"), at most 3 tries

The session and the sleep function can be injected, so the tests run with a fake session
and never touch the network (and never actually wait).
Data from TVmaze.com, licensed CC BY-SA.
"""

import time

import requests

BASE_URL = "https://api.tvmaze.com"
# A generic User-Agent on purpose: no personal data is sent to a third party.
USER_AGENT = "APAIF-coursework/1.0 (educational)"
TIMEOUT_SECONDS = 10
MIN_SECONDS_BETWEEN_CALLS = 0.5  # = at most 2 calls per second
MAX_TRIES = 3


class TVmazeError(Exception):
    """The API could not give an answer (after retries, or a client error we cannot fix by retrying)."""


class TVmazeClient:
    def __init__(self, session=None, sleep=time.sleep, clock=time.monotonic):
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = USER_AGENT
        self.session = session
        self._sleep = sleep
        self._clock = clock
        self._last_call = None  # time of the previous call, for the rate limiter

    def _wait_for_turn(self) -> None:
        """Sleep just long enough so two calls are never closer than MIN_SECONDS_BETWEEN_CALLS."""
        if self._last_call is not None:
            wait = MIN_SECONDS_BETWEEN_CALLS - (self._clock() - self._last_call)
            if wait > 0:
                self._sleep(wait)
        self._last_call = self._clock()

    def _get(self, path: str):
        """GET one path and return the decoded JSON, or None if the API says 404.

        Retries network errors, 5xx and 429; any other error status raises TVmazeError at once.
        """
        url = BASE_URL + path
        last_problem = "unknown problem"
        for attempt in range(1, MAX_TRIES + 1):
            self._wait_for_turn()
            try:
                response = self.session.get(url, timeout=TIMEOUT_SECONDS)
            except requests.RequestException as error:  # timeout, connection reset, no internet ...
                last_problem = f"network error: {error}"
            else:
                if response.status_code == 404:
                    return None
                if response.status_code == 429 or response.status_code >= 500:
                    last_problem = f"HTTP {response.status_code}"
                    # Honour the server's own advice if it gives one, otherwise back off below.
                    retry_after = response.headers.get("Retry-After", "")
                    if retry_after.isdigit() and attempt < MAX_TRIES:
                        self._sleep(int(retry_after))
                        continue
                elif response.status_code >= 400:
                    raise TVmazeError(f"HTTP {response.status_code} for {url}")
                else:
                    return response.json()
            if attempt < MAX_TRIES:
                self._sleep(2 ** attempt)  # 2 s, then 4 s
        raise TVmazeError(f"{url} failed after {MAX_TRIES} tries ({last_problem})")

    def get_shows_page(self, page: int) -> list | None:
        """One page (240 shows) of the full show index. None past the last page (404): the builder's stop signal."""
        return self._get(f"/shows?page={page}")

    def get_show_details(self, show_id: int) -> dict:
        """The show plus all its cast and episodes in one call (embedded)."""
        details = self._get(f"/shows/{show_id}?embed[]=cast&embed[]=episodes")
        if details is None:
            raise TVmazeError(f"show {show_id} not found")
        return details

    def get_akas(self, show_id: int) -> list:
        """Alternative titles of a show (used to hide the name in the summary). Empty list if none."""
        return self._get(f"/shows/{show_id}/akas") or []


# One shared client for the app, created on first use so importing this module costs nothing.
# The module-level functions below make `import tvmaze_api` usable wherever a client is expected.
_default_client = None


def default_client() -> TVmazeClient:
    global _default_client
    if _default_client is None:
        _default_client = TVmazeClient()
    return _default_client


def get_shows_page(page: int) -> list | None:
    return default_client().get_shows_page(page)


def get_show_details(show_id: int) -> dict:
    return default_client().get_show_details(show_id)


def get_akas(show_id: int) -> list:
    return default_client().get_akas(show_id)
