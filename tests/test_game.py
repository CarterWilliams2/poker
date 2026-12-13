import random
import pytest
from fuzz_agent import FuzzAgent
from game import (Action, ActionTaken, BlindsPosted, Game, HandStarted, Payout, PotAwarded,
                  Street)
from match import Match
from player import Player
from conftest import stack_deck

FOLD = (Action.FOLD, 0)
CHECK = (Action.CHECK, 0)
CALL = (Action.CALL, 0)


def raise_to(amount):
    return (Action.RAISE, amount)


def make_game(chips, actions, scripted, deck=None):
    players = [Player(name, count) for name, count in zip("ABCDEF", chips)]
    get_action = scripted(actions)
    game = Game(players, 5, 10, get_action)
    if deck:
        stack_deck(game, deck)
    return game, players, get_action


# Three-handed with the button on A: B posts the small blind, C the big blind, and A acts
# first preflop. After the flop, B acts first. Cards are dealt A B C A B C, then
# burn + flop, burn + turn, burn + river.
THREE_HANDED_DECK = "AS KS 2C AH KH 7D 3D AD 9C 4S 5D JH 6D 8C"
CHECKS_TO_SHOWDOWN = [CALL, CALL, CHECK] + [CHECK] * 9


def test_new_game_state(scripted):
    game, _, _ = make_game([100, 100, 100], [], scripted)
    assert game.get_player_count() == 3
    assert game.community_cards == []
    assert game.pot == 0
    assert game.current_bet == 0
    assert game.min_raise == 10
    assert game.street == Street.PREFLOP
    assert not game.is_over()


def test_is_over_when_one_player_has_chips(scripted):
    game, _, _ = make_game([100, 0, 0], [], scripted)
    assert game.is_over()


def test_start_hand_posts_blinds_and_deals(scripted):
    game, (a, b, c), _ = make_game([100, 100, 100], [], scripted, THREE_HANDED_DECK)
    game.start_hand()
    assert game.pot == 15
    assert game.current_bet == 10
    assert (a.chips, b.chips, c.chips) == (100, 95, 90)
    assert [card.to_string() for card in a.hand] == ["A of S", "A of H"]
    assert all(len(p.hand) == 2 for p in (a, b, c))


def test_showdown_after_checking_down(scripted):
    game, (a, b, c), get_action = make_game([100, 100, 100], CHECKS_TO_SHOWDOWN, scripted,
                                            THREE_HANDED_DECK)
    results = game.play_hand()
    assert results == [(30, [a])]
    assert (a.chips, b.chips, c.chips) == (120, 90, 90)
    assert game.street == Street.SHOWDOWN
    assert [card.to_string() for card in game.community_cards] == \
        ["A of D", "9 of C", "4 of S", "J of H", "8 of C"]
    assert game.pot == 0
    assert get_action.remaining == []


def test_everyone_folds_preflop(scripted):
    game, (a, b, c), get_action = make_game([100, 100, 100], [FOLD, FOLD], scripted)
    assert game.play_hand() == [(15, [c])]
    assert (a.chips, b.chips, c.chips) == (100, 95, 105)
    assert game.community_cards == []
    assert get_action.remaining == []


def test_illegal_actions_are_asked_again(scripted):
    actions = [
        CHECK,            # can't check facing the big blind
        raise_to(15),     # below the minimum raise of 20
        raise_to(1000),   # more than A has
        raise_to(10),     # not above the current bet
        raise_to(20),
        FOLD,             # B
        CALL,             # C
        FOLD,             # C on the flop
    ]
    game, (a, b, c), get_action = make_game([100, 100, 100], actions, scripted)
    assert game.play_hand() == [(45, [a])]
    assert (a.chips, b.chips, c.chips) == (125, 95, 80)
    assert len(game.community_cards) == 3
    assert get_action.remaining == []


@pytest.mark.parametrize("move", [("call", 0), (Action.RAISE, 4.5), (Action.CALL, False),
                                  (Action.CHECK, "0"), (None, 0)])
