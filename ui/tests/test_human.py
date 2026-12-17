import asyncio
import gc
import json
import logging
import random
import re
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import pytest
from starlette.websockets import WebSocketDisconnect, WebSocketDisconnected
from websockets.exceptions import ConnectionClosedOK
from websockets.sync.client import connect
from server.app import NOT_TEXT, create_app, pass_moves
from server.engine import AGENTS, Action, Card, Match, chen_score
from server.human import OPPONENTS, YOU, HumanAgent, PlayerLeft, PlayGame, PlaySettings
from server.watch import parse
from test_watch import PATIENCE, Learning, chips_on_table, pots_paid, receive, seat, serving

CARD = re.compile(r"(10|[2-9JQKA])[HDCS]")

SHORT_GAME = {"opponents": ["calling", "random"], "chips": 10, "seed": 1}


def caller(legal, hand):
    """Calls every bet and checks when there's none, like the engine's calling station."""
    return "check" if legal["can_check"] else "call"


def folder(legal, hand):
    """Folds to every bet and checks when there's none."""
    return "check" if legal["can_check"] else "fold"


def every_third_hand_folds(legal, hand):
    return folder(legal, hand) if hand % 3 == 0 else caller(legal, hand)


def raiser(legal, hand):
    """Raises whenever it can: the least it can, all-in, or halfway between, depending on the
    hand. Every fourth hand it only calls."""
    low, high = legal["min_raise_to"], legal["max_raise_to"]
    if low is None or hand % 4 == 3:
        return caller(legal, hand)
    return ("raise", [high, low, (low + high) // 2][hand % 4])


def act(action, amount=None):
    move = {"type": "act", "action": action}
    if amount is not None:
        move["amount"] = amount
    return json.dumps(move)


def as_act(move):
    """An act message for a move a strategy picked: an action, or a raise and its amount."""
    return act(*move) if isinstance(move, tuple) else act(move)


def play(choose=caller, **settings):
    """Every message of a game, decoded, with choose(legal, hand) picking each of your moves."""
    messages = []
    game = None

    def send(text):
        message = json.loads(text)
        messages.append(message)
        if message["type"] == "your_turn":
            move = choose(message["legal"], message["table"]["hand"])
            assert game.human.receive(as_act(move)) is None
    game = PlayGame(PlaySettings(type="start", **settings), send)
    game.play()
    return messages


@pytest.fixture(scope="module")
def games():
    """Games at every table size, short and deep stacks, with every way of playing, from every
    seat: each size has 24 games, which go round the seats in turn."""
    simple_bots = ["random", "calling", "aggressive", "random", "calling", "random", "random"]
    ways = [(choose, chips, seed) for choose in (caller, folder, every_third_hand_folds, raiser)
            for chips in (4, 20) for seed in range(3)]
    found = [play(choose, opponents=simple_bots[:size], chips=chips, seed=seed,
                  seat=1 + at % (size + 1))
             for size in range(1, 8) for at, (choose, chips, seed) in enumerate(ways)]
    found += [play(choose, opponents=[bot, "random"], chips=30, seed=seed)
              for choose in (caller, raiser) for bot in AGENTS for seed in range(2)]
    return found


def card_texts_in(value):
    """Every card written anywhere in a message, however deep."""
    if isinstance(value, str):
        return [value] if CARD.fullmatch(value) else []
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [card for item in value for card in card_texts_in(item)]
    return []


def test_nobody_elses_cards_are_sent_until_a_showdown_turns_them_over(games):
    revealed = kept_hidden = 0
    for messages in games:
        shown = set()
        for message in messages:
            table = message["table"]
            if message["type"] == "hand_start":
                shown = set()
            if message["type"] == "showdown":
                theirs = [entry["cards"] for entry in message["hands"] if entry["name"] != YOU]
                shown.update(card for cards in theirs for card in cards)
                revealed += len(theirs)
            yours = seat(table, YOU)["cards"] or []
            assert set(card_texts_in(message)) <= {*yours, *table["board"], *shown}, message
            if message["type"] == "pot" and not shown:
                kept_hidden += sum(other["cards"] is None for other in table["seats"])
    assert revealed and kept_hidden


def test_each_hand_starts_with_the_score_of_your_cards_and_nobody_elses(games):
    scores = set()
    for messages in games:
        for message in messages:
            if message["type"] != "hand_start":
                assert "chen_score" not in message
                continue
            yours = [Card(card[:-1], card[-1]) for card in seat(message["table"], YOU)["cards"]]
            assert message["chen_score"] == chen_score(yours)
            scores.add(message["chen_score"])
    assert min(scores) < 5 and max(scores) >= 8


def test_everyone_else_dealt_in_has_cards_face_down_until_they_fold_or_show(games):
    folds = 0
    for messages in games:
        for message in messages:
            table = message["table"]
            for other in table["seats"]:
                if other["name"] == YOU or table["street"] == "showdown":
                    continue
                if other["folded"]:
                    folds += 1
                    assert other["cards"] == []
                elif message["type"] != "match_start" and other["place"] is None:
                    assert other["cards"] is None
                else:
                    assert other["cards"] in ([], None)
            if message["type"] == "hand_start":
                assert len(seat(table, YOU)["cards"]) == 2
            if message["type"] == "showdown":
                for entry in message["hands"]:
                    assert seat(table, entry["name"])["cards"] == entry["cards"]
    assert folds


def engine_game(choose, opponents, chips, seed, seat=1):
    """Plays the same game on the engine directly, seated and seeded the way server/human.py
    does, and records each hand and each of your turns."""
    rng = random.Random(seed)
    turns = []
    match = None

    def you(view):
        legal = {"can_check": view.legal.can_check, "to_call": view.legal.to_call,
                 "min_raise_to": view.legal.min_raise_to, "max_raise_to": view.legal.max_raise_to}
        hand = match.hands_played + 1
        turns.append((hand, legal, [card.value + card.suit for card in view.hand]))
        move = choose(legal, hand)
        return (Action(move[0]), move[1]) if isinstance(move, tuple) else (Action(move), 0)
    numbers = [number for number in range(1, len(opponents) + 2) if number != seat]
    bots = [(f"{bot.capitalize()} {number}", AGENTS[bot](random.Random(rng.random())))
            for number, bot in zip(numbers, opponents)]
    match = Match([*bots[:seat - 1], (YOU, you), *bots[seat - 1:]], chips, 1, 2,
                  rng=random.Random(rng.random()))
    you_in_the_match = match.players[seat - 1]
    hands = []
    while not match.is_over() and you_in_the_match not in match.eliminated:
        pots = match.play_hand()
        game = match.game
        left = [player for player in game.seated if not player.folded]
        hands.append({
            "actions": [(player.name, action.value, amount)
                        for player, _, action, amount in game.history],
            "board": [card.value + card.suit for card in game.community_cards],
            **pots_paid(game.payouts),
            "chips": {player.name: player.chips for player in match.players},
            "shown": {player.name: [card.value + card.suit for card in player.hand]
                      for player in left} if len(left) > 1 else {},
        })
    return {"hands": hands, "turns": turns,
            "standings": [player.name for player in match.standings()]}


@pytest.mark.parametrize("choose, opponents, chips, seed, your_seat", [
    (folder, ["random", "aggressive", "calling"], 30, 2, 3),
    (every_third_hand_folds, ["random", "calling"], 100, 3, 3),
    (every_third_hand_folds, ["random", "calling", "random", "aggressive", "random", "calling",
                              "random"], 40, 11, 8),
])
def test_your_cards_stay_after_you_fold_until_the_next_hand(choose, opponents, chips, seed,
                                                            your_seat):
    """Checks your cards in every message of each hand you fold against the ones the engine dealt
    you, and that the next hand starts with its own."""
    turns = engine_game(choose, opponents, chips, seed, your_seat)["turns"]
    dealt = {hand: cards for hand, _, cards in turns}
    seen = set()
    folded_in = None
    for message in play(choose, opponents=opponents, chips=chips, seed=seed, seat=your_seat):
        hand, you = message["table"]["hand"], seat(message["table"], YOU)
        if message["type"] == "hand_start":
            assert not you["folded"] and len(you["cards"]) == 2
            if folded_in is not None:
                assert you["cards"] != dealt[folded_in]
                seen.add("dealt in again")
            folded_in = None
        if hand in dealt:
            assert you["cards"] == dealt[hand], message
        if you["folded"]:
            folded_in = hand
            seen.add(message["type"])
    assert {"action", "street", "showdown", "pot", "dealt in again"} <= seen


def reported_game(messages):
    """The same record, from the messages."""
    hands = []
    for message in messages:
        table = message["table"]
        if message["type"] == "hand_start":
            hands.append({"actions": [], "board": [], "pots": [], "returned": [], "chips": {},
                          "shown": {}})
        elif message["type"] == "action":
            hands[-1]["actions"].append((message["name"], message["action"], message["amount"]))
        elif message["type"] == "returned":
            hands[-1]["returned"].append([message["name"], message["amount"]])
        elif message["type"] == "showdown":
            hands[-1]["shown"] = {entry["name"]: entry["cards"] for entry in message["hands"]}
        elif message["type"] == "pot":
            hands[-1]["pots"].append([message["amount"], message["winners"]])
        if hands and message["type"] != "match_over":
            hands[-1]["board"] = table["board"]
            hands[-1]["chips"] = {seat["name"]: seat["chips"] for seat in table["seats"]}
    return {"hands": hands,
            "turns": [(message["table"]["hand"], message["legal"],
                       seat(message["table"], YOU)["cards"])
                      for message in messages if message["type"] == "your_turn"],
            "standings": [entry["name"] for entry in messages[-1]["standings"]]}


# Many seeded games, against short and deep stacks, with every way of playing. Each table has 24
# games, which go round its seats in turn, so you sit in every one.
HIDDEN_CARD_WAYS = [(choose, seed) for choose in (caller, folder, every_third_hand_folds, raiser)
                    for seed in range(6)]
HIDDEN_CARD_GAMES = [(choose, opponents, chips, seed, 1 + at % (len(opponents) + 1))
                     for opponents, chips in ((["random", "calling"], 10),
                                              (["aggressive", "random", "calling"], 20),
                                              (["random", "random", "random", "calling",
                                                "aggressive", "random", "calling"], 30))
                     for at, (choose, seed) in enumerate(HIDDEN_CARD_WAYS)]


def test_a_bots_cards_are_only_ever_sent_once_the_engine_shows_them_down():
    """Checks every message of many games against the same games played on the engine directly,
    so that who shows down comes from the engine rather than from the messages. A bot that folds,
    or wins with everyone else folded, never shows its cards, in any message: not the showdown, its
    best five cards or the pots."""
    seen = set()
    for choose, opponents, chips, seed, your_seat in HIDDEN_CARD_GAMES:
        played = engine_game(choose, opponents, chips, seed, your_seat)["hands"]
        allowed_from_showdown = set()
        for message in play(choose, opponents=opponents, chips=chips, seed=seed, seat=your_seat):
            table = message["table"]
            if message["type"] == "hand_start":
                hand = played[table["hand"] - 1]
                allowed_from_showdown = set()
                bots_shown = set(hand["shown"]) - {YOU}
                bots_folded = {name for name, action, _ in hand["actions"]
                               if action == "fold" and name != YOU}
                seen.update(["a bot showed down"] if bots_shown else [])
                seen.update(["a bot folded"] if bots_folded else [])
                if not hand["shown"] and hand["pots"][0][1] != [YOU]:
                    seen.add("a bot won with everyone else folded")
            if message["type"] == "showdown":
                shown = {entry["name"]: entry["cards"] for entry in message["hands"]}
                assert shown == hand["shown"]
                allowed_from_showdown = {card for cards in hand["shown"].values() for card in cards}
            allowed = {*(seat(table, YOU)["cards"] or []), *table["board"], *allowed_from_showdown}
            assert set(card_texts_in(message)) <= allowed, message
    assert seen == {"a bot showed down", "a bot folded", "a bot won with everyone else folded"}


@pytest.mark.parametrize("choose, opponents, chips, seed, your_seat", [
    (caller, ["random"], 20, 1, 1),
    (folder, ["random", "aggressive", "calling"], 30, 2, 3),
    (every_third_hand_folds, ["random", "calling", "random", "aggressive", "random", "calling",
                              "random"], 40, 3, 8),
    (caller, ["tuned", "strength", "tight"], 30, 4, 1),
    (every_third_hand_folds, OPPONENTS, 100, 5, 2),
    (raiser, ["random"], 20, 6, 2),
    (raiser, ["calling", "strength", "tight", "random"], 50, 13, 4),
    (raiser, OPPONENTS, 100, 8, 1),
])
def test_the_messages_match_what_the_engine_did(choose, opponents, chips, seed, your_seat):
    reported = reported_game(play(choose, opponents=opponents, chips=chips, seed=seed,
                                  seat=your_seat))
    assert reported == engine_game(choose, opponents, chips, seed, your_seat)
    assert len(reported["turns"]) > 1


def test_messages_come_in_order_with_your_move_right_after_your_turn(games):
    letters = {"match_start": "M", "hand_start": "H", "action": "a", "street": "s", "showdown": "S",
               "returned": "r", "pot": "p", "busted": "b", "match_over": "O", "your_turn": "T"}
    for messages in games:
        order = "".join("y" if message["type"] == "action" and message["name"] == YOU
                        else letters[message["type"]] for message in messages)
        assert re.fullmatch(r"M(H(Ty|[as])*r?s*S?p+b*)+O", order), order


def test_your_turn_changes_nothing_on_the_table_and_says_what_you_can_do(games):
    seen, raises = set(), set()
    for messages in games:
        for before, message in zip(messages, messages[1:]):
            if message["type"] != "your_turn":
                continue
            table, legal = message["table"], message["legal"]
            assert table == before["table"]
            you = seat(table, YOU)
            # Exactly what the engine allowed is checked against the engine itself, above.
            to_match = max(other["bet"] for other in table["seats"]) - you["bet"]
            assert legal["can_check"] == (legal["to_call"] == 0)
            assert min(to_match, you["chips"]) <= legal["to_call"] <= you["chips"]
            assert you["chips"] > 0 and not you["folded"]
            seen.add((legal["can_check"], legal["to_call"] == you["chips"]))
            low, high = legal["min_raise_to"], legal["max_raise_to"]
            if low is None:
                raises.add("none")
                assert high is None
            else:
                # The most is always all-in, and the least is more than anyone has bet.
                assert high == you["chips"] + you["bet"]
                assert to_match + you["bet"] < low <= high
                raises.add("only all-in" if low == high else "a range")
    assert seen == {(True, False), (False, False), (False, True)}
    assert raises == {"none", "only all-in", "a range"}


def test_no_chips_appear_or_vanish(games):
    for messages in games:
        total = chips_on_table(messages[0]["table"])
        assert all(chips_on_table(message["table"]) == total for message in messages)


def test_the_game_ends_when_you_run_out_of_chips_or_have_them_all(games):
    out = won = 0
    for messages in games:
        over = messages[-1]
        assert over["type"] == "match_over"
        you = seat(over["table"], YOU)
        if you["chips"] == 0:
            out += 1
            # The hand you went out in is the last one.
            busted = [message for message in messages if message["type"] == "busted"
                      and message["name"] == YOU]
            assert busted[0]["table"]["hand"] == over["table"]["hand"]
            assert [entry["place"] for entry in over["standings"] if entry["name"] == YOU] == [
                busted[0]["place"]]
        else:
            won += 1
            assert over["standings"][0] == {"name": YOU, "chips": chips_on_table(over["table"]),
                                            "place": 1}
    assert out and won


def test_the_same_seed_and_moves_give_the_same_game():
    settings = {"opponents": ["random", "calling", "random"], "chips": 30, "seed": 7}
    assert play(every_third_hand_folds, **settings) == play(every_third_hand_folds, **settings)
    assert play(caller, **settings) != play(folder, **settings)
    assert play(caller, **{**settings, "seed": 8}) != play(caller, **settings)


def test_without_a_seed_it_picks_one_that_replays_the_game():
    first = play(caller, opponents=["random"], chips=20)
    second = play(caller, opponents=["random"], chips=20)
    assert first[0]["seed"] != second[0]["seed"]
    assert play(caller, opponents=["random"], chips=20, seed=first[0]["seed"]) == first


def test_the_defaults_seat_you_first_with_three_bots():
    settings = parse(PlaySettings, '{"type": "start"}')
    assert (settings.opponents, settings.seat, settings.chips, settings.small_blind,
            settings.big_blind, settings.seed) == (["tuned", "calling", "random"], 1, 100, 1, 2,
                                                   None)
    first = play(folder, seed=1)[0]
    assert [other["name"] for other in first["table"]["seats"]] == [
        "You", "Tuned 2", "Calling 3", "Random 4"]
    assert all(other["chips"] == 100 for other in first["table"]["seats"])


@pytest.mark.parametrize("your_seat, names", [
    (1, ["You", "Calling 2", "Random 3", "Aggressive 4"]),
    (2, ["Calling 1", "You", "Random 3", "Aggressive 4"]),
    (4, ["Calling 1", "Random 2", "Aggressive 3", "You"]),
])
def test_you_sit_in_the_seat_chosen_with_the_bots_in_the_others_in_order(your_seat, names):
    messages = play(caller, opponents=["calling", "random", "aggressive"], chips=20, seed=3,
                    seat=your_seat)
    assert [other["name"] for other in messages[0]["table"]["seats"]] == names
    # Seat 1 has the button in the first hand, whoever sits there.
    assert messages[1]["type"] == "hand_start"
    assert messages[1]["table"]["button"] == names[0]


def test_the_same_seed_shuffles_the_same_way_whichever_seat_you_take():
    # With everyone calling, the first hand's board comes off the deck after the same number of
    # hole cards, whoever they were dealt to.
    boards, yours = set(), set()
    for your_seat in (1, 2, 3):
        messages = play(caller, opponents=["calling", "calling"], chips=20, seed=5, seat=your_seat)
        river = next(message for message in messages if message.get("street") == "river")
        assert river["table"]["hand"] == 1
        boards.add(tuple(river["table"]["board"]))
        yours.add(tuple(seat(river["table"], YOU)["cards"]))
    assert len(boards) == 1
    assert len(yours) == 3


def test_the_chips_blinds_and_opponents_come_from_the_settings():
    messages = play(caller, opponents=["calling", "calling"], chips=500, small_blind=5,
                    big_blind=10, seed=1)
    assert [other["name"] for other in messages[0]["table"]["seats"]] == [
        "You", "Calling 2", "Calling 3"]
    assert all(other["chips"] == 500 for other in messages[0]["table"]["seats"])
    assert messages[1]["table"]["pot"] == 15


def a_turn(legal, *replies):
    """Asks a HumanAgent for a move, with replies arriving once it has said it's your turn.
    Returns the move and what it answered each reply with."""
    answers = []
    human = HumanAgent(lambda told: answers.extend(human.receive(reply) for reply in replies))
    return human(view_with(legal)), answers


def view_with(legal):
    """A stand-in for a TableView, with only the legal moves HumanAgent reads."""
    legal = {"min_raise_to": None, "max_raise_to": None, **legal}
    return SimpleNamespace(legal=SimpleNamespace(**legal, can_call=legal["to_call"] > 0,
                                                 can_raise=legal["min_raise_to"] is not None))


FACING_A_BET = {"can_check": False, "to_call": 4}
NOTHING_TO_CALL = {"can_check": True, "to_call": 0}
# Raising to 8 to 96, or with nothing to call, betting.
RAISE_OPEN = {**FACING_A_BET, "min_raise_to": 8, "max_raise_to": 96}
BET_OPEN = {**NOTHING_TO_CALL, "min_raise_to": 2, "max_raise_to": 50}
# Too short for a full raise, so the only one is all-in.
ONLY_ALL_IN = {**FACING_A_BET, "min_raise_to": 7, "max_raise_to": 7}


@pytest.mark.parametrize("legal, action", [
    (FACING_A_BET, "fold"), (FACING_A_BET, "call"),
    (NOTHING_TO_CALL, "fold"), (NOTHING_TO_CALL, "check"),
])
def test_a_legal_move_goes_to_the_match(legal, action):
    assert a_turn(legal, act(action)) == ((Action(action), 0), [None])


@pytest.mark.parametrize("legal, action, problem", [
    (FACING_A_BET, "check", "you can't check when it's 4 to call"),
    (NOTHING_TO_CALL, "call", "there's nothing to call, so check instead"),
])
def test_an_illegal_move_gets_an_error_and_it_keeps_waiting(legal, action, problem):
    move, answers = a_turn(legal, act(action), act(action), act("fold"))
    assert (move, answers) == ((Action.FOLD, 0), [problem, problem, None])


@pytest.mark.parametrize("text, problem", [
    ("not json", "Invalid JSON"),
    ('{"type": "act", "action": "bet", "amount": 40}',
     "action: Input should be 'fold', 'check', 'call' or 'raise'"),
    ('{"type": "act"}', "action: Field required"),
    ('{"type": "act", "action": "raise"}', "amount: a raise needs the total to raise to"),
    ('{"type": "act", "action": "raise", "amount": null}',
     "amount: a raise needs the total to raise to"),
    ('{"type": "act", "action": "call", "amount": 4}', "amount: only a raise has one, not a call"),
    ('{"type": "act", "action": "fold", "amount": 0}', "amount: only a raise has one, not a fold"),
    ('{"type": "act", "action": "raise", "amount": "40"}', "amount: Input should be"),
    ('{"type": "act", "action": "raise", "amount": 40.0}', "amount: Input should be"),
    ('{"type": "act", "action": "raise", "amount": true}', "amount: Input should be"),
    ('{"type": "start"}', "type: Input should be 'act'"),
    ('{"type": "act", "action": "Call"}', "action"),
    ('{"type": "act", "action": "call", "seed": 7}', "seed: Extra inputs"),
])
def test_a_message_that_is_not_a_move_gets_an_error(text, problem):
    move, answers = a_turn(FACING_A_BET, text, act("call"))
    assert move == (Action.CALL, 0)
    assert problem in answers[0]
    assert answers[1] is None


@pytest.mark.parametrize("legal, action", [(FACING_A_BET, "call"), (NOTHING_TO_CALL, "check")])
def test_an_amount_of_null_is_the_same_as_none(legal, action):
    # The fold only gets through if the move before it didn't, which ends the turn either way.
    text = json.dumps({"type": "act", "action": action, "amount": None})
    assert a_turn(legal, text, act("fold")) == ((Action(action), 0), [None, "it isn't your turn"])


@pytest.mark.parametrize("legal, amount", [
    (RAISE_OPEN, 8), (RAISE_OPEN, 50), (RAISE_OPEN, 96),
    (BET_OPEN, 2), (BET_OPEN, 50),
    (ONLY_ALL_IN, 7),
])
def test_a_raise_to_any_total_in_the_range_goes_to_the_match(legal, amount):
    assert a_turn(legal, act("raise", amount)) == ((Action.RAISE, amount), [None])


@pytest.mark.parametrize("legal, amount, problem", [
    (RAISE_OPEN, 7, "you can raise to 8 to 96, not 7"),
    (RAISE_OPEN, 97, "you can raise to 8 to 96, not 97"),
    (RAISE_OPEN, 4, "you can raise to 8 to 96, not 4"),
    (RAISE_OPEN, 0, "you can raise to 8 to 96, not 0"),
    (RAISE_OPEN, -8, "you can raise to 8 to 96, not -8"),
    (BET_OPEN, 1, "you can raise to 2 to 50, not 1"),
    (ONLY_ALL_IN, 6, "you can only raise all-in, to 7"),
    (ONLY_ALL_IN, 8, "you can only raise all-in, to 7"),
    (FACING_A_BET, 8, "you can't raise now"),
    (NOTHING_TO_CALL, 2, "you can't raise now"),
])
def test_a_raise_outside_the_range_gets_an_error_and_it_keeps_waiting(legal, amount, problem):
    move, answers = a_turn(legal, act("raise", amount), act("fold"))
    assert (move, answers) == ((Action.FOLD, 0), [problem, None])


def test_a_move_when_it_is_not_your_turn_gets_an_error():
    human = HumanAgent(lambda legal: None)
    assert human.receive(act("fold")) == "it isn't your turn"
    # Only one move counts for each turn, so a second click can't carry over to the next.
    assert a_turn(FACING_A_BET, act("call"), act("call"))[1] == [None, "it isn't your turn"]


def test_leaving_ends_the_wait_for_a_move():
    human = HumanAgent(lambda legal: threading.Timer(0.1, human.leave).start())
    with pytest.raises(PlayerLeft):
        human(view_with(FACING_A_BET))


def test_once_left_the_next_turn_ends_the_game():
    human = HumanAgent(lambda legal: None)
    human.leave()
    with pytest.raises(PlayerLeft):
        human(view_with(FACING_A_BET))


@pytest.fixture
def address(caplog):
    """The address of /ws/play on a real server. Any error the server logs fails the test."""
    app = create_app(Path("no-web-app"))
    with caplog.at_level(logging.ERROR), serving(app, "/ws/play") as found:
        yield found
    assert "Exception" not in caplog.text


def play_over_a_socket(address, start, choose=caller, first_try=None):
    """Plays a game over the socket, making each move with choose. When first_try gives a move
    for a turn, it tries that first. Returns every message apart from errors, and the errors."""
    messages, errors = [], []
    with connect(address, proxy=None) as browser:
        browser.send(json.dumps({"type": "start", **start}))
        while True:
            try:
                message = receive(browser)
            except ConnectionClosedOK as closed:
                assert closed.rcvd.code == 1000
                return messages, errors
            if message["type"] == "error":
                errors.append(message["message"])
                continue
            messages.append(message)
            if message["type"] == "your_turn":
                legal, hand = message["legal"], message["table"]["hand"]
                if first_try:
                    browser.send(first_try(legal))
                browser.send(as_act(choose(legal, hand)))


def test_the_socket_plays_a_game_and_closes_normally(address):
    start = {"opponents": ["tuned", "random", "calling"], "chips": 20, "seed": 7}
    messages, errors = play_over_a_socket(address, start, every_third_hand_folds)
    assert errors == []
    assert messages[-1]["type"] == "match_over"
    assert messages == play(every_third_hand_folds, **start)


def test_an_illegal_move_gets_an_error_without_ending_the_game(address):
    def illegal(legal):
        return act("call" if legal["can_check"] else "check")
    messages, errors = play_over_a_socket(address, SHORT_GAME, caller, illegal)
    turns = [message["legal"] for message in messages if message["type"] == "your_turn"]
    assert errors == ["there's nothing to call, so check instead" if legal["can_check"]
                      else f"you can't check when it's {legal['to_call']} to call"
                      for legal in turns]
    assert {legal["can_check"] for legal in turns} == {True, False}
    assert messages == play(caller, **SHORT_GAME)


def test_raises_over_the_socket_play_out_as_on_the_engine(address):
    start = {"opponents": ["tuned", "random", "calling"], "chips": 40, "seed": 9}
    messages, errors = play_over_a_socket(address, start, raiser)
    assert errors == []
    assert {message["action"] for message in messages
            if message["type"] == "action" and message["name"] == YOU} >= {"raise"}
    assert messages == play(raiser, **start)


def test_a_raise_to_a_total_out_of_range_gets_an_error_without_ending_the_game(address):
    def too_little(legal):
        low = legal["min_raise_to"]
        return act("raise", (low or 3) - 1)
    messages, errors = play_over_a_socket(address, SHORT_GAME, raiser, too_little)
    turns = [message["legal"] for message in messages if message["type"] == "your_turn"]
    expected = []
    for legal in turns:
        low, high = legal["min_raise_to"], legal["max_raise_to"]
        if low is None:
            expected.append("you can't raise now")
        elif low == high:
            expected.append(f"you can only raise all-in, to {high}")
        else:
            expected.append(f"you can raise to {low} to {high}, not {low - 1}")
    assert errors == expected
    assert len(set(errors)) >= 3
    assert messages == play(raiser, **SHORT_GAME)


def test_a_binary_frame_gets_an_error_without_ending_the_game(address):
    messages, errors = play_over_a_socket(address, SHORT_GAME, caller, lambda legal: b"call")
    turns = [message for message in messages if message["type"] == "your_turn"]
    assert errors == [NOT_TEXT] * len(turns)
    assert len(turns) > 1
    assert messages == play(caller, **SHORT_GAME)


def test_a_message_that_is_not_a_move_gets_an_error_without_ending_the_game(address):
    messages, errors = play_over_a_socket(address, SHORT_GAME, caller, lambda legal: "not json")
    assert errors and all("Invalid JSON" in error for error in errors)
    assert messages == play(caller, **SHORT_GAME)


@pytest.mark.parametrize("text, problem", [
    (b'{"type": "start"}', NOT_TEXT),
    ('{"type": "start", "opponents": []}', "opponents"),
    (json.dumps({"type": "start", "opponents": ["random"] * 8}), "opponents"),
    ('{"type": "start", "opponents": ["wizard"]}',
     "opponents: there's no bot called 'wizard', choose from aggressive"),
    ('{"type": "start", "bots": ["random"]}', "bots: Extra inputs"),
    ('{"type": "start", "chips": 0}', "chips"),
    ('{"type": "start", "chips": 1000000001}',
     "chips: Input should be less than or equal to 1000000000"),
    ('{"type": "start", "seat": 0}', "seat: Input should be greater than or equal to 1"),
    ('{"type": "start", "seat": "2"}', "seat: Input should be a valid integer"),
    ('{"type": "start", "opponents": ["random"], "seat": 3}', "seat: there are only 2 seats"),
    ('{"type": "start", "small_blind": 3, "big_blind": 2}',
     "small_blind can't be more than big_blind"),
    ('{"type": "act", "action": "call"}', "type"),
])
def test_a_bad_start_gets_an_error_and_a_good_one_still_works(address, text, problem):
    with connect(address, proxy=None) as browser:
        browser.send(text)
        answer = receive(browser)
        assert answer["type"] == "error"
        assert problem in answer["message"]
    messages, _ = play_over_a_socket(address, SHORT_GAME)
    assert messages[-1]["type"] == "match_over"


@pytest.fixture
def finished(monkeypatch):
    """Set once a game the server started has stopped, holding how it stopped."""
    done = threading.Event()

    class Watched(PlayGame):
        def play(self):
            try:
                super().play()
                done.how = None
            except Exception as error:
                done.how = type(error).__name__
                raise
            finally:
                done.set()
    monkeypatch.setattr("server.app.PlayGame", Watched)
    return done


def until_your_turn(browser):
    while (message := receive(browser))["type"] != "your_turn":
        pass
    return message


def test_closing_the_tab_on_your_turn_ends_the_game(address, finished):
    with connect(address, proxy=None) as browser:
        browser.send(json.dumps({"type": "start", "seed": 1}))
        until_your_turn(browser)
        assert not finished.wait(timeout=0.2)
    assert finished.wait(timeout=PATIENCE)
    assert finished.how == "PlayerLeft"


def test_closing_the_tab_while_the_bots_play_ends_the_game(address, finished):
    # Folding every hand lets the bots play on, and deep stacks keep the game going for a while.
    with connect(address, proxy=None) as browser:
        browser.send(json.dumps({"type": "start", "chips": 100000, "seed": 1}))
        browser.send(act(folder(until_your_turn(browser)["legal"], 1)))
    assert finished.wait(timeout=PATIENCE)
    assert finished.how in ("PlayerLeft", "WebSocketDisconnect")


def test_closing_the_tab_before_starting_is_fine(address, finished):
    with connect(address, proxy=None) as browser:
        browser.send("not json")
        assert receive(browser)["type"] == "error"
    assert not finished.is_set()


def test_the_server_quitting_mid_game_ends_it(caplog, finished):
    # The browser stays connected until after the server has quit.
    with caplog.at_level(logging.ERROR), ExitStack() as browser_open:
        with serving(create_app(Path("no-web-app")), "/ws/play") as address:
            browser = browser_open.enter_context(connect(address, proxy=None))
            browser.send(json.dumps({"type": "start", "seed": 1}))
            until_your_turn(browser)
        # Quitting waited for the game to stop.
        assert finished.is_set()
    assert finished.how == "PlayerLeft"
    assert "Exception" not in caplog.text


def test_games_at_once_stay_separate(address):
    results = {}

    def play_one(key, choose, seed):
        results[key] = play_over_a_socket(address, {**SHORT_GAME, "seed": seed}, choose)[0]

    threads = [threading.Thread(target=play_one, args=args)
               for args in (("calls", caller, 3), ("folds", folder, 3), ("other", caller, 4))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results["calls"] == play(caller, **{**SHORT_GAME, "seed": 3})
    assert results["folds"] == play(folder, **{**SHORT_GAME, "seed": 3})
    assert results["other"] == play(caller, **{**SHORT_GAME, "seed": 4})


@pytest.fixture
def games_running(monkeypatch):
    """How many games the server has started that haven't stopped yet."""
    running = []

    class Counted(PlayGame):
        def play(self):
            running.append(self)
            try:
                super().play()
            finally:
                running.remove(self)
    monkeypatch.setattr("server.app.PlayGame", Counted)
    return running


def errors_logged(caplog):
    # A task whose exception nobody retrieved is only logged once it's collected.
    gc.collect()
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]


def test_a_move_between_turns_then_closing_the_tab_ends_the_game_quietly(address, caplog,
                                                                         games_running):
    # The second move gets "it isn't your turn" as the tab closes, so the server finds the socket
    # gone while answering it, while the game is sending too. Either can notice first.
    for seed in range(50):
        with connect(address, proxy=None) as browser:
            browser.send(json.dumps({"type": "start", "chips": 100000, "seed": seed}))
            browser.send(act(folder(until_your_turn(browser)["legal"], 1)))
            browser.send(act("call"))
    deadline = time.monotonic() + PATIENCE
    while games_running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert games_running == []
    assert errors_logged(caplog) == []


class ClosingSocket:
    """A socket whose browser sends one message and has gone by the time the answer goes out."""

    def __init__(self, text, gone):
        self.messages = [{"type": "websocket.receive", "text": text}]
        self.gone = gone

    async def receive(self):
        return self.messages.pop(0)

    async def send_json(self, message):
        raise self.gone


@pytest.mark.parametrize("gone", [WebSocketDisconnect(1006), WebSocketDisconnected("closed")])
def test_the_browser_going_while_its_move_is_answered_just_ends_the_game(gone):
    # The second way of finding it gone comes once something else already has, like the game.
    human = HumanAgent(lambda legal: None)
    asyncio.run(pass_moves(ClosingSocket(act("call"), gone), human))
    with pytest.raises(PlayerLeft):
        human(view_with(FACING_A_BET))


def test_a_crash_reading_moves_is_reported_and_ends_the_game(caplog, monkeypatch, finished):
    def crash(self, text):
        raise ValueError("crashed reading a move")
    monkeypatch.setattr(HumanAgent, "receive", crash)
    with caplog.at_level(logging.ERROR):
        with serving(create_app(Path("no-web-app")), "/ws/play") as address:
            with connect(address, proxy=None) as browser:
                browser.send(json.dumps({"type": "start", "seed": 1}))
                until_your_turn(browser)
                browser.send(act("call"))
                assert finished.wait(timeout=PATIENCE)
        logged = errors_logged(caplog)
    # Once, as the server's own error, and not lost in a task nobody looked at.
    assert len(logged) == 1 and logged[0].startswith("Exception on /ws/play")
    assert "crashed reading a move" in caplog.text


def test_a_bot_that_learns_is_told_how_each_hand_it_played_went_in_a_game(monkeypatch):
    learners = []

    def learning(rng):
        learners.append(Learning(AGENTS["random"](rng)))
        return learners[-1]
    monkeypatch.setitem(AGENTS, "learning", learning)
    messages = play(opponents=["learning", "calling"], chips=20, seed=5)
    [learner] = learners
    dealt_in = [message for message in messages if message["type"] == "hand_start"
                and seat(message["table"], "Learning 2")["place"] is None]
    assert len(dealt_in) > 1
    assert len(learner.results) == len(dealt_in)
    assert {result.name for result in learner.results} == {"Learning 2"}
