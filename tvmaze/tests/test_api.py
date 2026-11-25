"""tvmaze_api.py with a fake session: no network, and the fake sleep records waits instead of waiting."""

import pytest
import requests

import tvmaze_api
from tvmaze_api import TVmazeClient, TVmazeError


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload


class FakeSession:
    """Hands out the prepared answers one by one (an Exception in the list is raised instead)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.urls = []

    def get(self, url, timeout):
        self.urls.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def make_client(*answers):
    waits = []
    session = FakeSession(*answers)
    # A clock frozen at 0 makes the rate limiter think every call is "just now", so it always sleeps.
    client = TVmazeClient(session=session, sleep=waits.append, clock=lambda: 0.0)
    return client, session, waits


def test_shows_page_returns_the_list_and_uses_the_page_url():
    client, session, _ = make_client(FakeResponse(200, [{"id": 1}]))
    assert client.get_shows_page(3) == [{"id": 1}]
    assert session.urls == ["https://api.tvmaze.com/shows?page=3"]


def test_shows_page_404_means_no_more_pages():
    client, _, _ = make_client(FakeResponse(404))
    assert client.get_shows_page(999) is None


def test_details_asks_for_cast_and_episodes_embedded():
    client, session, _ = make_client(FakeResponse(200, {"id": 169}))
    assert client.get_show_details(169) == {"id": 169}
    assert session.urls == ["https://api.tvmaze.com/shows/169?embed[]=cast&embed[]=episodes"]


def test_details_of_unknown_show_raises():
    client, _, _ = make_client(FakeResponse(404))
    with pytest.raises(TVmazeError):
        client.get_show_details(1)


def test_akas_404_gives_empty_list():
    client, _, _ = make_client(FakeResponse(404))
    assert client.get_akas(1) == []


def test_retries_a_server_error_then_succeeds():
    client, session, waits = make_client(FakeResponse(503), FakeResponse(200, [1, 2]))
    assert client.get_akas(5) == [1, 2]
    assert len(session.urls) == 2
    assert 2 in waits  # backoff of 2 s before the second try


def test_retries_a_network_error():
    client, session, _ = make_client(requests.ConnectionError("boom"), FakeResponse(200, []))
    assert client.get_shows_page(0) == []
    assert len(session.urls) == 2


def test_429_waits_as_long_as_the_server_asks():
    client, _, waits = make_client(FakeResponse(429, headers={"Retry-After": "7"}), FakeResponse(200, [9]))
    assert client.get_akas(5) == [9]
    assert 7 in waits


def test_gives_up_after_three_tries():
    client, session, _ = make_client(FakeResponse(500), FakeResponse(500), FakeResponse(500))
    with pytest.raises(TVmazeError):
        client.get_shows_page(0)
    assert len(session.urls) == 3


def test_other_client_errors_are_not_retried():
    client, session, _ = make_client(FakeResponse(400))
    with pytest.raises(TVmazeError):
        client.get_shows_page(0)
    assert len(session.urls) == 1


def test_rate_limiter_spaces_calls_half_a_second_apart():
    client, _, waits = make_client(FakeResponse(200, []), FakeResponse(200, []))
    client.get_shows_page(0)
    assert waits == []  # the very first call needs no wait
    client.get_shows_page(1)
    assert waits == [0.5]


def test_default_session_has_generic_user_agent():
    client = TVmazeClient()
    assert client.session.headers["User-Agent"] == tvmaze_api.USER_AGENT
    assert "@" not in tvmaze_api.USER_AGENT  # no e-mail address or other personal data
