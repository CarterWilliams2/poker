import random
import pytest
import solver_checking
import solver_game as g
from solver_checking import Mismatch, check_hand, check_hands, check_many


def play(state, *moves):
    """Applies moves, each an action or (action, amount)."""
    for move in moves:
        action, amount = move if isinstance(move, tuple) else (move, 0)
        state = g.apply(state, action, amount)
    return state


def test_the_button_acts_first_before_the_flop_and_last_after_it():
    state = g.start((100, 100), 1, 2)
    assert (g.actor(state), g.legal(state)) == (0, (False, 1, 4, 100))
    state = play(state, g.CALL)
    assert (g.actor(state), g.legal(state)) == (1, (True, 0, 4, 100))
    state = play(state, g.CHECK)
    assert state[0] == g.FLOP and g.actor(state) == 1
    assert g.legal(state) == (True, 0, 2, 98)


def test_a_raise_sets_the_next_minimum_raise():
    state = play(g.start((100, 100), 1, 2), (g.RAISE, 7))
    # The raise added 5 to the bet of 2, so the next one must add at least 5 more.
    assert g.legal(state) == (False, 5, 12, 100)


def test_streets_run_to_a_showdown():
    state = play(g.start((100, 100), 1, 2), g.CALL, g.CHECK, *[g.CHECK] * 6)
    assert g.is_over(state) and g.actor(state) is None
    assert [g.won(state, result) for result in (1, 0, -1)] == [2, 0, -2]


def test_a_fold_loses_only_what_the_other_seat_matched():
    state = play(g.start((100, 100), 1, 2), (g.RAISE, 30), g.FOLD)
    assert g.won(state) == 2
    # The big blind has one chip, so the button's other four go back when it folds.
    state = play(g.start((7, 1), 5, 10), g.FOLD)
    assert g.won(state) == -1


def test_short_blinds_post_what_they_have():
    state = g.start((3, 1), 5, 10)
    # Both are all in from the blinds, so the hand goes straight to a showdown.
    assert g.is_over(state) and g.won(state, 1) == 1 and g.won(state, -1) == -1
    state = g.start((50, 4), 1, 10)
    # The big blind is all in for 4, but the bet to call is still the full blind.
    assert g.legal(state) == (False, 9, None, None)


def test_nobody_may_raise_an_all_in_player():
    # The button raises to 20; the big blind goes all in for 25, a raise of only 5.
    state = play(g.start((100, 25), 1, 2), (g.RAISE, 20), (g.RAISE, 25))
    assert g.legal(state) == (False, 5, None, None)
    state = play(g.start((100, 100), 1, 2), (g.RAISE, 20))
    assert g.legal(state)[2:] == (38, 100)


def test_a_seat_that_has_matched_an_all_in_has_nothing_left_to_do():
    state = play(g.start((100, 30), 1, 2), g.CALL, (g.RAISE, 30), g.CALL)
    assert g.is_over(state) and g.won(state, 1) == 30


def test_illegal_actions_are_refused():
    state = g.start((100, 100), 1, 2)
    with pytest.raises(ValueError, match="check"):
        g.apply(state, g.CHECK)
    with pytest.raises(ValueError, match="raise to 3"):
        g.apply(state, g.RAISE, 3)
    with pytest.raises(ValueError, match="Unknown"):
        g.apply(state, 9)
    with pytest.raises(ValueError, match="call"):
        g.apply(play(state, g.CALL), g.CALL)
    with pytest.raises(ValueError, match="isn't over"):
        g.won(state)
    with pytest.raises(ValueError, match="is over"):
        g.apply(play(state, g.FOLD), g.CALL)


@pytest.mark.parametrize("chips, small, big", [((0, 5), 1, 2), ((5, 5), 0, 2), ((5, 5), 3, 2)])
def test_bad_starts_are_refused(chips, small, big):
    with pytest.raises(ValueError):
        g.start(chips, small, big)


def test_abstract_actions_size_raises_by_the_pot_after_calling():
    state = g.start((100, 100), 1, 2)
    # The pot after calling is 4: half of it is a raise to 4, all of it to 6.
    assert g.abstract_actions(state) == [(g.FOLD, 0), (g.CALL, 0), (g.RAISE, 4),
                                         (g.RAISE, 6), (g.RAISE, 100)]
    flop = play(state, g.CALL, g.CHECK)
    # Half of 4 is 2, which is also the least bet, so it's listed once.
    assert g.abstract_actions(flop, (0.25, 0.5)) == [(g.CHECK, 0), (g.RAISE, 2), (g.RAISE, 98)]
    assert g.abstract_actions(play(state, (g.RAISE, 100))) == [(g.FOLD, 0), (g.CALL, 0)]


# Against Game

def test_the_model_matches_game_on_random_hands():
    assert check_hands(3000, 1) > 6000


def test_hands_can_be_checked_in_worker_processes():
    assert check_many(300, 2, workers=2, chunk=100) == (300, check_many(300, 2, chunk=100)[1])


def test_random_setups_reach_short_and_deep_stacks():
    rng = random.Random(3)
    setups = [solver_checking.random_setup(rng) for _ in range(500)]
    assert any(min(chips) < small for chips, small, _ in setups)
    assert any(min(chips) > 100 * big for chips, _, big in setups)


@pytest.mark.parametrize("break_it, message", [
    (lambda m: m.setattr(g, "legal", lambda state: (True, 0, None, None)), "Legal actions"),
    (lambda m: m.setattr(g, "actor", lambda state: 1), "the model asks seat 1"),
    (lambda m: m.setattr(g, "is_over", lambda state: True), "says the hand is over"),
    (lambda m: m.setattr(g, "won", lambda state, showdown=0: 12345), "won"),
    (lambda m: m.setattr(g, "apply", lambda state, action, amount=0: state), "in Game but not"),
])
def test_disagreements_are_reported(monkeypatch, break_it, message):
    break_it(monkeypatch)
    with pytest.raises(Mismatch, match=message):
        check_hands(200, 4)


def test_a_model_hand_left_unfinished_is_reported(monkeypatch):
    real = g.is_over
    monkeypatch.setattr(g, "is_over", lambda state: real(state) and False)
    monkeypatch.setattr(g, "actor", lambda state: None if real(state) else state[7][0])
    with pytest.raises(Mismatch, match="has seat None to act"):
        for seed in range(50):
            check_hand(random.Random(seed))


def test_winnings_that_dont_add_up_are_reported(monkeypatch):
    real = solver_checking.Game.play_hand

    def play_hand(self):
        result = real(self)
        self._players[1].collect(1)
        return result
    monkeypatch.setattr(solver_checking.Game, "play_hand", play_hand)
    with pytest.raises(Mismatch, match="add up"):
        check_hand(random.Random(5))


def test_a_mismatch_names_the_seed_that_replays_it(monkeypatch):
    monkeypatch.setattr(g, "won", lambda state, showdown=0: 12345)
    with pytest.raises(Mismatch, match=r"Chunk seed \d+: Seat 0 won"):
        check_many(10, 6)
