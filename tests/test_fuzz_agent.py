import random
from collections import Counter
from conftest import LOOK, view_at
from fuzz_agent import FuzzAgent, legal_moves
from game import Action

FOLD = (Action.FOLD, 0)
CHECK = (Action.CHECK, 0)
CALL = (Action.CALL, 0)


def raises(low, high):
    return [(Action.RAISE, total) for total in range(low, high + 1)]


def test_facing_a_bet_every_move_is_fold_call_or_each_raise_total():
    # Blinds of 5 and 10. A acts first with 30 chips: the smallest raise is to 20.
    assert legal_moves(view_at([30, 100, 100], [LOOK]).legal) == [FOLD, CALL] + raises(20, 30)


def test_with_nothing_to_call_folding_is_still_a_move():
    # A and B call, so the big blind C can check, or fold anyway.
    assert legal_moves(view_at([100, 100, 100], [CALL, CALL, LOOK]).legal) == \
        [FOLD, CHECK] + raises(20, 100)


def test_a_short_stack_can_only_raise_all_in():
    assert legal_moves(view_at([15, 100, 100], [LOOK]).legal) == [FOLD, CALL, (Action.RAISE, 15)]


def test_no_raises_once_a_short_all_in_has_closed_the_betting():
    # D raises to 30, A calls, B folds, and C goes all in for 35, less than a full raise. That
    # doesn't reopen the betting for D, though A still has chips to call a raise.
    view = view_at([200, 200, 35, 200],
                   [(Action.RAISE, 30), CALL, FOLD, (Action.RAISE, 35), LOOK])
    assert view.name == "D"
    assert legal_moves(view.legal) == [FOLD, CALL]


def test_picks_uniformly_among_every_legal_move():
    # The same draw as choosing from the whole list, so every move is equally likely.
    closed = [(Action.RAISE, 30), CALL, FOLD, (Action.RAISE, 35)]
    for chips, before in [([30, 100, 100], []), ([100, 100, 100], [CALL, CALL]),
                          ([200, 200, 35, 200], closed)]:
        view = view_at(chips, before + [LOOK])
        moves = legal_moves(view.legal)
        for seed in range(50):
            assert FuzzAgent(random.Random(seed))(view) == random.Random(seed).choice(moves)


def test_every_move_comes_up_including_folding_when_it_could_check():
    view = view_at([30, 100, 100], [CALL, CALL, LOOK])
    agent = FuzzAgent(random.Random(3))
    picked = Counter(agent(view) for _ in range(2000))
    assert set(picked) == set(legal_moves(view.legal))
    assert picked[FOLD] > 0


def test_uses_its_own_random_source_by_default():
    assert isinstance(FuzzAgent()._rng, random.Random)
