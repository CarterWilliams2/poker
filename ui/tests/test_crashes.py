"""What the server does when a match crashes: it logs what went wrong, and tells the browser only
that it crashed."""
import json
import logging
import re
from pathlib import Path
import pytest
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect
from server.app import CRASHED, create_app
from server.engine import Match
from test_watch import receive, serving

# What the crash says, the way an error from the engine could name a card nobody has shown.
SECRET = "can't play with AS and KD"

STARTS = {"/ws/watch": {"bots": ["calling", "random"]}, "/ws/play": {"opponents": ["calling"]}}


@pytest.fixture(params=STARTS)
def path(request):
    return request.param


def read_to_the_close(browser):
    """Every message until the socket closes, and how it closed."""
    messages = []
    while True:
        try:
            messages.append(receive(browser))
        except ConnectionClosed as closed:
            return messages, closed.rcvd


def crash_a_match(path, caplog, **start):
    """What a browser hears of a match that crashes, and what the server logs about it."""
    with caplog.at_level(logging.ERROR):
        with serving(create_app(Path("no-web-app")), path) as address:
            with connect(address, proxy=None) as browser:
                browser.send(json.dumps({"type": "start", **STARTS[path], **start}))
                messages, close = read_to_the_close(browser)
    return messages, close, [record for record in caplog.records
                             if record.levelno >= logging.ERROR]


@pytest.fixture
def crashing(monkeypatch):
    """Makes every match crash as its first hand ends, with cards face down."""
    play_hand = Match.play_hand

    def crash(self):
        # A match against you would wait for your move, so that one crashes straight away.
        if all(player.name != "You" for player in self.players):
            play_hand(self)
        raise RuntimeError(SECRET)
    monkeypatch.setattr(Match, "play_hand", crash)


def test_a_crash_closes_the_socket_without_saying_what_went_wrong(path, caplog, crashing):
    messages, close, _ = crash_a_match(path, caplog, seed=5)
    assert messages[0]["type"] == "match_start"
    assert all(message["type"] != "error" for message in messages)
    assert SECRET not in json.dumps(messages)
    assert (close.code, close.reason) == (CRASHED, "")


def test_a_crash_is_logged_once_with_the_error_and_the_start_message(path, caplog, crashing):
    _, _, logged = crash_a_match(path, caplog, seed=5, chips=30)
    [record] = logged
    # uvicorn shows its own log in the terminal, and nothing else's.
    assert record.name == "uvicorn.error"
    assert str(record.exc_info[1]) == SECRET
    assert f"Exception on {path}" in record.getMessage()
    assert '"chips":30' in record.getMessage()
    assert '"seed":5' in record.getMessage()


def test_without_a_seed_the_log_has_the_one_the_server_picked(path, caplog, crashing):
    messages, _, [record] = crash_a_match(path, caplog)
    logged = re.search(r'"seed":(\d+)', record.getMessage())
    assert int(logged[1]) == messages[0]["seed"]


def test_a_crash_before_the_start_message_is_read_is_logged_too(path, caplog, monkeypatch):
    def crash(kind, text):
        raise RuntimeError(SECRET)
    monkeypatch.setattr("server.app.parse", crash)
    messages, close, [record] = crash_a_match(path, caplog)
    assert messages == []
    assert (close.code, close.reason) == (CRASHED, "")
    assert str(record.exc_info[1]) == SECRET


def test_the_server_plays_on_after_a_crash(path, caplog, monkeypatch):
    with caplog.at_level(logging.ERROR):
        with serving(create_app(Path("no-web-app")), path) as address:
            with monkeypatch.context() as patched:
                patched.setattr("server.watch.MatchReporter.play", lambda self: 1 / 0)
                with connect(address, proxy=None) as browser:
                    browser.send(json.dumps({"type": "start", **STARTS[path]}))
                    assert read_to_the_close(browser)[1].code == CRASHED
            with connect(address, proxy=None) as browser:
                browser.send(json.dumps({"type": "start", **STARTS[path]}))
                assert [receive(browser)["type"] for _ in range(2)] == ["match_start", "hand_start"]
