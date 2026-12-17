import json
import logging
import random
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path
import pytest
import uvicorn
from websockets.exceptions import ConnectionClosedOK
from websockets.sync.client import connect
from server.app import create_app
from server.cards import card_text
from server.engine import AGENTS, MAX_PLAYERS, Card, Match, best_five, evaluate, hand_name
from server.watch import (MOST_CHIPS, MatchReporter, TableSettings, WatchSettings, parse,
                          play_match)
from test_engine_contract import scripted

# Seconds to wait for the server before failing. Each message takes far less.
PATIENCE = 10

SHORT_MATCH = {"bots": ["calling", "aggressive"], "chips": 4, "seed": 1}


def watch(**settings):
    """Every message of a match, decoded."""
    messages = []
    play_match(WatchSettings(type="start", **settings),
               lambda text: messages.append(json.loads(text)))
    return messages


@contextmanager
def serving(app, path="/ws/watch"):
    """The address of a socket, /ws/watch unless path says otherwise, with an app on real uvicorn,
    in this process so that coverage sees it. The test client skips uvicorn, can't show a browser
    leaving because its socket never fails, and waits forever if the server goes quiet."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive()
        time.sleep(0.01)
    yield f"ws://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}{path}"
    server.should_exit = True
    thread.join(timeout=PATIENCE)
    assert not thread.is_alive()


@pytest.fixture
def address(caplog):
    """The address of /ws/watch on a real server. Any error the server logs fails the test."""
    with caplog.at_level(logging.ERROR), serving(create_app(Path("no-web-app"))) as found:
        yield found
    assert "Exception" not in caplog.text


def receive(browser):
    return json.loads(browser.recv(timeout=PATIENCE))


def read_to_the_end(browser):
    """Everything the server sends from here until it closes the socket normally."""
    messages = []
    while True:
        try:
            messages.append(receive(browser))
        except ConnectionClosedOK as closed:
            assert closed.rcvd.code == 1000
            return messages


def stream(address, start):
    """Everything the server sends over the socket after a start message."""
    with connect(address, proxy=None) as browser:
        browser.send(json.dumps({"type": "start", **start}))
        return read_to_the_end(browser)


@pytest.fixture(scope="module")
def matches():
    """Matches at every table size, with short and deep stacks, and every kind of bot."""
    simple_bots = ["random", "calling", "aggressive", "random",
                   "random", "calling", "random", "random"]
    found = [watch(bots=simple_bots[:size], chips=chips, seed=seed)
             for size in range(2, 9) for chips in (2, 10, 50) for seed in range(4)]
    found += [watch(bots=[bot, "random"], chips=30, seed=seed)
              for bot in AGENTS for seed in range(2)]
    found.append(watch(bots=list(AGENTS)[:8], chips=30, seed=1))
    return found


def all_messages(matches):
    return [message for messages in matches for message in messages]


def pairs(matches):
    """Each message with the one before it."""
    return [pair for messages in matches for pair in zip(messages, messages[1:])]


def hands(messages):
    """A match's messages, split up by hand."""
    found = []
    for message in messages:
        if message["type"] == "hand_start":
            found.append([])
        if found and message["type"] != "match_over":
            found[-1].append(message)
    return found


def seat(table, name):
    return next(seat for seat in table["seats"] if seat["name"] == name)


def chips_on_table(table):
    return sum(seat["chips"] for seat in table["seats"]) + table["pot"]


def cards(texts):
    """Engine cards from strings like "AS"."""
    return [Card(text[:-1], text[-1]) for text in texts]


def test_the_same_seed_gives_the_same_messages():
    settings = {"bots": list(AGENTS)[:8], "chips": 30, "seed": 7}
    assert watch(**settings) == watch(**settings)


def test_a_different_seed_gives_different_messages():
    settings = {"bots": list(AGENTS)[:8], "chips": 30}
    assert watch(**settings, seed=7) != watch(**settings, seed=8)


def test_without_a_seed_it_picks_one_that_replays_the_match():
    first = watch(bots=["random", "random"], chips=20)
    second = watch(bots=["random", "random"], chips=20)
    assert first[0]["seed"] != second[0]["seed"]
    assert watch(bots=["random", "random"], chips=20, seed=first[0]["seed"]) == first


