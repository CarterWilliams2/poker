import dataclasses
import itertools
import random
import pytest
from agents import AGENTS
from card import Card
from deck import Deck
from game import Action
from hand_evaluator import VALUE_RANKS, evaluate
from hand_strength_agent import (RANGE_TRIES, TIGHT_SETTINGS, TUNED_SETTINGS, Equity,
                                 HandStrengthAgent, call_price, chen_score, equity, equity_parts)
from random_agent import RandomAgent
from simulation import CashSimulation, Simulation
from conftest import LOOK, cards, view_at

FOLD = (Action.FOLD, 0)
CHECK = (Action.CHECK, 0)
CALL = (Action.CALL, 0)

# Like the default three-handed deck, but C holds 9S 8S, so it flops middle pair on A 9 4.
C_SUITED_CONNECTORS = "AS KS 9S AH KH 8S 3D AD 9C 4S 5D JH 6D 8C"


def decide(chips, actions, deck=None, **settings):
    """Asks a seeded agent what it would do at the LOOK marker."""
    view = view_at(chips, actions, deck) if deck else view_at(chips, actions)
    return HandStrengthAgent(random.Random(0), **settings)(view)


@pytest.mark.parametrize("hand, expected", [
    ("AS AH", 20),
    ("KS KH", 16),
    ("2S 2H", 5),
    ("AS KS", 12),
    ("AS KH", 10),
    ("JS 10S", 9),
    ("5S 4S", 6),
    ("QS 9H", 5),
    ("7S 2H", -1),
])
def test_chen_score(hand, expected):
    assert chen_score(cards(hand)) == expected


def test_equity_is_certain_with_an_unbeatable_hand():
    # Four aces on the turn: only a straight flush could beat them, and no card left makes one.
    assert equity(cards("AS AH"), cards("AD AC 4S 9H"), 3, 50, random.Random(0)) == 1


@pytest.mark.parametrize("opponents", [1, 2, 3, 7])
def test_equity_splits_a_tie_between_every_hand_in_it(opponents):
    # Everyone plays the royal flush on the board, so each gets an even share of the pot.
    board = cards("AS KS QS JS 10S")
    share = pytest.approx(1 / (1 + opponents))
    assert equity(cards("2C 3D"), board, opponents, 50, random.Random(0)) == share
    assert equity_parts(cards("2C 3D"), board, opponents, 50, random.Random(0)) == (0, 1, share)


def test_a_tie_only_counts_the_hands_tied_for_best():
    # On 2 3 4 5 with the river to come, anyone with a 6 or an ace has a straight, so a
    # straight ties with some hands and not others, and loses to a better straight.
    board = cards("2C 3D 4H 5S")
    rng = random.Random(0)
    parts = equity_parts(cards("6C 9D"), board, 3, 400, rng)
    # Worked out on the same samples, sample by sample.
    again = random.Random(0)
    seen = {(card.value, card.suit) for card in cards("6C 9D") + board}
    unseen = [Card(value, suit) for value in VALUE_RANKS for suit in "HDCS"
              if (value, suit) not in seen]
    shares = []
    for _ in range(400):
        dealt = again.sample(unseen, 7)
        final = board + dealt[:1]
        mine = evaluate(cards("6C 9D") + final)
        theirs = [evaluate(dealt[i:i + 2] + final) for i in (1, 3, 5)]
        best = max(theirs)
        shares.append(1 if mine > best else 1 / (1 + theirs.count(best)) if mine == best else 0)
    assert parts.win == sum(share == 1 for share in shares) / 400
    assert parts.tie == sum(0 < share < 1 for share in shares) / 400
    assert parts.share == sum(shares) / 400 == equity(cards("6C 9D"), board, 3, 400,
                                                      random.Random(0))
    # Ties of two, three and four hands all came up.
    assert {share for share in shares if 0 < share < 1} == {1 / 2, 1 / 3, 1 / 4}
    assert isinstance(parts.share, float) and rng.getstate() == again.getstate()


def test_equity_drops_with_more_opponents():
    one = equity(cards("QS QH"), cards("2D 7C 8S"), 1, 200, random.Random(0))
    three = equity(cards("QS QH"), cards("2D 7C 8S"), 3, 200, random.Random(0))
    assert one > three


def test_equity_counts_draws():
    # Nine high with four hearts is behind almost every hand right now, but makes a flush on
    # about a third of turns and rivers, so its equity heads-up is well over that.
    assert equity(cards("9H 8H"), cards("2H 5H KC"), 1, 400, random.Random(0)) > 0.45


def test_a_missed_draw_is_worth_little_on_the_river():
    # The same draw once the turn and river have missed: just nine high, with nothing to come.
    river = cards("2H 5H KC JS 3D")
    assert equity(cards("9H 8H"), river, 1, 400, random.Random(0)) < 0.2