def test_a_move_that_isnt_one_is_refused_rather_than_asked_again(scripted, move):
    # A game driven directly, without a Match, would otherwise ask forever, or for a raise of
    # 4.5, play fractions of a chip.
    events = []
    get_action = scripted([move, FOLD])
    game = Game([Player(name, 100) for name in "ABC"], 5, 10, get_action,
                on_event=events.append)
    with pytest.raises(TypeError, match="A tried to"):
        game.play_hand()
    assert game.history == [] and get_action.remaining == [FOLD]
    assert not any(isinstance(event, ActionTaken) for event in events)


def test_a_fold_is_legal_whatever_the_amount_as_long_as_its_chips(scripted):
    game, (a, b, c), get_action = make_game([100, 100, 100], [], scripted)
    assert game.is_legal(a, Action.FOLD, 0) and game.is_legal(a, Action.FOLD, 7)


def test_raise_reopens_action_and_sets_min_raise(scripted):
    seen = []
    actions = [CALL, raise_to(30), CALL, CALL, FOLD, FOLD]

    def record(player, game):
        seen.append((player.name, game.current_bet, game.min_raise))
        return actions.pop(0)

    game = Game([Player(n, 100) for n in "ABC"], 5, 10, record)
    game.play_hand()
    assert seen == [("A", 10, 10), ("B", 10, 10), ("C", 30, 20), ("A", 30, 20),
                    ("B", 0, 10), ("C", 0, 10)]


def test_short_all_in_raise_is_legal(scripted):
    # A has 25: raising to 25 is less than a full raise but is allowed because it's all-in.
    actions = [raise_to(25), FOLD, FOLD]
    game, (a, b, c), _ = make_game([25, 100, 100], actions, scripted)
    assert game.play_hand() == [(40, [a])]
    assert a.chips == 40


def test_short_all_in_raise_does_not_reopen_betting(scripted):
    # D raises to 30, A calls, and C goes all-in for 35, five short of a full raise. D has to
    # call the extra five or fold, but can't re-raise even though A still has chips.
    actions = [raise_to(30), CALL, FOLD, raise_to(35), raise_to(100), CALL, CALL] + [CHECK] * 6
    game, (a, b, c, d), get_action = make_game([200, 200, 35, 200], actions, scripted)
    game.play_hand()
    assert d.committed_this_hand == 35
    assert get_action.remaining == []


def test_short_all_in_raises_that_add_up_to_a_full_raise_reopen_betting(scripted):
    # D raises to 30 and A calls. B's all-in to 40 and C's all-in to 50 are each short, but
    # together they raise D by a full 20, so D may re-raise A, who still has chips.
    seen = []
    actions = [raise_to(30), CALL, raise_to(40), raise_to(50), raise_to(100), FOLD]

    def record(player, game):
        seen.append(player.name)
        return actions.pop(0)

    a, b, c, d = Player("A", 200), Player("B", 40), Player("C", 50), Player("D", 200)
    Game([a, b, c, d], 5, 10, record).play_hand()
    assert seen == ["D", "A", "B", "C", "D", "A"]
    assert d.committed_this_hand == 100


def test_cannot_raise_when_everyone_else_is_all_in(scripted):
    # C is all-in from the big blind, so A can call or fold but not raise.
    actions = [FOLD, raise_to(50), CALL]
    game, (a, b, c), get_action = make_game([200, 200, 10], actions, scripted)
    game.play_hand()
    assert a.committed_this_hand == 0
    assert b.committed_this_hand == 10
    assert get_action.remaining == []


def test_side_pots(scripted):
    # A covers everyone, B covers C. C has the best hand, B the second best.
    deck = "2C KS AS 3D KH AH 4D 9C 9D 9H 5D JS 6D QD"
    actions = [raise_to(100), CALL, CALL]
    game, (a, b, c), get_action = make_game([100, 50, 20], actions, scripted, deck)
    results = game.play_hand()
    assert results == [(60, [c]), (60, [b]), (50, [a])]
    assert (a.chips, b.chips, c.chips) == (50, 60, 60)
    assert len(game.community_cards) == 5
    assert get_action.remaining == []