def test_no_chips_appear_or_vanish(matches):
    for messages in matches:
        total = chips_on_table(messages[0]["table"])
        for message in messages:
            table = message["table"]
            assert chips_on_table(table) == total, message
            assert table["pot"] >= 0, message
            assert all(seat["chips"] >= 0 and seat["bet"] >= 0 for seat in table["seats"]), message
            assert sum(seat["bet"] for seat in table["seats"]) <= table["pot"], message


def test_the_pots_pay_out_every_chip_bet_in_the_hand(matches):
    for messages in matches:
        for hand in hands(messages):
            pots = [message for message in hand if message["type"] == "pot"]
            before_paying = hand[hand.index(pots[0]) - 1]["table"]
            assert sum(pot["amount"] for pot in pots) == before_paying["pot"]
            assert pots[-1]["table"]["pot"] == 0


def test_stacks_carry_over_to_the_next_hand(matches):
    for messages in matches:
        for hand, next_hand in zip(hands(messages), hands(messages)[1:]):
            for before, after in zip(hand[-1]["table"]["seats"], next_hand[0]["table"]["seats"]):
                assert before["chips"] == after["chips"] + after["bet"]


def pots_paid(payouts):
    """The pots the engine paid a hand, as the messages report them: any chips nobody called go
    back on their own, and each pot is only what was won."""
    returned = [[payout.winners[0].name, payout.uncalled] for payout in payouts if payout.uncalled]
    return {"pots": [[payout.amount - payout.uncalled, [winner.name for winner in payout.winners]]
                     for payout in payouts if not payout.is_uncalled_bet],
            "returned": returned}


@pytest.mark.parametrize("bots, chips, seed", [
    (["random", "random"], 20, 1),
    (["random", "calling", "random", "aggressive", "random"], 30, 2),
    (["random", "random", "calling", "random", "random", "aggressive", "random", "calling"], 40, 3),
    (["tuned", "strength", "tight", "random"], 30, 4),
])
def test_the_messages_match_what_the_engine_did(bots, chips, seed):
    """Plays the same match on the engine directly and compares every hand."""
    rng = random.Random(seed)
    seats = [(f"{bot.capitalize()} {number}", AGENTS[bot](random.Random(rng.random())))
             for number, bot in enumerate(bots, start=1)]
    match = Match(seats, chips, 1, 2, rng=random.Random(rng.random()))
    played = []

    def record_hand(number, pots):
        game = match.game
        left = [player.name for player in game.seated if not player.folded]
        played.append({
            "button": game.seated[0].name,
            "actions": [(player.name, street.value, action.value, amount)
                        for player, street, action, amount in game.history],
            "board": [card.value + card.suit for card in game.community_cards],
            **pots_paid(game.payouts),
            "chips": {player.name: player.chips for player in match.players},
            "showdown": sorted(left) if len(left) > 1 else [],
        })
    standings = match.run(on_hand=record_hand)

    messages = watch(bots=bots, chips=chips, seed=seed)
    reported = []
    for hand in hands(messages):
        showdown = [message for message in hand if message["type"] == "showdown"]
        reported.append({
            "button": hand[0]["table"]["button"],
            "actions": [(message["name"], message["table"]["street"], message["action"],
                         message["amount"])
                        for message in hand if message["type"] == "action"],
            "board": hand[-1]["table"]["board"],
            "pots": [[message["amount"], message["winners"]]
                     for message in hand if message["type"] == "pot"],
            "returned": [[message["name"], message["amount"]]
                         for message in hand if message["type"] == "returned"],
            "chips": {seat["name"]: seat["chips"] for seat in hand[-1]["table"]["seats"]},
            "showdown": sorted(entry["name"] for entry in showdown[0]["hands"])
                        if showdown else [],
        })
    assert reported == played
    assert [message["name"] for message in messages if message["type"] == "busted"] == [
        player.name for player in match.eliminated]
    assert [entry["name"] for entry in messages[-1]["standings"]] == [
        player.name for player in standings]
    assert messages[-1]["hands_played"] == match.hands_played


def test_messages_come_in_the_order_the_protocol_gives(matches):
    letters = {"match_start": "M", "hand_start": "H", "action": "a", "street": "s", "showdown": "S",
               "returned": "r", "pot": "p", "busted": "b", "match_over": "O"}
    for messages in matches:
        order = "".join(letters[message["type"]] for message in messages)
        assert re.fullmatch(r"M(H[as]*r?s*S?p+b*)+O", order), order


