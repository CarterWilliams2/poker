"""Pins down the parts of the engine the UI relies on.

The UI workflow runs these on engine pull requests too, as the engine-contract job. A failure there
means the engine change breaks something the UI uses, and the failing test's name starts with the
engine name it pins. It warns the engine team without blocking the PR (rule 6 in the root
CLAUDE.md). If the change merges anyway, the UI team updates the UI code that relies on it, then
the test.

Every name server/engine.py exports is pinned by at least one test here, marked with @pins. When
you export a new name, add tests for the parts of it the UI uses.
"""
import dataclasses
import random
import pytest
from server import engine
from server.engine import (AGENTS, Action, BOTS, Card, Deck, MAX_PLAYERS, MIN_PLAYERS, Match,
                           PotAwarded, Showdown, TableView, best_five, chen_score, evaluate,
                           hand_name)

RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]
SUITS = ["H", "D", "C", "S"]

# The engine names the tests below pin, filled in by @pins as this file loads.
PINNED = set()


def pins(name):
    """Marks a test as pinning part of an engine name that server/engine.py exports."""
    def mark(test):
        PINNED.add(name)
        return test
    return mark


def cards(text):
    """Engine cards from a string like "AS 10H"."""
    return [Card(card[:-1], card[-1]) for card in text.split()]


def deal_all(seed):
    """Every card of a deck shuffled with this seed, as (value, suit), in the order dealt."""
    deck = Deck(random.Random(seed))
    deck.shuffle_deck()
    return [(card.value, card.suit) for card in (deck.get_a_card() for _ in range(52))]


def seated(*bots, seed=1, looking_first=lambda agent: agent):
    """Seats for a Match, named and seeded the way server/watch.py does it."""
    rng = random.Random(seed)
    return [(f"{bot.capitalize()} {number}",
             looking_first(AGENTS[bot](random.Random(rng.random()))))
            for number, bot in enumerate(bots, start=1)]


def watched_match(*bots, chips=100, small_blind=1, big_blind=2, seed=1, look=lambda match: None,
                  on_event=None):
    """A match that calls look just before each bot decides, the way server/watch.py does, and
    passes on_event every event."""
    def looking_first(agent):
        def decide(view):
            look(match)
            return agent(view)
        return decide
    match = Match(seated(*bots, seed=seed, looking_first=looking_first), chips, small_blind,
                  big_blind, rng=random.Random(seed), on_event=on_event)
    return match


def hands_heard(*bots, chips, seeds, small_blind=1, big_blind=2):
    """Plays a match for each seed, and gives each hand as the match after it, what play_hand
    returned, and the Showdown and PotAwarded events heard while it was played, in order."""
    for seed in seeds:
        heard = []
        match = watched_match(*bots, chips=chips, small_blind=small_blind, big_blind=big_blind,
                              seed=seed, on_event=lambda event: heard.append(event)
                              if isinstance(event, (Showdown, PotAwarded)) else None)
        while not match.is_over():
            pots = match.play_hand()
            yield match, pots, list(heard)
            heard.clear()


def test_every_engine_name_the_ui_imports_is_pinned():
    assert PINNED == set(engine.__all__), "Pin each name in server/engine.py's __all__ with @pins"


@pins("Card")
def test_card_takes_a_value_and_a_suit_and_gives_them_back():
    # server/app.py writes a card as its value then its suit, like "10H".
    card = Card("10", "H")
    assert (card.value, card.suit) == ("10", "H")


@pins("Deck")
def test_deck_deals_all_52_cards_once_after_a_shuffle():
    # web/src/cards.ts can only draw these values and suits.
    dealt = deal_all(1)
    assert len(dealt) == 52
    assert set(dealt) == {(value, suit) for value in RANKS for suit in SUITS}


@pins("Deck")
def test_deck_shuffles_the_same_way_for_the_same_seed():
    # /api/deal?seed= relies on this to repeat a deal.
    assert deal_all(7) == deal_all(7)
    assert deal_all(7) != deal_all(8)


@pins("chen_score")
@pytest.mark.parametrize("hand, score", [
    ("AS AH", 20), ("KS AS", 12), ("AS KH", 10), ("8S 8H", 8), ("5S 10S", 2), ("7S 2H", -1)])