def test_betting_stops_when_only_one_player_can_act(scripted):
    # Heads-up: A is the button and small blind and acts first preflop. B goes all-in,
    # A calls, and A isn't asked to act again on later streets.
    deck = "AS KS AH KH 2C 3D 7C 9D 4S JH 5S QC"
    actions = [CALL, raise_to(100), CALL]
    game, (a, b), get_action = make_game([200, 100], actions, scripted, deck)
    assert game.play_hand() == [(200, [a])]
    assert (a.chips, b.chips) == (300, 0)
    assert get_action.remaining == []
    assert game.is_over()


def test_split_pot_gives_odd_chip_to_first_winner_left_of_button(scripted):
    # The board is a royal flush, so A and C split; B folded their small blind.
    deck = "2C 3C 4C 2D 3D 4D 5H AS KS QS 6H JS 7H 10S"
    actions = [CALL, FOLD, CHECK] + [CHECK] * 6
    game, (a, b, c), get_action = make_game([100, 100, 100], actions, scripted, deck)
    assert game.play_hand() == [(25, [c, a])]
    assert (a.chips, b.chips, c.chips) == (102, 95, 103)
    assert get_action.remaining == []


def test_button_moves_and_skips_busted_players(scripted):
    game, (a, b, c), _ = make_game([100, 0, 100], [], scripted)
    game.start_hand()
    assert game._seated == [a, c]
    game.start_hand()
    assert game._seated == [c, a]
    # Heads-up, the button posts the small blind.
    assert c.committed_this_hand == 5
    assert a.committed_this_hand == 10


def bust(player):
    """Leaves player with no chips, as if they lost them all this hand."""
    player.raise_to(player.committed_this_round + player.chips)


def seats_of_next_hand(game):
    game.start_hand()
    return [p.name for p in game.seated]


def test_going_heads_up_when_the_button_busts_the_big_blind_takes_the_button(scripted):
    # A had the button, B the small blind and C the big blind. Moving the button on to B would
    # have C post the big blind again, so C takes the button and the small blind instead. From
    # then on the button goes back and forth.
    game, (a, b, c), _ = make_game([100, 100, 100], [], scripted)
    assert seats_of_next_hand(game) == ["A", "B", "C"]
    bust(a)
    assert seats_of_next_hand(game) == ["C", "B"]
    assert (c.committed_this_hand, b.committed_this_hand) == (5, 10)
    assert seats_of_next_hand(game) == ["B", "C"]
    assert seats_of_next_hand(game) == ["C", "B"]


def test_going_heads_up_when_the_small_blind_busts_the_button_moves_on_to_the_big_blind(
        scripted):
    # C posted the big blind last hand and takes the button, which is also where moving the
    # button on puts it, so the rule before this one gave the same seats. This guards a case the
    # heads-up adjustment has to leave alone.
    game, (a, b, c), _ = make_game([100, 100, 100], [], scripted)
    seats_of_next_hand(game)
    bust(b)
    assert seats_of_next_hand(game) == ["C", "A"]


def test_going_heads_up_when_the_big_blind_busts_the_small_blind_keeps_it(scripted):
    # Nobody left posted the big blind last hand, so the button moves on as usual, and B posts
    # the small blind twice in a row, which the rule allows. The rule before this one gave the
    # same seats, so this guards a case the heads-up adjustment has to leave alone.
    game, (a, b, c), _ = make_game([100, 100, 100], [], scripted)
    seats_of_next_hand(game)
    bust(c)
    assert seats_of_next_hand(game) == ["B", "A"]


def test_going_from_four_to_heads_up_the_big_blind_takes_the_button(scripted):
    game, (a, b, c, d), _ = make_game([100, 100, 100, 100], [], scripted)
    assert seats_of_next_hand(game) == ["A", "B", "C", "D"]
    bust(a)
    bust(d)
    assert seats_of_next_hand(game) == ["C", "B"]