def test_streets_come_in_order_and_each_action_is_on_the_street_it_happened(matches):
    for messages in matches:
        for hand in hands(messages):
            streets = [message["street"] for message in hand if message["type"] == "street"]
            assert streets == ["flop", "turn", "river"][:len(streets)]
            street = "preflop"
            for message in hand:
                if message["type"] == "street":
                    street = message["street"]
                elif message["type"] == "action":
                    assert message["table"]["street"] == street


def test_an_action_moves_only_that_players_chips(matches):
    seen = set()
    for previous, message in pairs(matches):
        if message["type"] != "action":
            continue
        seen.add(message["action"])
        name, before, after = message["name"], previous["table"], message["table"]
        others = [[seat for seat in table["seats"] if seat["name"] != name]
                  for table in (before, after)]
        assert others[0] == others[1]
        assert before["board"] == after["board"]
        was, now = seat(before, name), seat(after, name)
        if message["action"] in ("call", "raise"):
            paid = message["amount"] - was["bet"]
            assert paid > 0
            assert now["bet"] == message["amount"]
            assert now["chips"] == was["chips"] - paid
            assert after["pot"] == before["pot"] + paid
            assert now["cards"] == was["cards"]
        else:
            assert message["amount"] == 0
            assert (now["bet"], now["chips"]) == (was["bet"], was["chips"])
            assert after["pot"] == before["pot"]
        if message["action"] == "fold":
            assert now["folded"]
            assert now["cards"] == []
    assert seen == {"fold", "check", "call", "raise"}


def test_a_new_street_clears_the_bets_and_adds_its_cards(matches):
    seen = set()
    for previous, message in pairs(matches):
        if message["type"] != "street":
            continue
        seen.add(message["street"])
        before, after = previous["table"], message["table"]
        assert after["street"] == message["street"]
        assert len(message["cards"]) == (3 if message["street"] == "flop" else 1)
        assert after["board"] == before["board"] + message["cards"]
        assert all(seat["bet"] == 0 for seat in after["seats"])
        assert after["pot"] == before["pot"]
        assert [s["chips"] for s in before["seats"]] == [s["chips"] for s in after["seats"]]
    assert seen == {"flop", "turn", "river"}


def test_a_hand_deals_two_different_cards_to_everyone_still_in(matches):
    for messages in matches:
        for hand in hands(messages):
            start = hand[0]["table"]
            playing = [seat for seat in start["seats"] if seat["place"] is None]
            assert all(len(seat["cards"]) == 2 for seat in playing)
            assert all(seat["cards"] == [] for seat in start["seats"] if seat["place"] is not None)
            assert not any(seat["folded"] for seat in start["seats"])
            hole_cards = [card for seat in start["seats"] for card in seat["cards"]]
            dealt = hole_cards + hand[-1]["table"]["board"]
            assert len(dealt) == len(set(dealt))


def test_watching_never_scores_anyones_cards(matches):
    assert not any("chen_score" in message for messages in matches for message in messages)


def test_a_hand_starts_with_the_blinds_in_and_the_button_moved_on(matches):
    moved_for_heads_up = 0
    for messages in matches:
        button = big_blind = None
        order = [seat["name"] for seat in messages[0]["table"]["seats"]]
        for hand in hands(messages):
            table = hand[0]["table"]
            playing = [seat["name"] for seat in table["seats"] if seat["place"] is None]
            # The button goes to the next player still in, and the blinds follow it. Heads-up, the
            # button is the small blind, so when play goes down to two, last hand's big blind takes
            # the button if they're still in (the TDA's rule 36-C), and nobody posts the big blind
            # twice in a row. Say A, B and C sit in that order, and last hand A had the button, B
            # the small blind and C the big blind. If A went out, moving on would give B the button
            # and C the big blind again, so C takes the button and B posts the big blind. If B
            # went out, moving on already gives C the button. If C went out, there's no big blind
            # to move, and B takes the button, moving on.
            start = order.index(button) + 1 if button else 0
            moving_on = next(name for name in order[start:] + order[:start] if name in playing)
            button = big_blind if len(playing) == 2 and big_blind in playing else moving_on
            moved_for_heads_up += button != moving_on
            assert table["button"] == button
            start = order.index(button)
            from_button = [name for name in order[start:] + order[:start] if name in playing]
            blinds = from_button[:2] if len(playing) == 2 else from_button[1:3]
            assert [table["small_blind"], table["big_blind"]] == blinds
            if len(playing) == 2:
                assert table["big_blind"] != big_blind
            big_blind = table["big_blind"]
            assert 0 < seat(table, blinds[0])["bet"] <= 1
            assert 0 < seat(table, blinds[1])["bet"] <= 2
            assert sum(seat["bet"] for seat in table["seats"]) == table["pot"]
            assert sum(seat["bet"] > 0 for seat in table["seats"]) == 2
    # Some of the matches go down to two in a way that moving on would get wrong.
    assert moved_for_heads_up