def test_chen_score_rates_two_cards_from_minus_1_to_20(hand, score):
    # web/src/StartingHand.tsx calls these strong, playable or weak, and says what the range is.
    assert chen_score(cards(hand)) == score
    assert chen_score(cards(hand)[::-1]) == score


@pins("evaluate")
def test_evaluate_scores_the_better_of_two_hands_higher():
    # server/app.py scores two cards plus the board, and the highest score wins.
    board = cards("2C 7D 9H JS KC")
    assert evaluate(cards("AS AD") + board) > evaluate(cards("3H 4S") + board)


@pins("evaluate")
def test_evaluate_scores_hands_that_play_the_same_five_cards_the_same():
    # server/app.py calls hands with equal scores a tie.
    board = cards("10S JS QS KS AS")
    assert evaluate(cards("2H 3D") + board) == evaluate(cards("4C 5H") + board)


@pins("hand_name")
@pytest.mark.parametrize("seven_cards, name", [
    ("2C 5D 7H 9S JC KD 3H", "High Card"),
    ("2C 2D 7H 9S JC KD 3H", "Pair"),
    ("2C 2D 7H 7S JC KD 3H", "Two Pair"),
    ("2C 2D 2H 7S JC KD 3H", "Three Of A Kind"),
    ("4C 5D 6H 7S 8C KD 2H", "Straight"),
    ("2H 5H 9H JH KH 3C 4D", "Flush"),
    ("2C 2D 2H 7S 7C KD 3H", "Full House"),
    ("2C 2D 2H 2S 7C KD 3H", "Four Of A Kind"),
    ("5S 6S 7S 8S 9S KD 3H", "Straight Flush"),
])
def test_hand_name_gives_the_names_the_ui_shows(seven_cards, name):
    # The deal page shows each hand's name just as the engine gives it.
    assert hand_name(evaluate(cards(seven_cards))) == name


@pins("best_five")
def test_best_five_picks_five_of_the_cards_that_make_the_same_hand():
    # server/watch.py sends them at a showdown, for the web app to pick out on the table, so they
    # have to be five of the seven cards, the player's own first, with the same score as all seven.
    rng = random.Random(1)
    deck = [(value, suit) for value in RANKS for suit in SUITS]
    names = set()
    for _ in range(400):
        seven = [Card(value, suit) for value, suit in rng.sample(deck, 7)]
        best = best_five(seven)
        assert len(best) == 5
        assert all(any(card is given for given in seven) for card in best)
        assert best == sorted(best, key=lambda card: next(
            index for index, given in enumerate(seven) if given is card))
        assert evaluate(best) == evaluate(seven)
        names.add(hand_name(evaluate(best)))
    assert len(names) >= 7


@pins("best_five")
def test_best_five_shows_your_own_card_when_it_plays_as_well_as_the_boards():
    # Four aces on the board, and a nine in your hand and on the board for the kicker: the one in
    # your hand is picked, so the table picks out your card rather than the board's.
    best = best_five(cards("9H 2C AS AD AC AH 9S"))
    assert [card.value + card.suit for card in best] == ["9H", "AS", "AD", "AC", "AH"]


@pins("MIN_PLAYERS")
@pins("MAX_PLAYERS")
def test_a_table_seats_2_to_8():
    # server/watch.py limits the start message to these, and the web app draws this many seats.
    assert (MIN_PLAYERS, MAX_PLAYERS) == (2, 8)


@pins("AGENTS")
def test_agents_makes_a_bot_from_a_seeded_rng():
    # server/watch.py names each seat after the bot, so it needs a word it can capitalize.
    for name, make_bot in AGENTS.items():
        assert name.isalpha()
        assert callable(make_bot(random.Random(1)))


@pins("AGENTS")
def test_agents_has_the_simple_bots_the_samples_use():
    # server/fixtures.py records its sample matches with these.
    assert {"random", "calling"} <= set(AGENTS)


