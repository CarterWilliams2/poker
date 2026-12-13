import dataclasses
import pytest
from blinds import BlindLevel, BlindSchedule
from card import Card
from game import Action, Game, Street
from player import Player
from table_view import ActionRecord, LegalActions, SeatView, TableView
from conftest import LOOK, THREE_HANDED_DECK, stack_deck, view_at

FOLD = (Action.FOLD, 0)
CHECK = (Action.CHECK, 0)
CALL = (Action.CALL, 0)

def names(cards):
    return [card.value + card.suit for card in cards]


def test_view_shows_own_cards_and_the_public_table():
    # A raises to 30, B calls, C folds, and B is first to act on the flop.
    view = view_at([100, 100, 100], [(Action.RAISE, 30), CALL, FOLD, LOOK])
    assert view.name == "B"
    assert names(view.hand) == ["KS", "KH"]
    assert names(view.community_cards) == ["AD", "9C", "4S"]
    assert (view.chips, view.committed_this_round, view.committed_this_hand) == (70, 0, 30)
    assert view.street == Street.FLOP
    assert (view.pot, view.current_bet, view.min_raise) == (70, 0, 10)
    assert (view.small_blind, view.big_blind) == (5, 10)
    assert view.button == "A"
    assert view.seats == (SeatView("A", 70, 0, 30, False), SeatView("B", 70, 0, 30, False),
                          SeatView("C", 90, 0, 10, True))
    assert [seat.name for seat in view.opponents] == ["A", "C"]
    assert view.history == (ActionRecord("A", Street.PREFLOP, Action.RAISE, 30),
                            ActionRecord("B", Street.PREFLOP, Action.CALL, 30),
                            ActionRecord("C", Street.PREFLOP, Action.FOLD, 0))
    assert view.legal == LegalActions(can_check=True, to_call=0, min_raise_to=10, max_raise_to=70)
    assert not view.legal.can_call
    assert view.legal.can_raise


def test_view_never_shows_other_players_cards_or_the_game():
    view = view_at([100, 100, 100], [(Action.RAISE, 30), CALL, CALL, LOOK])
    seen = []

    def walk(value):
        if isinstance(value, (Player, Game)):
            pytest.fail(f"view exposes {value!r}")
        if isinstance(value, Card):
            seen.append(value)
        elif dataclasses.is_dataclass(value):
            for field in dataclasses.fields(value):
                walk(getattr(value, field.name))
        elif isinstance(value, tuple):
            for item in value:
                walk(item)

    walk(view)
    assert sorted(names(seen)) == sorted(names(view.hand) + names(view.community_cards))


def test_view_cannot_be_changed():
    view = view_at([100, 100, 100], [LOOK])
    with pytest.raises(dataclasses.FrozenInstanceError):
        view.pot = 1000


def test_facing_a_bet_shows_the_call_and_raise_range():
    view = view_at([100, 100, 100], [(Action.RAISE, 30), LOOK])
    # B posted 5 of the 30, so calling takes 25 and the smallest raise is to 50.
    assert view.legal == LegalActions(can_check=False, to_call=25, min_raise_to=50, max_raise_to=100)
    assert view.legal.can_call


def test_short_stack_can_only_call_all_in():
    # C has 5 behind after the big blind: calling 30 is all-in for 5, and it can't raise.
    view = view_at([100, 100, 15], [(Action.RAISE, 30), FOLD, LOOK])
    assert view.legal == LegalActions(can_check=False, to_call=5, min_raise_to=None, max_raise_to=None)
    assert not view.legal.can_raise


def test_short_all_in_raise_is_the_whole_raise_range():
    # A has 15, so its only raise is all-in, short of the full raise to 20.
    view = view_at([15, 100, 100], [LOOK])
    assert (view.legal.min_raise_to, view.legal.max_raise_to) == (15, 15)


def test_all_in_seats_are_marked():
    # A raises and B calls all-in for 15, so C sees B as all-in.
    view = view_at([100, 15, 100], [(Action.RAISE, 30), CALL, LOOK])
    b = view.seats[1]
    assert (b.chips, b.all_in) == (0, True)
    assert not view.seats[0].all_in
    assert view.history[-1] == ActionRecord("B", Street.PREFLOP, Action.CALL, 15)


def test_folded_players_are_not_all_in():
    # B folds to an all-in raise, so it shows as folded, not all-in.
    view = view_at([100, 100, 100], [(Action.RAISE, 100), FOLD, LOOK])
    assert view.seats[1].folded and not view.seats[1].all_in


def test_history_starts_over_each_hand(scripted):
    players = [Player(name, 100) for name in "AB"]
    game = Game(players, 5, 10, scripted([FOLD]))
    game.play_hand()
    assert len(game.history) == 1
    game.start_hand()
    assert game.history == []


# winnable

def big_blind_ante_view(chips, actions):
    """view_at's table with blinds of 5 and 10 and a big blind ante of 10, which C posts."""
    queue = list(actions)
    views = []

    def get_action(player, game):
        action = queue.pop(0)
        if action is LOOK:
            views.append(TableView.for_player(player, game))
            raise StopIteration
        return action

    players = [Player(name, count) for name, count in zip("ABC", chips)]
    game = Game(players, None, None, get_action,
                schedule=BlindSchedule((BlindLevel(5, 10, 10, big_blind_ante=True),)))
    stack_deck(game, THREE_HANDED_DECK)
    with pytest.raises(StopIteration):
        game.play_hand()
    return views[0]