def test_a_showdown_shows_everyone_left_and_names_their_hands(matches):
    showdowns = won_by_folding = 0
    for messages in matches:
        for hand in hands(messages):
            found = [message for message in hand if message["type"] == "showdown"]
            before_paying = next(message for message in hand if message["type"] == "pot")["table"]
            left = [seat for seat in before_paying["seats"]
                    if seat["place"] is None and not seat["folded"]]
            if found:
                showdowns += 1
                table = found[0]["table"]
                assert table["street"] == "showdown"
                assert len(table["board"]) == 5
                assert all(seat["bet"] == 0 for seat in table["seats"])
                assert sorted(entry["name"] for entry in found[0]["hands"]) == sorted(
                    seat["name"] for seat in left)
                for entry in found[0]["hands"]:
                    assert entry["cards"] == seat(table, entry["name"])["cards"]
                    seven_cards = cards(entry["cards"] + table["board"])
                    assert entry["hand"] == hand_name(evaluate(seven_cards))
                    # The five that make the hand, from the player's own cards first, then the
                    # board's, in the order they were dealt.
                    assert entry["best"] == [card.value + card.suit
                                             for card in best_five(seven_cards)]
                    assert entry["hand"] == hand_name(evaluate(cards(entry["best"])))
                    assert entry["best"] == [card for card in entry["cards"] + table["board"]
                                             if card in entry["best"]]
            else:
                won_by_folding += 1
                assert len(left) == 1
                assert all(message["winners"] == [left[0]["name"]]
                           for message in hand if message["type"] == "pot")
    assert showdowns and won_by_folding


def test_a_pot_goes_to_its_winners_and_any_odd_chips_to_the_first(matches):
    splits = odd_chips = 0
    for previous, message in pairs(matches):
        if message["type"] != "pot":
            continue
        before, after = previous["table"], message["table"]
        assert all(seat["bet"] == 0 for seat in after["seats"])
        assert after["pot"] == before["pot"] - message["amount"]
        share, left_over = divmod(message["amount"], len(message["winners"]))
        assert message["shares"] == [share + left_over] + [share] * (len(message["winners"]) - 1)
        for was, now in zip(before["seats"], after["seats"]):
            won = 0
            if now["name"] in message["winners"]:
                won = message["shares"][message["winners"].index(now["name"])]
            assert now["chips"] == was["chips"] + won
        splits += len(message["winners"]) > 1
        odd_chips += left_over > 0
    assert splits and odd_chips


def chips_in_this_hand(hand, index):
    """What each player has put in so far this hand, as of hand[index], from what they had when
    it started."""
    start, now = hand[0]["table"], hand[index]["table"]
    return {name: seat(start, name)["chips"] + seat(start, name)["bet"]
            - seat(now, name)["chips"] for name in [entry["name"] for entry in now["seats"]]
            if seat(start, name)["place"] is None}