@pins("BOTS")
def test_bots_describes_every_bot_in_agents_in_the_same_order():
    # /api/bots lists each bot by its name in AGENTS, with its description, in the engine's order,
    # for the web app to offer them.
    assert list(BOTS) == list(AGENTS)
    for name, bot in BOTS.items():
        assert bot.build is AGENTS[name]
        assert isinstance(bot.description, str) and bot.description.endswith(".")


@pins("Match")
def test_match_plays_the_same_way_for_the_same_seeds():
    # /ws/watch relies on this to replay a match, and the recorded samples to stay the same.
    def chips_after_each_hand(seed):
        match = watched_match("random", "tuned", "calling", "aggressive", seed=seed)
        chips = []
        match.run(on_hand=lambda number, pots: chips.append([p.chips for p in match.players]))
        return chips

    assert chips_after_each_hand(7) == chips_after_each_hand(7)
    assert chips_after_each_hand(7) != chips_after_each_hand(8)


@pins("Match")
def test_match_plays_a_hand_at_a_time_and_ranks_the_players_at_any_point():
    # server/watch.py plays hand by hand until is_over, or until max_hands or the person playing
    # runs out, finishes each hand with the pots play_hand returns, then reports the standings.
    match = watched_match("calling", "calling", "random", chips=50, seed=3)
    while not match.is_over():
        pots = match.play_hand()
        assert pots and all(amount > 0 and winners for amount, winners in pots)
        standings = match.standings()
        assert set(standings) == set(match.players)
        still_in = [player for player in standings if player.chips > 0]
        assert standings == still_in + match.eliminated[::-1]
        assert [p.chips for p in still_in] == sorted([p.chips for p in still_in], reverse=True)
    assert match.hands_played > 5
    assert [player.chips > 0 for player in match.players].count(True) == 1


@pins("Match")
def test_match_asks_for_at_most_one_action_between_looks():
    # server/watch.py reports chips as of each look, so each look must cover a single action.
    counts = []
    match = watched_match("random", "random", "calling",
                          look=lambda match: counts.append(len(match.game.history)))
    match.run(50, on_hand=lambda number, pots: counts.append(None))
    for before, after in zip(counts, counts[1:]):
        if before is not None and after is not None:
            assert after == before + 1


@pins("Match")
@pytest.mark.parametrize("bots, blinds_at", [(2, [0, 1]), (3, [1, 2]), (8, [1, 2])])
def test_match_has_only_the_blinds_in_at_the_first_look(bots, blinds_at):
    # server/watch.py works out who the blinds are from who has chips in at the first look, with
    # the small blind first, and that the button is the first seat.
    looks = []
    match = watched_match(*["calling"] * bots, look=lambda match: looks.append(
        [(player.name, player.committed_this_hand) for player in match.game.seated]))
    match.play_hand()
    posted = [(index, chips) for index, (_, chips) in enumerate(looks[0]) if chips > 0]
    assert posted == list(zip(blinds_at, [1, 2]))


@pins("Match")
def test_match_seats_start_from_the_button_which_moves_each_hand():
    # server/watch.py takes the first seat as the button.
    match = watched_match("calling", "calling", "calling", chips=1000)
    buttons = []
    match.run(3, on_hand=lambda number, pots: buttons.append(match.game.seated[0].name))
    assert buttons == ["Calling 1", "Calling 2", "Calling 3"]


@pins("Match")
def test_match_only_seats_players_with_chips():
    # server/watch.py treats a player who isn't seated as busted.
    match = watched_match("random", "random", "random", "calling", chips=20, seed=2)
    alive_before = [{player.name for player in match.players}]
    def after_hand(number, pots):
        assert {player.name for player in match.game.seated} == alive_before[-1]
        alive_before.append({player.name for player in match.players if player.chips > 0})
    match.run(on_hand=after_hand)
    assert len(alive_before[-1]) == 1


@pins("Match")
def test_match_keeps_what_each_player_put_in_after_the_hand():
    # server/watch.py works out chips and the pot from committed_this_hand, even after the engine
    # has paid the winners, and the pots paid out are everything that went in.
    match = watched_match("random", "random", "calling", chips=50, seed=3)
    stacks = {player: player.chips for player in match.players}
    def after_hand(number, pots):
        assert sum(amount for amount, _ in pots) == sum(
            player.committed_this_hand for player in match.players)
        won = {player: 0 for player in match.players}
        for amount, winners in pots:
            share, odd_chips = divmod(amount, len(winners))
            for winner in winners:
                won[winner] += share
            won[winners[0]] += odd_chips
        for player in match.players:
            assert player.chips == stacks[player] - player.committed_this_hand + won[player]
            stacks[player] = player.chips
    match.run(on_hand=after_hand)