def test_a_raiser_with_a_strong_range_beats_an_overpair_far_more_often():
    # Queens on a low board are well ahead of random cards, but a raiser who only holds kings
    # or aces (a Chen score of 16 or more) has them crushed.
    board = cards("2D 7C 8S")
    anyone = equity(cards("QS QH"), board, 1, 300, random.Random(0))
    raiser = equity(cards("QS QH"), board, 1, 300, random.Random(0), raisers=1, raiser_floor=16)
    assert anyone > 0.75
    assert raiser < 0.25


def test_a_floor_of_minus_one_deals_raisers_anything():
    board = cards("2D 7C 8S")
    assert (equity(cards("QS QH"), board, 2, 100, random.Random(0), raisers=2, raiser_floor=-1)
            == equity(cards("QS QH"), board, 2, 100, random.Random(0)))


def test_a_raiser_gets_random_cards_once_its_range_runs_out():
    # Only aces score 20, and the four left make just two pairs of aces, so the third raiser
    # can never be dealt one and gets random cards instead. Kings rarely beat two pairs of aces.
    hand, board = cards("KS KH"), cards("2D 7C 8S")
    assert equity(hand, board, 3, 100, random.Random(0), raisers=3, raiser_floor=20) < 0.15
    assert equity(hand, board, 3, 100, random.Random(0)) > 0.5


def test_a_range_with_no_hands_left_deals_random_cards():
    # Three aces are out, so nobody can hold two: the raiser is dealt anything.
    hand, board = cards("AS AH"), cards("AD 7C 8S")
    assert (equity(hand, board, 1, 100, random.Random(0), raisers=1, raiser_floor=20)
            == equity(hand, board, 1, 100, random.Random(0)))


@pytest.mark.parametrize("actions, expected", [
    # Everyone limps, so nobody raised.
    ([CALL, CALL, CHECK, LOOK], 0),
    # A raises and B calls: A raised.
    ([(Action.RAISE, 30), CALL, FOLD, LOOK], 1),
    # B re-raises A and A calls. B is the one asking, so only A counts.
    ([(Action.RAISE, 30), (Action.RAISE, 90), FOLD, CALL, LOOK], 1),
    # A raises, C re-raises and A folds: a raiser who folded doesn't count.
    ([(Action.RAISE, 30), CALL, (Action.RAISE, 90), FOLD, CALL, LOOK], 1),
    # A and C both raise and both stay in.
    ([(Action.RAISE, 30), CALL, (Action.RAISE, 90), CALL, CALL, LOOK], 2),
])
def test_counts_opponents_still_in_who_raised_before_the_flop(monkeypatch, actions, expected):
    calls = []
    monkeypatch.setattr("hand_strength_agent.equity",
                        lambda *args: calls.append(args[5:]) or 0)
    decide([200, 200, 200], actions, raiser_floor=9)
    assert calls == [(expected, 9)]


def test_raises_a_strong_hand_by_the_pot():
    # A has aces and acts first: the pot is 15 and calling costs 10, so a pot raise is to 35.
    assert decide([100, 100, 100], [LOOK]) == (Action.RAISE, 35)


def test_folds_a_weak_hand_to_a_raise():
    # C has 7-2.
    assert decide([100, 100, 100], [(Action.RAISE, 30), CALL, LOOK]) == FOLD


def test_checks_a_weak_hand_when_it_is_free():
    # Everyone limps, so C, the big blind, can check 7-2.
    assert decide([100, 100, 100], [CALL, CALL, LOOK]) == CHECK


def test_calls_a_medium_hand_preflop():
    # C has 9-8 suited, a Chen score of 8: good enough to call, not to raise.
    assert decide([100, 100, 100], [(Action.RAISE, 30), CALL, LOOK], C_SUITED_CONNECTORS) == CALL


def test_calls_a_strong_hand_when_raising_is_not_allowed():
    # B has kings but only 15 chips, short of a raise over A's 30, so it calls all-in.
    assert decide([100, 15, 100], [(Action.RAISE, 30), LOOK]) == CALL


def test_raise_is_capped_at_all_in():
    # A has aces and 20 chips: a pot raise to 35 is more than it has.
    assert decide([20, 100, 100], [LOOK]) == (Action.RAISE, 20)


def test_raise_is_at_least_the_minimum():
    # Real pots are never this small, but a pot raise should still never fall below the
    # minimum raise to 20.
    view = dataclasses.replace(view_at([100, 100, 100], [LOOK]), pot=0)
    assert HandStrengthAgent(random.Random(0))._raise_to(view) == 20