def test_a_bet_nobody_called_goes_back_to_whoever_made_it_as_the_betting_ends(matches):
    seen = set()
    for messages in matches:
        for hand in hands(messages):
            returned = [index for index, message in enumerate(hand)
                        if message["type"] == "returned"]
            # Everything is in by the time the first chips come back out.
            paying = next(index for index, message in enumerate(hand)
                          if message["type"] in ("returned", "pot"))
            put_in = sorted(chips_in_this_hand(hand, paying - 1).items(), key=lambda item: item[1])
            (top, most), second = put_in[-1], put_in[-2][1]
            if not returned:
                # Somebody matched the biggest bet.
                assert most == second
                continue
            (index,) = returned
            message, before, after = hand[index], hand[index - 1]["table"], hand[index]["table"]
            # It's however far the biggest bet went past everyone else's chips in, folded or not.
            assert (message["name"], message["amount"]) == (top, most - second)
            # It comes out of their bet, back to their stack, and out of the pot.
            assert seat(after, top)["chips"] == seat(before, top)["chips"] + message["amount"]
            assert seat(after, top)["bet"] == seat(before, top)["bet"] - message["amount"]
            assert after["pot"] == before["pot"] - message["amount"]
            assert [s for s in after["seats"] if s["name"] != top] == [
                s for s in before["seats"] if s["name"] != top]
            # Nobody acts after it, but the rest of the board can still be dealt.
            assert all(later["type"] != "action" for later in hand[index:])
            seen.add("before more streets" if hand[index + 1]["type"] == "street" else "at the end")
            # Those chips weren't won: the pots are everything else that went in.
            assert sum(pot["amount"] for pot in hand if pot["type"] == "pot") == sum(
                chips for _, chips in put_in) - message["amount"]
            seen.add("won by folding" if not any(m["type"] == "showdown" for m in hand)
                     else "at a showdown")
    assert seen == {"before more streets", "at the end", "won by folding", "at a showdown"}


def test_every_pot_reported_was_won(matches):
    for messages in matches:
        for message in messages:
            if message["type"] == "pot":
                assert message["amount"] > 0
                assert len(message["shares"]) == len(message["winners"]) > 0
                assert all(share > 0 for share in message["shares"])
                assert sum(message["shares"]) == message["amount"]


@pytest.mark.parametrize("bots, chips, blinds, back_to_a_folded_player", [
    (["random", "calling", "random"], 25, (1, 2), False),
    (["random", "random", "calling", "aggressive"], 20, (1, 2), False),
    # Big enough blinds for a big blind to be all-in for less than the small blind, who folds.
    (["random", "random", "random"], 40, (5, 10), True),
])
def test_pots_and_returned_chips_are_the_engines_payouts(bots, chips, blinds,
                                                         back_to_a_folded_player):
    """Plays matches on the engine directly, and compares what it paid at the end of every hand,
    including pots that were all chips nobody called, pots that were partly that, and chips going
    back to a small blind who folded."""
    seen = set()

    def after_hand(number, pots):
        payouts = match.game.payouts
        paid.append(pots_paid(payouts))
        if payouts[-1].uncalled:
            seen.add("a whole pot uncalled" if payouts[-1].is_uncalled_bet else "part uncalled")
            seen.update(["back to a folded player"] if payouts[-1].winners[0].folded else [])
        seen.update(["side pots"] if len(paid[-1]["pots"]) > 1 else [])
    for seed in range(6):
        rng = random.Random(seed)
        seats = [(f"{bot.capitalize()} {number}", AGENTS[bot](random.Random(rng.random())))
                 for number, bot in enumerate(bots, start=1)]
        match = Match(seats, chips, *blinds, rng=random.Random(rng.random()))
        paid = []
        match.run(on_hand=after_hand)
        reported = [{"pots": [[m["amount"], m["winners"]] for m in hand if m["type"] == "pot"],
                     "returned": [[m["name"], m["amount"]] for m in hand
                                  if m["type"] == "returned"]}
                    for hand in hands(watch(bots=bots, chips=chips, small_blind=blinds[0],
                                            big_blind=blinds[1], seed=seed))]
        assert reported == paid
    assert seen == {"a whole pot uncalled", "part uncalled", "side pots"} | (
        {"back to a folded player"} if back_to_a_folded_player else set())