@pytest.mark.parametrize("chips, actions, winnable", [
    # Everyone covers the call, so it can win the whole pot after calling: 5 + 10 + 30 + 25.
    ([100, 100, 100], [(Action.RAISE, 30), LOOK], 70),
    # With nothing to call, what checking can win: the three limps.
    ([100, 100, 100], [CALL, CALL, LOOK], 30),
], ids=["covered", "nothing to call"])
def test_winnable_is_the_pot_after_calling_when_the_call_covers_every_bet(chips, actions,
                                                                         winnable):
    view = view_at(chips, actions)
    assert view.winnable == view.pot + view.legal.to_call == winnable


@pytest.mark.parametrize("bet", [90, 500])
def test_winnable_leaves_out_what_a_bet_goes_past_the_call(bet):
    # Heads-up, A limps and B checks: 20 in the pot, and A has 90 left. However much B bets on
    # the flop, A can only win 90 of it, and its own 90, and the 20: 200.
    view = view_at([100, 1000], [CALL, CHECK, (Action.RAISE, bet), LOOK])
    assert (view.name, view.legal.to_call, view.pot) == ("A", 90, 20 + bet)
    assert view.winnable == 200


@pytest.mark.parametrize("chips, actions, winnable", [
    # A raises to 100 and B calls. C, the big blind with 30 left, can only win 40 from each,
    # a main pot of 120, not the side pot B and A make with the rest.
    ([100, 100, 40], [(Action.RAISE, 100), CALL, LOOK], 40 * 3),
    # Folded chips count too, up to what the caller puts in: B's small blind in full, A's 100
    # up to C's 40.
    ([100, 100, 40], [(Action.RAISE, 100), FOLD, LOOK], 40 + 5 + 40),
], ids=["side pot", "folded small blind"])
def test_winnable_counts_each_players_chips_up_to_what_the_caller_puts_in(chips, actions,
                                                                        winnable):
    view = view_at(chips, actions)
    assert view.name == "C"
    assert view.winnable == winnable < view.pot + view.legal.to_call


@pytest.mark.parametrize("chips, actions, winnable", [
    # C posts the big blind and the ante, and has 20 left to call A's raise to 100. It can win
    # the 10 ante, which nobody has to match, and 30 from A, its own 30, and B's 5.
    ([1000, 1000, 40], [(Action.RAISE, 100), FOLD, LOOK], 10 + 30 + 30 + 5),
    # B, the small blind, has 20 left. The ante is dead money in the main pot, so B can win
    # all of it, as well as 25 from A, C's 10 blind and its own 25.
    ([1000, 25, 1000], [(Action.RAISE, 100), LOOK], 10 + 25 + 10 + 25),
], ids=["poster", "another player"])
def test_winnable_counts_a_big_blind_ante_in_full(chips, actions, winnable):
    view = big_blind_ante_view(chips, actions)
    assert view.big_blind_ante and view.ante == 10
    assert view.winnable == winnable


def test_winnable_is_none_in_a_view_built_without_it():
    view = view_at([100, 100, 100], [LOOK])
    assert dataclasses.replace(view, winnable=None).winnable is None
    assert [field.name for field in dataclasses.fields(TableView)][-2:] == [
        "winnable", "to_call_matched"]


def test_a_player_not_dealt_in_still_gets_a_view_without_call_odds():
    # Such as one who busted, which the UI can still show the table to.
    views = []

    def get_action(player, game):
        views.append(TableView.for_player(out, game))
        return FOLD

    players = [Player(name, 100) for name in "ABC"]
    out = Player("D", 0)
    game = Game(players, 5, 10, get_action)
    game.play_hand()
    assert views and all((view.name, view.winnable, view.to_call_matched) == ("D", None, None)
                         for view in views)


@pytest.mark.parametrize("chips, winnable, to_call_matched", [
    # Heads-up, B is all in for a big blind of 7. Calling 10 puts 2 more at risk against B's
    # 7, for a pot of 14: the other 3 nobody can match, so they only ever come back.
    ([100, 7], 14, 2),
    # B is all in for 3, less than A's small blind: nothing A puts in is at risk, and A can
    # win B's 3 and 3 of its own.
    ([100, 3], 6, 0),
], ids=["short big blind", "big blind shorter than the small"])
def test_a_call_past_what_anyone_can_match_only_counts_what_they_can(chips, winnable,
                                                                    to_call_matched):
    view = view_at(chips, [LOOK])
    assert (view.name, view.legal.to_call) == ("A", 5)
    assert (view.winnable, view.to_call_matched) == (winnable, to_call_matched)


def test_a_player_who_folded_cant_match_a_call_whatever_they_have_left():
    # Four-handed, B and C are all in for blinds of 3 and 7, and D folds with 100 behind. A's
    # call of 10 can only be matched up to C's 7.
    deck = "AS KS QS JS AH KH QH JH 2C 3D 4H 5S 6C 7D 8H 9S"
    view = view_at([100, 3, 7, 100], [FOLD, LOOK], deck)
    assert (view.name, view.legal.to_call) == ("A", 10)
    assert (view.winnable, view.to_call_matched) == (7 + 3 + 7, 7)


def test_a_call_past_what_others_have_put_in_counts_what_they_can_still_match():
    # Three-handed, C is all in for a big blind of 7, but B, the small blind, can still match
    # all of A's call, so all of it is at risk, though only B's 5 and C's 7 are in so far.
    view = view_at([100, 100, 7], [LOOK])
    assert (view.name, view.legal.to_call) == ("A", 10)
    assert (view.winnable, view.to_call_matched) == (10 + 5 + 7, 10)