def test_with_three_or_more_left_the_button_just_moves_on(scripted):
    game, _, _ = make_game([100, 100, 100], [], scripted)
    assert [seats_of_next_hand(game) for _ in range(3)] == \
        [["A", "B", "C"], ["B", "C", "A"], ["C", "A", "B"]]


def test_a_match_that_starts_heads_up_keeps_moving_the_button(scripted):
    game, _, _ = make_game([100, 100], [], scripted)
    assert [seats_of_next_hand(game) for _ in range(3)] == [["A", "B"], ["B", "A"], ["A", "B"]]


def test_calling_with_nothing_to_call_isnt_legal(scripted):
    game, (a, b, c), _ = make_game([100, 100, 100], [], scripted)
    game.start_hand()
    assert game.is_legal(a, *CALL) and not game.is_legal(c, *CALL)
    # The big blind has nothing to call when everyone just calls, so it's a check.
    game, (a, b, c), get_action = make_game([100, 100, 100],
                                            [CALL, CALL, CALL, CHECK] + [CHECK] * 9, scripted,
                                            THREE_HANDED_DECK)
    game.play_hand()
    # C's call was asked again, and C checked.
    assert [(p.name, action) for p, _, action, _ in game.history][:3] == \
        [("A", Action.CALL), ("B", Action.CALL), ("C", Action.CHECK)]
    assert get_action.remaining == []


def test_move_button_with_no_one_left_keeps_it_in_place(scripted):
    game, _, _ = make_game([0, 0], [], scripted)
    game._move_button()
    assert game._dealer_index == -1


def test_a_small_blind_folding_to_a_short_all_in_big_blind_gets_back_what_it_couldnt_win():
    # C is all in for 3 of the big blind of 10, so C can win only 3 from B's small blind of 5.
    # B folds, and the other 2 come back to B, as chips nobody called, in a pot of its own
    # after C's. It's the hand's only pot with chips coming back, and the last.
    a, b, c = Player("A", 100), Player("B", 100), Player("C", 3)
    events = []
    game = Game([a, b, c], 5, 10, lambda player, game: (Action.FOLD, 0),
                rng=random.Random(1), on_event=events.append)
    assert game.play_hand() == [(6, [c]), (2, [b])]
    assert (a.chips, b.chips, c.chips) == (100, 97, 6)
    assert isinstance(events[0], HandStarted)
    assert events[1:] == [BlindsPosted("B", 5, "C", 3),
                          ActionTaken("A", Street.PREFLOP, Action.FOLD, 0),
                          ActionTaken("B", Street.PREFLOP, Action.FOLD, 0),
                          PotAwarded(6, ("C",), ("C",), 0, (6,)),
                          PotAwarded(2, ("B",), ("B",), 2, (2,))]
    assert game.payouts == [Payout(6, (c,), (c,), 0), Payout(2, (b,), (b,), 2)]
    assert [p.is_uncalled_bet for p in game.payouts] == [False, True]
    assert [p.is_uncalled_bet for p in events[-2:]] == [False, True]


def test_heads_up_the_button_folding_to_a_short_all_in_big_blind_gets_back_the_rest(scripted):
    # Heads-up the button posts the small blind of 5 and B's big blind is all in for 3.
    game, (a, b), get_action = make_game([100, 3], [FOLD], scripted)
    assert game.play_hand() == [(6, [b]), (2, [a])]
    assert game.payouts == [Payout(6, (b,), (b,), 0), Payout(2, (a,), (a,), 2)]
    assert (a.chips, b.chips) == (97, 6)
    assert get_action.remaining == []