def test_a_folded_small_blind_gets_back_what_a_short_big_blind_cant_win():
    """Two hands with blinds of 5 and 10, reported by the server's reporter. The first leaves A
    with 3 chips: A calls 10 on the button, B folds in the small blind, and C, the big blind,
    raises all-in and A folds. In the second, A is the big blind, all-in for 3, and B on the button
    and C in the small blind fold. B put nothing in, and A can only win 3 from C, so C gets back
    the other 2 of their 5."""
    messages = []
    seats = [("A", scripted("call", "fold")), ("B", scripted("fold", "fold")),
             ("C", scripted("all-in", "fold"))]
    settings = TableSettings(type="start", chips=13, small_blind=5, big_blind=10)
    MatchReporter(settings, seats, 1, random.Random(1),
                  lambda text: messages.append(json.loads(text)), max_hands=2).play()
    assert all(chips_on_table(message["table"]) == 39 for message in messages)
    hand = hands(messages)[1]
    start = hand[0]["table"]
    assert (start["button"], start["small_blind"], start["big_blind"]) == ("B", "C", "A")
    assert [(seat["chips"], seat["bet"]) for seat in start["seats"]] == [(0, 3), (8, 0), (23, 5)]
    assert [(message["type"], message.get("name")) for message in hand] == [
        ("hand_start", None), ("action", "B"), ("action", "C"), ("returned", "C"), ("pot", None)]
    # The chips go back to the small blind as soon as the betting is over, out of their bet.
    folded, returned, pot = hand[2:]
    assert (folded["action"], returned["amount"]) == ("fold", 2)
    assert seat(returned["table"], "C") == {"name": "C", "chips": 25, "bet": 3, "cards": [],
                                            "folded": True, "place": None}
    assert returned["table"]["pot"] == 6
    assert [s for s in returned["table"]["seats"] if s["name"] != "C"] == [
        s for s in folded["table"]["seats"] if s["name"] != "C"]
    # Then the big blind wins the rest: its own 3 and 3 of C's. It's the only pot, so nothing is
    # left in the middle after it, and the web app doesn't call it the main pot.
    assert (pot["amount"], pot["winners"], pot["shares"]) == (6, ["A"], [6])
    assert pot["table"]["pot"] == 0
    assert [(seat["chips"], seat["bet"]) for seat in pot["table"]["seats"]] == [
        (6, 0), (8, 0), (25, 0)]


def test_seats_stay_in_order_and_busted_players_keep_their_place(matches):
    both_at_once = False
    for messages in matches:
        order = [seat["name"] for seat in messages[0]["table"]["seats"]]
        places = {}
        for hand in hands(messages):
            out_this_hand = [message for message in hand if message["type"] == "busted"]
            both_at_once = both_at_once or len(out_this_hand) > 1
            for message in hand:
                assert [seat["name"] for seat in message["table"]["seats"]] == order
                if message["type"] == "busted":
                    assert seat(message["table"], message["name"])["chips"] == 0
                    places[message["name"]] = message["place"]
                assert places == {seat["name"]: seat["place"]
                                  for seat in message["table"]["seats"] if seat["place"]}
            # The worst place goes first.
            found = [message["place"] for message in out_this_hand]
            assert found == sorted(found, reverse=True)
    assert both_at_once


def test_the_standings_rank_everyone_and_agree_with_the_places_they_busted_in(matches):
    for messages in matches:
        over = messages[-1]
        table = over["table"]
        assert over["hands_played"] == table["hand"]
        assert [entry["place"] for entry in over["standings"]] == list(
            range(1, len(table["seats"]) + 1))
        for entry in over["standings"]:
            assert entry["chips"] == seat(table, entry["name"])["chips"]
            assert seat(table, entry["name"])["place"] in (None, entry["place"])
        assert sum(entry["chips"] for entry in over["standings"]) == chips_on_table(table)


def test_players_are_named_after_their_bot_and_seat():
    first = watch(bots=["tuned", "random", "tuned"], chips=10, seed=1)[0]
    assert [seat["name"] for seat in first["table"]["seats"]] == ["Tuned 1", "Random 2", "Tuned 3"]


def test_the_first_message_shows_the_table_before_the_first_hand():
    first = watch(bots=["random", "calling"], chips=30, seed=7)[0]
    assert first["type"] == "match_start"
    assert first["seed"] == 7
    assert first["table"] == {
        "hand": 0, "street": None, "button": None, "small_blind": None, "big_blind": None,
        "board": [], "pot": 0,
        "seats": [{"name": name, "chips": 30, "bet": 0, "cards": [], "folded": False, "place": None}
                  for name in ("Random 1", "Calling 2")]}


def test_all_in_before_the_flop_still_reports_the_whole_board():
    messages = watch(bots=["aggressive", "calling"], chips=4, seed=1)
    types = [message["type"] for message in hands(messages)[0]]
    assert types[:2] == ["hand_start", "action"]
    assert types[types.index("street"):types.index("showdown")] == ["street", "street", "street"]
    assert len(hands(messages)[0][-1]["table"]["board"]) == 5


