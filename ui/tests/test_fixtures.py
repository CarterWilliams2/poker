import json
from pathlib import Path
import pytest
from server.engine import MAX_PLAYERS, MIN_PLAYERS
from server.fixtures import FOLDER, PLAY_SAMPLES, SAMPLES, record_play, write

PROTOCOL = Path(__file__).resolve().parents[1] / "PROTOCOL.md"


def sample(name):
    return json.loads((FOLDER / f"{name}.json").read_text())


def test_the_samples_are_what_the_server_sends(tmp_path):
    write(tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        path.name for path in FOLDER.glob("*.json"))
    for name in [*SAMPLES, *PLAY_SAMPLES]:
        assert (tmp_path / f"{name}.json").read_text() == (FOLDER / f"{name}.json").read_text(), (
            f"ui/fixtures/{name}.json doesn't match what the server sends. If you changed a "
            "message on purpose, update ui/PROTOCOL.md, then run python -m server.fixtures from "
            "ui/. If you changed how the engine plays, the UI team needs to do that once this "
            "merges.")


def test_the_heads_up_sample_has_every_kind_of_message():
    messages = sample("heads-up")
    assert {message["type"] for message in messages} == {
        "match_start", "hand_start", "action", "street", "showdown", "returned", "pot", "busted",
        "match_over"}
    assert {message["action"] for message in messages if message["type"] == "action"} == {
        "fold", "check", "call", "raise"}
    assert {message["street"] for message in messages if message["type"] == "street"} == {
        "flop", "turn", "river"}
    assert len(messages[0]["table"]["seats"]) == 2


def test_the_split_pot_sample_has_a_split_with_an_odd_chip():
    assert any(message["type"] == "pot" and len(message["winners"]) > 1
               and message["amount"] % len(message["winners"]) > 0
               for message in sample("split-pot"))


def test_the_full_table_sample_has_a_side_pot_and_two_players_busting_at_once():
    messages = sample("full-table")
    assert len(messages[0]["table"]["seats"]) == 8
    pots = []
    busts = []
    side_pot = two_busted = False
    for message in messages:
        if message["type"] == "hand_start":
            pots, busts = [], []
        elif message["type"] == "pot":
            pots.append(message["winners"])
            side_pot = side_pot or any(winners != pots[0] for winners in pots)
        elif message["type"] == "busted":
            busts.append(message["name"])
            two_busted = two_busted or len(busts) > 1
    assert side_pot and two_busted


def test_the_full_table_sample_gives_back_a_bet_before_dealing_the_rest_of_the_board():
    messages = sample("full-table")
    assert any(message["type"] == "returned" and following["type"] == "street"
               for message, following in zip(messages, messages[1:]))
    assert max(len(message.get("hands", [])) for message in messages) >= 6


def test_the_short_big_blind_sample_gives_a_folded_small_blind_chips_back_before_the_pot():
    messages = sample("short-big-blind")
    (index,) = [index for index, message in enumerate(messages)
                if message["type"] == "returned"]
    returned, pot = messages[index:index + 2]
    table = returned["table"]
    assert (table["small_blind"], returned["amount"]) == (returned["name"], 2)
    assert next(seat for seat in table["seats"] if seat["name"] == returned["name"])["folded"]
    big_blind = next(seat for seat in table["seats"] if seat["name"] == table["big_blind"])
    assert (big_blind["chips"], big_blind["bet"]) == (0, 3)
    # The big blind wins the rest, in the only pot.
    assert (pot["type"], pot["winners"], pot["amount"], pot["table"]["pot"]) == (
        "pot", [table["big_blind"]], 6, 0)


def test_there_is_a_sample_for_every_table_size():
    sizes = {len(sample(name)[0]["table"]["seats"]) for name in SAMPLES}
    assert sizes == set(range(MIN_PLAYERS, MAX_PLAYERS + 1))


# The most crowded the table gets, so the review page has to fit all of it in at every size.
@pytest.mark.parametrize("name", SAMPLES)
def test_every_sample_has_every_seat_betting_at_once_with_cards_out(name):
    assert any(all(seat["bet"] > 0 and seat["cards"] for seat in message["table"]["seats"])
               for message in sample(name))


@pytest.mark.parametrize("name", SAMPLES)
def test_every_sample_gets_to_a_showdown_on_the_river(name):
    assert any(message["type"] == "showdown" and len(message["table"]["board"]) == 5
               for message in sample(name))


@pytest.mark.parametrize("name", [*SAMPLES, *PLAY_SAMPLES])
def test_the_protocol_describes_every_message_in_the_samples(name):
    protocol = PROTOCOL.read_text()
    for message in sample(name):
        assert f"`{message['type']}`" in protocol
        for field in (*message, *message["table"], *message["table"]["seats"][0],
                      *message.get("legal", {}), *message.get("hands", [{}])[0],
                      *message.get("standings", [{}])[0]):
            assert f"`{field}`" in protocol, field


def test_the_playing_sample_has_every_kind_of_turn_and_move():
    messages = sample("playing")
    turns = [message["legal"] for message in messages if message["type"] == "your_turn"]
    assert {legal["can_check"] for legal in turns} == {True, False}
    yours = [message for message in messages if message["type"] == "action"
             and message["name"] == "You"]
    assert {message["action"] for message in yours} == {"fold", "check", "call", "raise"}
    # Calling all you have left.
    assert any(message["table"]["seats"][0]["chips"] == 0 and message["action"] == "call"
               for message in yours)
    assert messages[-2] == {**messages[-2], "type": "busted", "name": "You"}


def test_the_playing_sample_has_a_bet_a_raise_and_an_all_in_short_of_a_full_raise():
    messages = sample("playing")
    raises = set()
    for turn, move in zip(messages, messages[1:]):
        if turn["type"] != "your_turn":
            continue
        legal = turn["legal"]
        if legal["min_raise_to"] is None:
            raises.add("not open")
        elif move["action"] == "raise":
            bet_before = any(seat["bet"] > 0 for seat in turn["table"]["seats"])
            only_all_in = legal["min_raise_to"] == legal["max_raise_to"]
            raises.add("all-in" if only_all_in else "raise" if bet_before else "bet")
    assert raises == {"not open", "bet", "raise", "all-in"}


def test_the_playing_sample_keeps_cards_face_down_unless_there_is_a_showdown():
    hands = []
    for message in sample("playing"):
        if message["type"] == "hand_start":
            hands.append([])
        if hands:
            hands[-1].append(message)
    kinds = set()
    for hand in hands:
        showdown = any(message["type"] == "showdown" for message in hand)
        face_down = any(seat["cards"] is None for seat in hand[-1]["table"]["seats"])
        kinds.add((showdown, face_down))
    assert {(True, False), (False, True)} <= kinds


def test_recording_stops_if_the_script_makes_a_move_the_server_turns_down(monkeypatch):
    monkeypatch.setattr("server.fixtures.scripted_move",
                        lambda legal, hand: {"type": "act", "action": "raise", "amount": 1})
    with pytest.raises(ValueError, match="the script's move was turned down: you can"):
        record_play(PLAY_SAMPLES["playing"])