@pins("Match")
@pins("Showdown")
@pins("PotAwarded")
def test_match_tells_on_event_how_each_hand_ended_before_play_hand_returns():
    # server/watch.py keeps the Showdown and PotAwarded events it hears while a hand is played, and
    # reports them once play_hand has returned: the showdown first, then the pots in order.
    showdowns = 0
    for match, pots, heard in hands_heard("random", "random", "calling", chips=20, seeds=range(5)):
        kinds = [type(event) for event in heard]
        assert kinds == [Showdown] * kinds.count(Showdown) + [PotAwarded] * len(pots)
        assert kinds.count(Showdown) <= 1
        showdowns += kinds.count(Showdown)
    assert showdowns > 0


@pins("Showdown")
def test_showdown_comes_only_with_two_left_and_shows_each_of_them_from_the_button():
    # server/watch.py reports a showdown, turning over these cards and only these, exactly when the
    # engine sends one. Anyone who folded, or won when everyone else folded, keeps theirs hidden.
    seen = set()
    for match, _, heard in hands_heard("random", "aggressive", "calling", "random", chips=30,
                                       seeds=range(8)):
        left = [player for player in match.game.seated if not player.folded]
        shown = [event for event in heard if isinstance(event, Showdown)]
        if len(left) < 2:
            assert shown == []
            seen.add("won by folding")
            continue
        (showdown,) = shown
        assert [hand.name for hand in showdown.hands] == [player.name for player in left]
        assert [tuple(hand.cards) for hand in showdown.hands] == [tuple(p.hand) for p in left]
        assert len(match.game.community_cards) == 5
        seen.add(f"{len(left)} shown")
    assert {"won by folding", "2 shown", "3 shown"} <= seen


@pins("PotAwarded")
def test_potawarded_pays_the_same_pots_as_play_hand_in_the_shares_it_says():
    # server/watch.py pays each winner their share, so the shares have to add up to the pot and be
    # what the engine really paid. The first winner's share has any odd chips.
    seen = set()
    for match, pots, heard in hands_heard("random", "random", "calling", chips=10,
                                          seeds=range(60)):
        awarded = [event for event in heard if isinstance(event, PotAwarded)]
        assert [(event.amount, event.winners) for event in awarded] == [
            (amount, tuple(winner.name for winner in winners)) for amount, winners in pots]
        won = {player.name: 0 for player in match.players}
        for event in awarded:
            assert len(event.shares) == len(event.winners)
            assert sum(event.shares) == event.amount
            assert event.shares[0] == max(event.shares) <= min(event.shares) + 1
            assert set(event.winners) <= set(event.eligible)
            for winner, share in zip(event.winners, event.shares):
                won[winner] += share
            seen.add("split" if len(event.winners) > 1 else "one winner")
            seen.add("odd chips" if len(set(event.shares)) > 1 else "even")
        assert sum(won.values()) == sum(p.committed_this_hand for p in match.game.seated)
    assert seen == {"split", "one winner", "odd chips", "even"}


@pins("PotAwarded")
def test_potawarded_says_which_chips_nobody_called():
    # server/watch.py hands the uncalled chips back to the player who bet them, out of their bet,
    # and reports only the rest of the pot as won. They're the last pot's, it has one winner, and
    # they're however far that player's chips in went past everyone else's, folded players'
    # included. is_uncalled_bet says the whole pot is uncalled, so nothing in it was won.
    seen = set()
    for match, _, heard in hands_heard("random", "aggressive", "calling", chips=30,
                                       seeds=range(12)):
        awarded = [event for event in heard if isinstance(event, PotAwarded)]
        assert all(event.uncalled == 0 for event in awarded[:-1])
        last = awarded[-1]
        assert last.is_uncalled_bet == (last.uncalled == last.amount)
        put_in = sorted((player.committed_this_hand, player.name) for player in match.game.seated)
        (top, top_name), (second, _) = put_in[-1], put_in[-2]
        assert last.uncalled == max(0, top - second)
        if last.uncalled == 0:
            continue
        assert last.winners == (top_name,)
        assert last.shares == (last.amount,)
        seen.add("the whole pot" if last.is_uncalled_bet else "part of the pot")
    assert seen == {"the whole pot", "part of the pot"}