def test_a_hand_can_have_no_actions_when_the_blinds_put_everyone_all_in():
    messages = watch(bots=["calling", "calling"], chips=1, seed=1)
    hand = hands(messages)[0]
    assert [message["type"] for message in hand][:5] == [
        "hand_start", "street", "street", "street", "showdown"]
    start = hand[0]["table"]
    assert (start["pot"], start["small_blind"], start["big_blind"]) == (2, "Calling 1", "Calling 2")
    assert [(seat["chips"], seat["bet"]) for seat in start["seats"]] == [(0, 1), (0, 1)]


def test_max_hands_ends_a_match_with_the_chip_leader_first():
    messages = watch(bots=["calling", "calling"], chips=100, seed=1, max_hands=5)
    over = messages[-1]
    assert over["hands_played"] == 5
    assert over["standings"][0]["chips"] >= over["standings"][1]["chips"] > 0
    assert not [message for message in messages if message["type"] == "busted"]


def test_the_chips_and_blinds_come_from_the_settings():
    messages = watch(bots=["calling", "calling", "calling"], chips=500, small_blind=5, big_blind=10,
                     seed=1)
    assert all(seat["chips"] == 500 for seat in messages[0]["table"]["seats"])
    table = hands(messages)[0][0]["table"]
    assert seat(table, table["small_blind"])["bet"] == 5
    assert seat(table, table["big_blind"])["bet"] == 10
    assert table["pot"] == 15


def test_a_full_table_at_the_most_chips_and_blinds_adds_up_exactly_in_javascript():
    """The most chips and blinds the server takes still play, and every chip at a full table adds
    up to a whole number JavaScript holds exactly, below 2 ** 53."""
    messages = watch(bots=["calling"] * MAX_PLAYERS, chips=MOST_CHIPS, small_blind=MOST_CHIPS,
                     big_blind=MOST_CHIPS, seed=1)
    assert messages[-1]["type"] == "match_over"
    assert all(chips_on_table(message["table"]) == MAX_PLAYERS * MOST_CHIPS
               for message in messages)
    assert MAX_PLAYERS * MOST_CHIPS < 2 ** 53


def test_the_defaults_seat_one_of_each_bot_for_a_thousand_hands():
    settings = parse(WatchSettings, '{"type": "start"}')
    assert (settings.bots, settings.chips, settings.small_blind, settings.big_blind, settings.seed,
            settings.max_hands) == (list(AGENTS)[:8], 100, 1, 2, None, 1000)


@pytest.mark.parametrize("at", [1, 2, 5, 12])
def test_when_sending_fails_the_match_stops_there(at):
    sent = []

    class BrowserLeft(Exception):
        pass

    def send(text):
        if len(sent) == at:
            raise BrowserLeft
        sent.append(text)

    with pytest.raises(BrowserLeft):
        play_match(WatchSettings(type="start", bots=["calling", "calling"], seed=1), send)
    assert len(sent) == at


def test_the_socket_streams_a_match_and_closes_normally(address):
    start = {"bots": ["tuned", "random", "calling"], "chips": 20, "seed": 7}
    messages = stream(address, start)
    assert messages[-1]["type"] == "match_over"
    assert messages == watch(**start)


def test_the_socket_runs_the_default_match_with_only_a_type(address):
    messages = stream(address, {})
    assert len(messages[0]["table"]["seats"]) == len(list(AGENTS)[:8])
    assert messages[-1]["type"] == "match_over"