def test_a_folded_small_blind_and_two_all_ins_each_win_only_what_they_matched(scripted):
    # Four-handed with the button on A: C's big blind is all in for 3, and D, first to act,
    # calls all in for 2. A folds, and B folds a small blind of 5 with nobody left to act. The
    # main pot is 2 from each of B, C and D, which D wins with aces; C wins the side pot of 1
    # each from B and C; and B gets back the 2 nobody still in could match.
    deck = "KS QS 2C AS KH QH 7D AH 3D 9C 4S 5D 3H 8C 3S JD"
    game, (a, b, c, d), get_action = make_game([100, 100, 3, 2], [CALL, FOLD, FOLD], scripted,
                                               deck)
    assert game.play_hand() == [(6, [d]), (2, [c]), (2, [b])]
    assert game.payouts == [Payout(6, (c, d), (d,), 0), Payout(2, (c,), (c,), 0),
                            Payout(2, (b,), (b,), 2)]
    assert [p.is_uncalled_bet for p in game.payouts] == [False, False, True]
    assert (a.chips, b.chips, c.chips, d.chips) == (100, 97, 2, 6)
    assert get_action.remaining == []


def test_folded_chips_over_a_short_all_in_are_won_by_whoever_matched_them(scripted):
    # Five-handed with the button on A: C's big blind is all in for 3. D calls 10, E raises to
    # 30, and A, B and D fold. B's 2 and D's 7 over C's 3 were matched by E, so they're in a
    # side pot E wins, along with E's last 20 coming back, which nobody called. C's aces win
    # the main pot of 3 from each of B, C, D and E. Nothing goes back to anyone who folded.
    deck = "KS QS AS JS 2C KH QH AH JH 7D 3D 9C 4S 5D 3H 8C 3S JD"
    actions = [CALL, raise_to(30), FOLD, FOLD, FOLD]
    game, (a, b, c, d, e), get_action = make_game([100, 100, 3, 100, 100], actions, scripted,
                                                  deck)
    assert game.play_hand() == [(12, [c]), (36, [e])]
    assert game.payouts == [Payout(12, (c, e), (c,), 0), Payout(36, (e,), (e,), 20)]
    assert (a.chips, b.chips, c.chips, d.chips, e.chips) == (100, 95, 12, 90, 106)
    assert get_action.remaining == []


def test_only_the_last_pot_ever_has_chips_coming_back():
    # Fuzz agents with stacks of a few blinds go all in, leave big blinds short, and fold small
    # blinds to them, so the hands go through side pots, bets nobody called and small blinds
    # getting chips back. In each hand, at most one pot has chips coming back, and it's the last.
    returned = []
    for seed in range(6):
        agents = [FuzzAgent(random.Random(seed * 10 + seat)) for seat in range(4)]
        match = Match([(f"P{seat}", agent) for seat, agent in enumerate(agents)], 12, 2, 5,
                      rng=random.Random(seed))

        def on_hand(number, pots):
            payouts = match.game.payouts
            backs = [index for index, payout in enumerate(payouts) if payout.uncalled]
            assert backs in ([], [len(payouts) - 1])
            returned.extend(payout for payout in payouts if payout.uncalled
                            and payout.winners[0].folded)

        match.run(on_hand=on_hand)
    # Some of the chips that came back were a folded small blind's.
    assert returned and all(payout.is_uncalled_bet for payout in returned)


def test_build_pots_skips_empty_levels(scripted):
    game, (a, b), _ = make_game([100, 100], [], scripted)
    b.raise_to(10)
    game._seated = [a, b]
    game._pot = 10
    assert game._build_pots([a, b]) == [(10, [b], 10)]


def test_shuffle_deck_shuffles_the_game_deck(scripted):
    game, _, _ = make_game([100, 100], [], scripted, "AS KS")
    game.shuffle_deck()
    assert game._deck.get_a_card().to_string() == "A of S"