def scripted(*moves):
    """A player who makes these moves in turn: "fold", "check", "call", or "all-in", a raise to
    everything they have."""
    moves = list(moves)

    def decide(view):
        move = moves.pop(0)
        if move == "all-in":
            return Action.RAISE, view.legal.max_raise_to
        return Action(move), 0
    return decide


@pins("Match")
@pins("PotAwarded")
def test_potawarded_gives_a_folded_small_blind_back_what_a_short_big_blind_cant_win_last():
    # Blinds of 5 and 10. The first hand leaves A with 3 chips: A calls 10 on the button, B folds
    # in the small blind, and C, the big blind, raises all-in and A folds. In the second, A is the
    # big blind, all-in for 3, and B on the button and C in the small blind fold. A can only win 3
    # from each of them, so C gets the other 2 back. server/watch.py gives back the last pot's
    # uncalled chips to its first winner before paying any pot, and reports the rest of each pot
    # as won. So those 2 have to be the last pot, all uncalled, with C its only winner.
    heard = []
    seats = [("A", scripted("call", "fold")), ("B", scripted("fold", "fold")),
             ("C", scripted("all-in", "fold"))]
    match = Match(seats, 13, 5, 10, rng=random.Random(1), on_event=lambda event: heard.append(
        event) if isinstance(event, PotAwarded) else None)
    match.play_hand()
    assert [player.chips for player in match.players] == [3, 8, 28]
    heard.clear()
    match.play_hand()
    assert [(player.name, player.committed_this_hand, player.folded)
            for player in match.game.seated] == [("B", 0, True), ("C", 5, True), ("A", 3, False)]
    assert all(event.winners for event in heard)
    assert [event.uncalled for event in heard] == [0, 2]
    won, refund = heard
    assert (won.amount, won.winners, won.shares) == (6, ("A",), (6,))
    assert refund.winners == refund.eligible == ("C",)
    assert refund.uncalled == refund.amount == 2
    assert refund.shares == (2,)
    assert refund.is_uncalled_bet
    assert [player.chips for player in match.players] == [6, 8, 25]


@pins("PotAwarded")
def test_potawarded_only_gives_a_folded_player_chips_back_in_the_last_pot_all_their_own():
    # The same as above, wherever it comes up between bots, heads-up too: server/watch.py credits
    # the last pot's uncalled chips to winners[0], so no pot can have nobody winning it, only the
    # last can have chips nobody called, and chips going back to a folded player have to be all of
    # a pot only they could win.
    seen = set()
    for match, _, heard in hands_heard("random", "random", "random", chips=40, seeds=range(40),
                                       small_blind=5, big_blind=10):
        awarded = [event for event in heard if isinstance(event, PotAwarded)]
        assert all(event.winners for event in awarded)
        assert all(event.uncalled == 0 for event in awarded[:-1])
        folded = {player.name for player in match.game.seated if player.folded}
        for event in awarded:
            if set(event.winners) & folded:
                assert event is awarded[-1]
                assert event.winners == event.eligible and len(event.winners) == 1
                assert event.uncalled == event.amount > 0
                assert event.shares == (event.amount,)
                seen.add(len(match.game.seated))
    assert seen == {2, 3}


@pins("Match")
def test_match_deals_the_rest_of_the_board_without_asking_when_all_are_all_in():
    # server/watch.py reports those streets once the hand is over, since no bot gets to look.
    looks = []
    match = watched_match("aggressive", "calling", chips=4, look=lambda match: looks.append(
        len(match.game.community_cards)))
    match.play_hand()
    assert set(looks) == {0}
    assert len(match.game.community_cards) == 5