@pytest.mark.parametrize("text, problem", [
    ("not json", "Invalid JSON"),
    ('"start"', "object"),
    ('{"chips": 100}', "type"),
    ('{"type": "act"}', "type"),
    ('{"type": "start", "chips": 0}', "chips"),
    ('{"type": "start", "chips": "100"}', "chips"),
    ('{"type": "start", "chips": true}', "chips"),
    ('{"type": "start", "small_blind": 0}', "small_blind"),
    ('{"type": "start", "big_blind": 0}', "big_blind"),
    ('{"type": "start", "chips": 1000000001}',
     "chips: Input should be less than or equal to 1000000000"),
    ('{"type": "start", "small_blind": 1000000001, "big_blind": 1000000001}',
     "small_blind: Input should be less than or equal to 1000000000"),
    ('{"type": "start", "big_blind": 1000000001}',
     "big_blind: Input should be less than or equal to 1000000000"),
    ('{"type": "start", "small_blind": 3, "big_blind": 2}',
     "small_blind can't be more than big_blind"),
    ('{"type": "start", "chips": 0, "seed": "seven"}', "; seed"),
    ('{"type": "start", "bots": ["tuned"]}', "bots"),
    ('{"type": "start", "bots": "tuned"}', "bots"),
    (json.dumps({"type": "start", "bots": ["tuned"] * 9}), "bots"),
    ('{"type": "start", "bots": ["tuned", "wizard"]}',
     "bots: there's no bot called 'wizard', choose from aggressive"),
    ('{"type": "start", "seed": "seven"}', "seed"),
    ('{"type": "start", "max_hands": 0}', "max_hands"),
    ('{"type": "start", "seeds": 7}', "seeds"),
    (b'{"type": "start"}', "not binary"),
])
def test_a_bad_start_gets_an_error_and_a_good_one_still_works(address, text, problem):
    with connect(address, proxy=None) as browser:
        browser.send(text)
        answer = receive(browser)
        assert answer["type"] == "error"
        assert problem in answer["message"]
        browser.send(json.dumps({"type": "start", **SHORT_MATCH}))
        assert read_to_the_end(browser)[-1]["type"] == "match_over"


def test_the_socket_answers_next_to_the_built_web_app(tmp_path):
    (tmp_path / "index.html").write_text("<p>The table</p>")
    with serving(create_app(tmp_path)) as address:
        assert stream(address, SHORT_MATCH)[-1]["type"] == "match_over"


def test_a_browser_leaving_mid_match_ends_it(address, monkeypatch):
    finished = threading.Event()
    sent = []

    def playing(settings, send):
        def counting(text):
            sent.append(text)
            send(text)
        try:
            play_match(settings, counting)
        finally:
            finished.set()
    monkeypatch.setattr("server.app.play_match", playing)

    # Hundreds of thousands of messages if it plays to the end.
    start = {"type": "start", "bots": ["calling", "calling"], "chips": 1000000,
             "max_hands": 20000}
    with connect(address, proxy=None) as browser:
        browser.send(json.dumps(start))
        assert receive(browser)["type"] == "match_start"
    assert finished.wait(timeout=PATIENCE)
    assert len(sent) < 100000


def test_a_browser_leaving_before_it_starts_a_match_is_fine(address):
    with connect(address, proxy=None) as browser:
        browser.send("not json")
        assert receive(browser)["type"] == "error"


def test_matches_at_once_stay_separate(address):
    settings = {"bots": ["random", "calling", "random"], "chips": 40}
    results = {}

    def watch_over_a_socket(key, seed):
        results[key] = stream(address, {**settings, "seed": seed})

    threads = [threading.Thread(target=watch_over_a_socket, args=args)
               for args in (("first", 1), ("again", 1), ("other", 2))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results["first"] == results["again"] == watch(**settings, seed=1)
    assert results["other"] == watch(**settings, seed=2)


class Learning:
    """A bot that plays like agent and keeps what the engine tells it after each hand, the way a
    bot that learns would."""

    def __init__(self, agent):
        self.agent = agent
        self.results = []

    def __call__(self, view):
        return self.agent(view)

    def hand_over(self, result):
        self.results.append(result)


def test_a_bot_that_learns_is_told_how_each_hand_it_played_went():
    messages = []
    learner = Learning(AGENTS["random"](random.Random(3)))
    # The calling bot has no hand_over, and still plays.
    seats = [("Learning 1", learner), ("Calling 2", AGENTS["calling"](random.Random(4))),
             ("Random 3", AGENTS["random"](random.Random(5)))]
    settings = TableSettings(type="start", chips=20)
    MatchReporter(settings, seats, 1, random.Random(1),
                  lambda text: messages.append(json.loads(text))).play()
    # One result for each hand it was dealt into, until it ran out or the match ended.
    dealt_in = [hand for hand in hands(messages)
                if seat(hand[0]["table"], "Learning 1")["place"] is None]
    assert len(dealt_in) > 1
    assert len(learner.results) == len(dealt_in)
    assert {result.name for result in learner.results} == {"Learning 1"}
    # Each one says how that hand ended: the board it ended with.
    assert [list(map(card_text, result.community_cards)) for result in learner.results] == [
        hand[-1]["table"]["board"] for hand in dealt_in]