def test_payouts_tell_a_won_side_pot_from_an_all_in_nobody_could_call(scripted):
    # The same hand as test_side_pots. C wins the main pot and B the side pot, while A's last 50
    # was more than anyone else had, so it's just A's own bet coming back.
    deck = "2C KS AS 3D KH AH 4D 9C 9D 9H 5D JS 6D QD"
    actions = [raise_to(100), CALL, CALL]
    game, (a, b, c), _ = make_game([100, 50, 20], actions, scripted, deck)
    results = game.play_hand()
    assert game.payouts == [Payout(60, (b, c, a), (c,), 0),
                            Payout(60, (b, a), (b,), 0),
                            Payout(50, (a,), (a,), 50)]
    assert [p.is_uncalled_bet for p in game.payouts] == [False, False, True]
    # The detail goes alongside the pairs play_hand returns, pot for pot.
    assert [(p.amount, list(p.winners)) for p in game.payouts] == results


def test_payout_counts_a_bet_folded_to_as_uncalled_even_mixed_with_chips_won(scripted):
    # A raises to 30, B calls and C calls all-in for 20. On the flop A bets 50 and B folds. The
    # last pot holds 10 each from A and B preflop plus A's 50, which nobody called.
    deck = "AS KS 2C AH KH 7D 3D AD 9C 4S 5D JH 6D 8C"
    actions = [raise_to(30), CALL, CALL, CHECK, raise_to(50), FOLD]
    game, (a, b, c), get_action = make_game([200, 200, 20], actions, scripted, deck)
    assert game.play_hand() == [(60, [a]), (70, [a])]
    assert game.payouts == [Payout(60, (c, a), (a,), 0), Payout(70, (a,), (a,), 50)]
    assert not game.payouts[1].is_uncalled_bet
    assert get_action.remaining == []


def test_payout_of_a_split_pot_lists_both_winners_and_nothing_uncalled(scripted):
    # The same hand as test_split_pot_gives_odd_chip_to_first_winner_left_of_button.
    deck = "2C 3C 4C 2D 3D 4D 5H AS KS QS 6H JS 7H 10S"
    actions = [CALL, FOLD, CHECK] + [CHECK] * 6
    game, (a, b, c), _ = make_game([100, 100, 100], actions, scripted, deck)
    game.play_hand()
    assert game.payouts == [Payout(25, (c, a), (c, a), 0)]
    assert not game.payouts[0].is_uncalled_bet


def test_payout_when_everyone_folds_to_the_big_blind(scripted):
    # C's big blind is 5 more than anyone else put in, so 5 of the 15 is C's own coming back.
    game, (a, b, c), _ = make_game([100, 100, 100], [FOLD, FOLD], scripted)
    game.play_hand()
    assert game.payouts == [Payout(15, (c,), (c,), 5)]
    assert not game.payouts[0].is_uncalled_bet


def test_payout_when_everyone_folds_to_a_raise(scripted):
    # A raises to 30 and the blinds fold: 20 of A's raise was never called.
    game, (a, b, c), _ = make_game([100, 100, 100], [raise_to(30), FOLD, FOLD], scripted)
    assert game.play_hand() == [(45, [a])]
    assert game.payouts == [Payout(45, (a,), (a,), 20)]


def test_payouts_are_empty_until_a_hand_ends_and_last_until_the_next_starts(scripted):
    game, (a, b, c), _ = make_game([100, 100, 100], [FOLD, FOLD], scripted)
    assert game.payouts == []
    game.play_hand()
    assert game.payouts == [Payout(15, (c,), (c,), 5)]
    game.start_hand()
    assert game.payouts == []


def test_payouts_are_a_copy(scripted):
    game, _, _ = make_game([100, 100, 100], [FOLD, FOLD], scripted)
    game.play_hand()
    game.payouts.clear()
    assert len(game.payouts) == 1


def test_uncalled_bet_is_never_negative(scripted):
    # C folded with more in than either player left, so nobody still in has a bet that went
    # unmatched. Instead C gets back the 30 nobody still in could match.
    game, (a, b, c), _ = make_game([100, 100, 100], [], scripted)
    a.raise_to(10)
    b.raise_to(10)
    c.raise_to(40)
    c.fold()
    game._seated = [a, b, c]
    assert game._uncalled_bet([a, b]) == 0
    assert game._build_pots([a, b]) == [(30, [a, b], 0), (30, [c], 30)]