@pins("Match")
def test_match_can_play_a_hand_without_asking_anyone_anything():
    # server/watch.py starts a hand at its last look when there was never an earlier one: here the
    # blinds put both players all-in.
    looks = []
    match = watched_match("calling", "calling", chips=1, look=looks.append)
    match.play_hand()
    assert looks == []
    assert [player.committed_this_hand for player in match.game.seated] == [1, 1]
    assert len(match.game.community_cards) == 5


@pins("Match")
def test_match_records_each_action_as_player_street_action_and_amount():
    # server/watch.py reports these, and the amount is the player's total bet this round after a
    # call or raise, and 0 for a check or fold.
    actions = set()
    match = watched_match("random", "random", "calling", "aggressive", chips=50, seed=4)
    def after_hand(number, pots):
        for player, street, action, amount in match.game.history:
            assert player in match.players
            assert street.value in {"preflop", "flop", "turn", "river"}
            actions.add(action.value)
            assert (amount > 0) == (action.value in {"call", "raise"})
    match.run(on_hand=after_hand)
    assert actions == {"fold", "check", "call", "raise"}


@pins("Match")
def test_match_clears_a_folded_players_cards_and_keeps_the_rest_until_the_next_hand():
    # server/watch.py shows a seat's cards until it folds, and reads the showdown's after the hand.
    folds = 0
    match = watched_match("random", "random", "calling", chips=50, seed=5)
    def after_hand(number, pots):
        nonlocal folds
        for player in match.game.seated:
            assert len(player.hand) == (0 if player.folded else 2)
            folds += player.folded
    match.run(on_hand=after_hand)
    assert folds > 0


@pins("Match")
def test_match_lists_busted_players_in_order_and_ranks_the_standings():
    # server/watch.py gives each busted player a place from the order they went out.
    match = watched_match("random", "random", "random", "calling", chips=20, seed=2)
    standings = match.run()
    assert len(match.eliminated) == 3
    still_in = [player for player in match.players if player.chips > 0]
    assert standings == still_in + match.eliminated[::-1]
    assert standings[0].chips == 80


@pins("Action")
def test_action_has_the_moves_the_protocol_names():
    # server/human.py turns the action in an act message into an Action by its value.
    assert [action.value for action in Action] == ["fold", "check", "call", "raise"]
    assert Action("call") is Action.CALL


def cards_in(value):
    """Every Card anywhere in a view, however deep."""
    if isinstance(value, Card):
        return [value]
    if dataclasses.is_dataclass(value):
        return [card for field in dataclasses.fields(value)
                for card in cards_in(getattr(value, field.name))]
    if isinstance(value, (list, tuple)):
        return [card for item in value for card in cards_in(item)]
    return []


def human_match(decide, *bots, chips=50, seed=1):
    """A match with a seat called You first, played by decide, as server/human.py seats it."""
    rng = random.Random(seed)
    seats = [("You", decide)] + [(f"{bot.capitalize()} {number}",
                                  AGENTS[bot](random.Random(rng.random())))
                                 for number, bot in enumerate(bots, start=2)]
    return Match(seats, chips, 1, 2, rng=random.Random(rng.random()))


@pins("TableView")
def test_tableview_for_player_shows_only_their_own_cards_and_the_board():
    # server/watch.py deals the person playing their cards from their own view, and every other
    # seat in it gets face-down cards.
    views = []
    match = None

    def decide(view):
        views.append((view, TableView.for_player(match.players[0], match.game), match.game.seated))
        return (Action.CHECK, 0) if view.legal.can_check else (Action.CALL, 0)
    for seed in range(5):
        match = human_match(decide, "calling", "random", "calling", seed=seed)
        while not match.is_over() and match.players[0] not in match.eliminated:
            match.play_hand()
    assert len(views) > 50
    assert any(len(view.community_cards) == 5 for view, _, _ in views)
    for view, again, seated in views:
        assert view == again
        assert view.name == "You"
        assert len(view.hand) == 2
        assert cards_in(view) == [*view.hand, *view.community_cards]
        assert [seat.name for seat in view.seats] == [player.name for player in seated]