def test_raise_size_scales_the_raise():
    # Half the pot after calling is 12.5, which rounds to 12 on top of the 10 to call.
    assert decide([100, 100, 100], [LOOK], raise_size=0.5) == (Action.RAISE, 22)


def test_raises_after_the_flop_with_a_strong_hand():
    # A flops a set of aces after B checks. The pot is 70 and A has 70 left, so it bets it all.
    actions = [(Action.RAISE, 30), CALL, FOLD, CHECK, LOOK]
    assert decide([100, 100, 100], actions) == (Action.RAISE, 70)


def test_calls_after_the_flop_when_the_price_is_right():
    # Everyone limps. On A 9 4, B bets 30 into 30: C needs a better than 1 in 3 chance to call,
    # and middle pair against two random hands is well above that, but short of raising.
    actions = [CALL, CALL, CHECK, (Action.RAISE, 30), LOOK]
    assert decide([100, 100, 100], actions, C_SUITED_CONNECTORS) == CALL


def test_call_margin_demands_a_better_price():
    # Middle pair's chance here is about 55%. Asking for 30 points more than the 1 in 3 price
    # turns the call into a fold.
    actions = [CALL, CALL, CHECK, (Action.RAISE, 30), LOOK]
    assert decide([100, 100, 100], actions, C_SUITED_CONNECTORS, call_margin=0.3) == FOLD


def test_folds_after_the_flop_when_the_price_is_wrong():
    # Same spot, but C has 7-2 and almost never has the best hand.
    actions = [CALL, CALL, CHECK, (Action.RAISE, 30), LOOK]
    assert decide([100, 100, 100], actions) == FOLD


def test_folded_players_do_not_count_as_opponents(monkeypatch):
    counts = []
    monkeypatch.setattr("hand_strength_agent.equity",
                        lambda hand, board, opponents, *rest: counts.append(opponents) or 0)
    # A raises, B calls and C folds, so on the flop B faces one opponent.
    decide([100, 100, 100], [(Action.RAISE, 30), CALL, FOLD, LOOK])
    assert counts == [1]


def test_settings_change_the_thresholds():
    # With a call threshold of 9, 9-8 suited (a Chen score of 8) folds to the raise instead.
    actions = [(Action.RAISE, 30), CALL, LOOK]
    assert decide([100, 100, 100], actions, C_SUITED_CONNECTORS, preflop_call=9) == FOLD


def test_beats_random_agents_heads_up():
    seats = [("Strength", HandStrengthAgent(random.Random(1), samples=30)),
             ("Random", RandomAgent(random.Random(2)))]
    record = CashSimulation(seats, 100, 1, 2, rng=random.Random(0)).run(80).records["Strength"]
    # Ahead by more than the margin of error, not just ahead.
    assert record.bb_per_100 - record.margin > 0


def test_uses_its_own_random_source_by_default():
    assert isinstance(HandStrengthAgent()._rng, random.Random)


def test_tuned_settings_build_an_agent():
    agent = HandStrengthAgent(random.Random(0), **TUNED_SETTINGS)
    assert agent._call_margin == TUNED_SETTINGS["call_margin"]
    assert agent._raise_size == TUNED_SETTINGS["raise_size"]


def test_tight_settings_raise_strong_hands_and_fold_the_rest():
    # A raises aces. With 9-8 suited (a Chen score of 8) C raises the limps, but with 7-2 it
    # folds to a raise.
    assert decide([100, 100, 100], [LOOK], **TIGHT_SETTINGS)[0] == Action.RAISE
    assert decide([100, 100, 100], [CALL, CALL, LOOK], C_SUITED_CONNECTORS,
                  **TIGHT_SETTINGS)[0] == Action.RAISE
    assert decide([100, 100, 100], [(Action.RAISE, 30), CALL, LOOK], **TIGHT_SETTINGS) == FOLD


# The equity estimate as it was before it worked on card codes, kept to check that the faster
# one makes exactly the same draws and gives exactly the same answers.

def old_equity(hand, board, opponents, samples, rng, raisers=0, raiser_floor=-1):
    seen = {(card.value, card.suit) for card in hand + board}
    unseen = [Card(value, suit) for value in VALUE_RANKS for suit in "HDCS"
              if (value, suit) not in seen]
    to_come = 5 - len(board)
    in_range = []
    if raisers and raiser_floor > -1:
        in_range = [pair for pair in itertools.combinations(unseen, 2)
                    if chen_score(list(pair)) >= raiser_floor]
    total = 0.0
    for _ in range(samples):
        if in_range:
            taken = []
            for _ in range(raisers):
                for _ in range(RANGE_TRIES):
                    pair = rng.choice(in_range)
                    if pair[0] not in taken and pair[1] not in taken:
                        taken.extend(pair)
                        break
            rest = rng.sample([card for card in unseen if card not in taken],
                              2 * opponents + to_come - len(taken))
            dealt = rest + taken
        else:
            dealt = rng.sample(unseen, 2 * opponents + to_come)
        final_board = board + dealt[:to_come]
        mine = evaluate(hand + final_board)
        best = max(evaluate(dealt[i:i + 2] + final_board)
                   for i in range(to_come, len(dealt), 2))
        ties = [evaluate(dealt[i:i + 2] + final_board)
                for i in range(to_come, len(dealt), 2)].count(best)
        total += 1.0 if mine > best else 1 / (1 + ties) if mine == best else 0.0
    return total / samples