@pins("Match")
@pins("TableView")
def test_tableview_legal_says_which_of_fold_check_and_call_the_game_takes():
    # server/human.py lets the person fold any time, check only when can_check, and call only when
    # can_call, so the match never gets a move it refuses. Calling costs to_call, at most their
    # stack. The game takes exactly those, so a call always puts chips in, never standing for a
    # check.
    seen = set()
    match = None

    def decide(view):
        legal = view.legal
        assert legal.can_check == (legal.to_call == 0) != legal.can_call
        assert 0 <= legal.to_call <= view.chips
        game, you = match.game, match.players[0]
        assert [game.is_legal(you, action, 0) for action in (Action.FOLD, Action.CHECK,
                                                             Action.CALL)] == [
            True, legal.can_check, legal.can_call]
        seen.add((legal.can_check, legal.to_call == view.chips))
        allowed = [Action.FOLD] + ([Action.CHECK] if legal.can_check else [Action.CALL])
        return rng.choice(allowed), 0
    for seed in range(30):
        rng = random.Random(seed)
        match = human_match(decide, "random", "aggressive", "calling", chips=30, seed=seed)
        while not match.is_over() and match.players[0] not in match.eliminated:
            match.play_hand()
    assert seen == {(True, False), (False, False), (False, True)}


@pins("TableView")
def test_a_check_that_tableview_legal_rules_out_stops_the_match():
    # So server/human.py has to check every move itself before passing it on.
    match = human_match(lambda view: (Action.CHECK, 0), "aggressive")
    with pytest.raises(Exception, match="You tried to check"):
        while True:
            match.play_hand()


@pins("Match")
def test_a_call_with_nothing_to_call_stops_the_match():
    # The same goes for calling when there's no bet: server/human.py turns it down, and a bot
    # can't make one either. Here you call the big blind from the small blind, the calling bot
    # checks, and on the flop, with nothing to call, you call again.
    match = human_match(lambda view: (Action.CALL, 0), "calling")
    with pytest.raises(Exception, match="You tried to call"):
        while not match.is_over():
            match.play_hand()
    assert match.game.street.value == "flop"


@pins("TableView")
def test_tableview_legal_raises_to_exactly_the_totals_the_game_takes():
    # server/human.py takes a raise to any total from min_raise_to to max_raise_to, and none when
    # can_raise is false, so these have to be exactly the totals the game takes. That covers the
    # smallest raise, a short all-in, and a short all-in not reopening the betting.
    seen = set()
    match = None

    def decide(view):
        game, you = match.game, match.players[0]
        legal = view.legal
        all_in = view.committed_this_round + view.chips
        taken = [amount for amount in range(all_in + 2) if game.is_legal(you, Action.RAISE, amount)]
        if legal.can_raise:
            assert taken == list(range(legal.min_raise_to, legal.max_raise_to + 1))
            assert legal.max_raise_to == all_in
            seen.add("only all-in" if legal.min_raise_to == legal.max_raise_to else "a range")
        else:
            assert legal.min_raise_to is legal.max_raise_to is None
            assert taken == []
            can_act = [seat for seat in view.opponents if not seat.folded and seat.chips > 0]
            if view.chips <= legal.to_call:
                seen.add("calling is all-in")
            else:
                seen.add("not reopened" if can_act else "nobody left to call")
        if legal.can_raise and rng.random() < 0.4:
            return Action.RAISE, rng.choice([legal.min_raise_to, legal.max_raise_to])
        return (Action.CHECK, 0) if legal.can_check else (Action.CALL, 0)
    # Betting that isn't reopened only comes up now and then. The last two games have it.
    games = [(("random", "aggressive", "calling"), 30, seed) for seed in range(40)]
    games += [(("random", "random", "calling", "calling"), 60, 3),
              (("aggressive", "random", "random"), 40, 47)]
    for bots, chips, seed in games:
        rng = random.Random(seed)
        match = human_match(decide, *bots, chips=chips, seed=seed)
        while not match.is_over() and match.players[0] not in match.eliminated:
            match.play_hand()
    # With chips to spare, raising is shut when nobody is left to call it, or when a short all-in
    # hasn't put the bet up by a full raise since you last acted.
    assert seen == {"a range", "only all-in", "calling is all-in", "nobody left to call",
                    "not reopened"}