def test_equity_gives_exactly_what_it_did_on_card_objects():
    rng = random.Random(0)
    deck = Deck()._cards
    ranged = 0
    for case in range(300):
        board_size = rng.choice([3, 4, 5])
        dealt = rng.sample(deck, 2 + board_size)
        opponents = rng.randint(1, 7)
        raisers = rng.choice([0, 0, rng.randint(1, opponents)])
        floor = rng.choice([-1, 5, 9, 14, 20])
        args = (dealt[:2], dealt[2:], opponents, 30)
        mine, theirs = random.Random(case), random.Random(case)
        assert equity(*args, mine, raisers, floor) == old_equity(*args, theirs, raisers, floor)
        # Both made the same draws, so left their random sources in the same state.
        assert mine.getstate() == theirs.getstate()
        ranged += raisers > 0 and floor > -1
    # Enough of them dealt raisers from a range for that path to count.
    assert ranged > 50


def test_seeded_results_are_pinned():
    # Recorded on main before equity worked on card codes, which changed nothing. The
    # tournament was recorded again once calls were priced on what they can win and ties
    # were split between every hand in them, which changed how short stacks play.
    seats = [("Tuned", AGENTS["tuned"](random.Random(1))), ("Tight", AGENTS["tight"](random.Random(2)))]
    results = CashSimulation(seats, 100, 1, 2, rng=random.Random(3)).run(20)
    assert results.records["Tuned"].deals == [
        0.75, 23.5, 0.0, -24.75, 0.0, 0.75, -4.25, 0.75, 0.75, 0.0, -0.25, -0.25, -1.0, -0.25,
        0.0, -4.0, -0.25, -0.25, -13.25, 0.0]
    four = [(name, AGENTS[name](random.Random(10 + i)))
            for i, name in enumerate(["tuned", "tight", "strength", "random"])]
    results = Simulation(four, 60, 1, 2, max_hands=200, rng=random.Random(4)).run(3)
    assert results.hands == 211
    assert {name: record.places for name, record in results.records.items()} == {
        "tuned": [4, 4, 3], "tight": [3, 1, 2], "strength": [2, 2, 1], "random": [1, 3, 4]}


def test_the_call_price_is_the_share_of_what_calling_can_win_that_it_costs():
    view = view_at([100, 1000], [CALL, CHECK, (Action.RAISE, 500), LOOK])
    assert call_price(view) == 90 / 200
    # A view built without winnable falls back on the whole pot after calling.
    without = dataclasses.replace(view, winnable=None, to_call_matched=None)
    assert call_price(without) == 90 / (520 + 90)
    # As does a view missing either one, such as one built by hand with only winnable.
    for missing in ("winnable", "to_call_matched"):
        assert call_price(dataclasses.replace(view, **{missing: None})) == 90 / (520 + 90)
    # Only the part of a call someone can match is at risk: against a big blind all in for
    # 7, calling 5 more risks 2 to win 14.
    assert call_price(view_at([100, 7], [LOOK])) == 2 / 14


@pytest.mark.parametrize("bot", ["strength", "tuned", "tight", "sharp"])
@pytest.mark.parametrize("chance", [0.1, 0.235, 0.4, 0.46, 0.55, 0.7, 0.95])
def test_a_bet_past_what_it_can_call_with_is_priced_like_one_it_can(monkeypatch, bot, chance):
    # Heads-up, A limps, and has 90 left on the flop. Facing a bet of 90 or of 500, it can win
    # the same 200, so it decides the same way. At 23.5% it used to fold to 90 but call 500.
    module = "sharp_agent" if bot == "sharp" else "hand_strength_agent"
    monkeypatch.setattr(f"{module}.equity", lambda *args: chance)
    decisions = [AGENTS[bot](random.Random(0))(view_at([100, 1000], [CALL, CHECK, (Action.RAISE, bet), LOOK]))
                 for bet in (90, 500)]
    assert decisions[0] == decisions[1]
    if chance == 0.235:
        assert decisions[0] == FOLD
