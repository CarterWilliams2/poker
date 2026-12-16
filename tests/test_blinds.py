import io
import random
import pytest
from blinds import BlindLevel, BlindSchedule, blind_schedule, parse_levels
from conftest import stack_deck
from game import Action, BlindsPosted, Game, HandStarted, PostedAnte, PotAwarded
from hand_history import HandHistoryWriter
from match import Match
from player import Player
from referee import Referee
from simulation import CashSimulation, Simulation
from table_view import TableView
from tuning import Tuner

FOLD = (Action.FOLD, 0)
CHECK = (Action.CHECK, 0)
CALL = (Action.CALL, 0)
RISING = BlindSchedule((BlindLevel(5, 10), BlindLevel(10, 20, 2), BlindLevel(20, 40, 5, True)),
                       hands_per_level=2)
# Dealt A B C A B C, then burn + flop, burn + turn, burn + river: B has aces, A kings.
B_THEN_A = "KS AS 2C KH AH 7D 3D AD 9C 4S 5D JH 6D 8C"


def test_a_level_is_two_blinds_and_an_ante_of_one_kind():
    assert BlindLevel(1, 2) == BlindLevel(1, 2, 0, False)
    with pytest.raises(ValueError, match="An ante can't be negative, got -1"):
        BlindLevel(1, 2, -1)
    # A big blind ante of nothing would play the same as no ante, so it has to be written
    # that way.
    with pytest.raises(ValueError, match="A big blind ante needs an ante above 0"):
        BlindLevel(1, 2, 0, True)


@pytest.mark.parametrize("small, big", [(0, 0), (0, 2), (-1, 2), (2, 1), (1, 0), (3, 2)])
def test_the_small_blind_is_at_least_1_and_no_more_than_the_big_blind(small, big):
    # With no blinds a hand checked down has nothing in the pot, and a small blind over the big
    # blind can neither check nor call.
    message = (rf"The small blind must be at least 1 and no more than the big blind, got "
               rf"{small} and {big}\.")
    with pytest.raises(ValueError, match=message):
        BlindLevel(small, big)
    with pytest.raises(ValueError, match=message):
        BlindSchedule.fixed(small, big, 1)
    if small >= 0:
        with pytest.raises(ValueError, match=message):
            parse_levels(f"1/2,{small}/{big}")
    # Fixed blinds given without a schedule are checked the same way, wherever they go.
    seats = [(name, lambda view: FOLD) for name in "AB"]
    checks = [
        lambda: Game([Player("A", 100), Player("B", 100)], small, big, lambda p, g: FOLD),
        lambda: Match(seats, 100, small, big),
        lambda: Simulation(seats, 100, small, big),
        lambda: CashSimulation(seats, 100, small, big),
        lambda: Referee(small, big),
        lambda: HandHistoryWriter(io.StringIO()).start_match(["A", "B"], 100, small, big),
        lambda: Tuner(lambda settings, rng: None, [], 1, small_blind=small, big_blind=big)]
    for check in checks:
        with pytest.raises(ValueError, match=message):
            check()


def test_equal_blinds_are_allowed():
    assert BlindLevel(1, 1) == BlindLevel(1, 1, 0)
    # The small blind has already matched the big blind, so can check.
    could_check = []

    def checking(view):
        could_check.append(view.legal.can_check)
        return (Action.CHECK, 0) if view.legal.can_check else (Action.CALL, 0)

    match = Match([(name, checking) for name in "ABC"], 100, 1, 1, rng=random.Random(1))
    match.run(max_hands=20)
    assert match.hands_played == 20 and sum(p.chips for p in match.players) == 300
    assert could_check.count(False) == 20


def test_a_schedule_goes_up_a_level_every_so_many_hands_and_stays_on_the_last():
    assert [RISING.level(hand) for hand in range(1, 9)] == [1, 1, 2, 2, 3, 3, 3, 3]
    assert RISING.stakes(3) == BlindLevel(10, 20, 2)
    assert RISING.stakes(100) == BlindLevel(20, 40, 5, True)
    # One level needs no length, and lasts the whole match.
    fixed = BlindSchedule.fixed(1, 2)
    assert fixed == BlindSchedule((BlindLevel(1, 2),))
    assert [fixed.level(hand) for hand in [1, 2, 1000]] == [1, 1, 1]
    assert BlindSchedule([BlindLevel(1, 2)], 5).level(6) == 1
    # A list of levels is kept as a tuple, so the schedule can't change.
    assert BlindSchedule([BlindLevel(1, 2)]).levels == (BlindLevel(1, 2),)


def test_only_one_level_with_no_ante_is_fixed_blinds():
    assert BlindSchedule.fixed(1, 2).is_fixed_blinds
    assert not BlindSchedule.fixed(1, 2, 1).is_fixed_blinds
    assert not BlindSchedule.fixed(1, 2, 1, big_blind_ante=True).is_fixed_blinds
    assert not BlindSchedule((BlindLevel(1, 2), BlindLevel(1, 2)), 3).is_fixed_blinds


@pytest.mark.parametrize("levels, hands_per_level, message", [
    ((), None, "needs at least one level"),
    ((BlindLevel(1, 2), BlindLevel(2, 4)), None, "more than one level needs hands_per_level"),
    ((BlindLevel(1, 2),), 0, "hands_per_level must be at least 1, got 0"),
])
def test_a_schedule_that_cant_be_played_is_refused(levels, hands_per_level, message):
    with pytest.raises(ValueError, match=message):
        BlindSchedule(levels, hands_per_level)


def test_levels_are_read_from_text_as_scripts_take_them():
    assert parse_levels("1/2") == (BlindLevel(1, 2),)
    assert parse_levels("1/2, 2/4/1,3/6/0") == \
        (BlindLevel(1, 2), BlindLevel(2, 4, 1), BlindLevel(3, 6))
    # A big blind ante only for the levels that have an ante.
    assert parse_levels("1/2,2/4/1", big_blind_ante=True) == \
        (BlindLevel(1, 2), BlindLevel(2, 4, 1, True))
    for wrong in ["1", "1/2/3/4", "1/x", "1/-2", "1.5/3", "", "1/2,"]:
        with pytest.raises(ValueError, match="A blind level is small/big or small/big/ante"):
            parse_levels(wrong)


def test_blinds_or_a_schedule_starting_with_them_give_the_schedule_played():
    assert blind_schedule(1, 2, None) == BlindSchedule.fixed(1, 2)
    assert blind_schedule(None, None, RISING) is RISING
    assert blind_schedule(5, 10, RISING) is RISING
    with pytest.raises(ValueError, match="Give the small and big blinds, or a blind schedule"):
        blind_schedule(None, 2, None)
    with pytest.raises(ValueError, match="Give the small and big blinds, or a blind schedule"):
        blind_schedule(1, None, None)
    with pytest.raises(ValueError, match="The blinds are 1 and 2, but the schedule starts at 5 "
                                         "and 10"):
        blind_schedule(1, 2, RISING)
    with pytest.raises(ValueError, match="The blinds are 5 and None"):
        blind_schedule(5, None, RISING)


def test_an_ante_is_put_in_for_the_hand_but_isnt_a_bet():
    player = Player("Ann", 100)
    assert player.post_ante(3) == 3
    assert (player.chips, player.committed_this_round, player.committed_this_hand,
            player.ante_this_hand) == (97, 0, 3, 3)
    player.post_blind(5)
    assert (player.committed_this_round, player.committed_this_hand) == (5, 8)
    short = Player("Bob", 2)
    assert short.post_ante(3) == 2
    assert (short.chips, short.committed_this_hand, short.ante_this_hand) == (0, 2, 2)
    short.start_new_hand()
    assert (short.committed_this_hand, short.ante_this_hand) == (0, 0)


def play(chips, actions, schedule, deck=None, hands=1):
    """Plays hands with the actions given, the button starting on A, and returns the game, its
    players, events and the view at each decision."""
    queue = list(actions)
    events, views = [], []

    def get_action(player, game):
        views.append(TableView.for_player(player, game))
        return queue.pop(0)

    players = [Player(name, count) for name, count in zip("ABCDEF", chips)]
    game = Game(players, None, None, get_action, rng=random.Random(1), on_event=events.append,
                schedule=schedule)
    if deck:
        stack_deck(game, deck)
    for _ in range(hands):
        game.play_hand()
    assert queue == []
    return game, players, events, views


def test_each_player_posts_the_ante_before_the_blinds():
    schedule = BlindSchedule.fixed(5, 10, 2)
    game, (a, b, c), events, views = play([100, 100, 100], [FOLD, FOLD], schedule)
    started, posted = events[:2]
    assert (started.level, started.stakes) == (1, BlindLevel(5, 10, 2))
    # Seats are the stacks before the antes and blinds.
    assert [seat.chips for seat in started.seats] == [100, 100, 100]
    # From the button, like the seats.
    assert posted == BlindsPosted("B", 5, "C", 10,
                                  (PostedAnte("A", 2), PostedAnte("B", 2), PostedAnte("C", 2)))
    # A acts first, facing the big blind alone: the antes are in the pot, not the bet.
    view = views[0]
    assert (view.pot, view.current_bet, view.min_raise, view.legal.to_call) == (21, 10, 10, 10)
    assert (view.ante, view.big_blind_ante, view.level) == (2, False, 1)
    assert [(seat.committed_this_round, seat.committed_this_hand) for seat in view.seats] == \
        [(0, 2), (5, 7), (10, 12)]
    # Everyone folds to the big blind, who wins the antes and the small blind, and gets back
    # their own blind over the small blind's.
    assert events[-1] == PotAwarded(21, ("C",), ("C",), 5, (21,))
    assert [p.chips for p in (a, b, c)] == [98, 93, 109]


def test_a_stack_short_of_the_ante_is_all_in_for_it_and_wins_only_what_it_matched():
    # B has 1 chip, so is all in for the ante and posts no small blind. A calls, C checks, and
    # B's aces win the main pot of 1 from each, A's kings the rest.
    schedule = BlindSchedule.fixed(5, 10, 2)
    _, (a, b, c), events, _ = play([100, 1, 100], [CALL, CHECK] + [CHECK] * 6, schedule,
                                   B_THEN_A)
    assert events[1] == BlindsPosted("B", 0, "C", 10,
                                     (PostedAnte("A", 2), PostedAnte("B", 1), PostedAnte("C", 2)))
    pots = [event for event in events if isinstance(event, PotAwarded)]
    assert pots == [PotAwarded(3, ("B", "C", "A"), ("B",), 0, (3,)),
                    PotAwarded(22, ("C", "A"), ("A",), 0, (22,))]
    assert [p.chips for p in (a, b, c)] == [110, 3, 88]


def test_a_big_blind_too_short_for_its_blind_after_the_ante_posts_what_it_has_left():
    _, _, events, _ = play([100, 100, 6], [FOLD, FOLD], BlindSchedule.fixed(5, 10, 2))
    assert events[1] == BlindsPosted("B", 5, "C", 4,
                                     (PostedAnte("A", 2), PostedAnte("B", 2), PostedAnte("C", 2)))


def test_everyone_folding_to_a_player_all_in_for_the_ante_gets_back_what_they_cant_win():
    # C, the big blind, has 1 chip, all of it the ante. A and D fold their antes of 2, and B
    # its ante and small blind, each getting back all but the 1 C can win from them, in pots of
    # their own after C's, from the first left of the button.
    game, players, events, _ = play([100, 100, 1, 100], [FOLD] * 3, BlindSchedule.fixed(1, 2, 2))
    pots = [event for event in events if isinstance(event, PotAwarded)]
    assert pots == [PotAwarded(4, ("C",), ("C",), 0, (4,)), PotAwarded(2, ("B",), ("B",), 2, (2,)),
                    PotAwarded(1, ("D",), ("D",), 1, (1,)), PotAwarded(1, ("A",), ("A",), 1, (1,))]
    assert all(pot.is_uncalled_bet for pot in game.payouts[1:])
    assert [p.chips for p in players] == [99, 99, 4, 99]


def test_the_big_blind_posts_a_big_blind_ante_after_its_blind_and_nobody_matches_it():
    schedule = BlindSchedule.fixed(5, 10, 10, big_blind_ante=True)
    _, (a, b, c), events, views = play([100, 100, 100], [FOLD, FOLD], schedule)
    assert events[1] == BlindsPosted("B", 5, "C", 10, (PostedAnte("C", 10),))
    view = views[0]
    assert (view.pot, view.current_bet, view.legal.to_call) == (25, 10, 10)
    assert (view.ante, view.big_blind_ante) == (10, True)
    assert [(seat.committed_this_round, seat.committed_this_hand) for seat in view.seats] == \
        [(0, 0), (5, 5), (10, 20)]
    # The ante is dead money, in the pot whoever wins it, and only the blind over the small
    # blind comes back.
    assert events[-1] == PotAwarded(25, ("C",), ("C",), 5, (25,))
    assert [p.chips for p in (a, b, c)] == [100, 95, 105]


@pytest.mark.parametrize("chips, blind, ante", [(14, 10, 4), (10, 10, 0), (7, 7, 0)])
def test_a_big_blind_short_for_both_posts_the_blind_first(chips, blind, ante):
    # As Poker TDA Recommended Procedure 11 has had it since 2024: the blind, then what's left
    # as the ante, even if that's nothing.
    schedule = BlindSchedule.fixed(5, 10, 10, big_blind_ante=True)
    _, _, events, _ = play([100, 100, chips], [FOLD, FOLD], schedule)
    assert events[1] == BlindsPosted("B", 5, "C", blind, (PostedAnte("C", ante),))


def test_a_big_blind_ante_goes_in_the_main_pot_with_side_pots():
    # C posts the blind of 10 and is all in for 4 of the ante. A raises to 30 and B calls, so
    # C can win the main pot with the 4, and A and B play for the side pot.
    schedule = BlindSchedule.fixed(5, 10, 10, big_blind_ante=True)
    game, _, events, _ = play([100, 100, 14], [(Action.RAISE, 30), CALL] + [CHECK] * 6,
                              schedule, B_THEN_A)
    pots = [(event.amount, event.eligible, event.uncalled) for event in events
            if isinstance(event, PotAwarded)]
    assert pots == [(34, ("B", "C", "A"), 0), (40, ("B", "A"), 0)]


def test_heads_up_both_post_an_ante_and_the_button_the_small_blind():
    _, _, events, _ = play([100, 100], [FOLD], BlindSchedule.fixed(5, 10, 2))
    assert events[0].button == events[0].small_blind == "A"
    assert events[1] == BlindsPosted("A", 5, "B", 10, (PostedAnte("A", 2), PostedAnte("B", 2)))


def test_the_level_only_changes_between_hands():
    # Two hands at each level. A folds when first to act, and the hand's last decision is a
    # look at the game before the next hand starts.
    seen = []

    def get_action(player, game):
        seen.append((game.level, game.stakes, game.small_blind, game.big_blind, game.min_raise,
                     TableView.for_player(player, game).level))
        return FOLD

    events = []
    players = [Player(name, 1000) for name in "ABC"]
    game = Game(players, None, None, get_action, rng=random.Random(1), on_event=events.append,
                schedule=RISING)
    assert game.schedule is RISING
    # Before any hand, the first hand's level.
    assert (game.level, game.stakes, game.small_blind, game.big_blind) == \
        (1, BlindLevel(5, 10), 5, 10)
    levels = []
    for _ in range(6):
        game.play_hand()
        levels.append(game.level)
    # A hand's level stays once it's over, until the next starts.
    assert levels == [1, 1, 2, 2, 3, 3]
    assert [(event.hand, event.level, event.stakes) for event in events
            if isinstance(event, HandStarted)] == \
        [(hand, (hand + 1) // 2, RISING.levels[(hand - 1) // 2]) for hand in range(1, 7)]
    # Everyone at a level sees its blinds, and raises from its big blind.
    assert sorted(set(seen)) == [(level, stakes, stakes.small_blind, stakes.big_blind,
                                  stakes.big_blind, level)
                                 for level, stakes in enumerate(RISING.levels, start=1)]
    blinds = [(event.small_amount, event.big_amount, len(event.antes)) for event in events
              if isinstance(event, BlindsPosted)]
    assert blinds == [(5, 10, 0)] * 2 + [(10, 20, 3)] * 2 + [(20, 40, 1)] * 2


def test_without_a_schedule_a_game_has_fixed_blinds_and_no_ante():
    game = Game([Player("A", 100), Player("B", 100)], 1, 2, lambda player, game: FOLD)
    assert game.schedule == BlindSchedule.fixed(1, 2)
    assert (game.level, game.stakes) == (1, BlindLevel(1, 2))
    with pytest.raises(ValueError, match="Give the small and big blinds"):
        Game([Player("A", 100), Player("B", 100)], None, None, lambda player, game: FOLD)


def test_a_match_plays_its_schedule_from_the_first_level():
    events = []
    match = Match([(name, lambda view: FOLD) for name in "ABC"], 1000, on_event=events.append,
                  schedule=RISING)
    match.run(max_hands=5)
    assert [event.level for event in events if isinstance(event, HandStarted)] == [1, 1, 2, 2, 3]
    with pytest.raises(ValueError, match="The blinds are 1 and 2"):
        Match([(name, lambda view: FOLD) for name in "AB"], 100, 1, 2, schedule=RISING)


def test_simulations_play_every_game_and_deal_from_the_first_level():
    seats = [(name, lambda view: FOLD) for name in "ABC"]
    hands = []
    Simulation(seats, 1000, max_hands=3, rng=random.Random(1), schedule=RISING).run(
        2, on_game=lambda number, match: hands.append(
            [match.game.level, match.hands_played]))
    assert hands == [[2, 3], [2, 3]]
    # A cash deal is one hand, counted in big blinds of the one level it can have.
    results = CashSimulation(seats, 100, duplicate=False, rng=random.Random(1),
                             schedule=BlindSchedule.fixed(5, 10, 2)).run(1)
    # Everyone folds to the big blind, who wins the small blind and the other two antes.
    assert {name: record.deals for name, record in results.records.items()} == \
        {"A": [-0.2], "B": [-0.7], "C": [0.9]}
    with pytest.raises(ValueError, match="its schedule can only have one"):
        CashSimulation(seats, 100, schedule=RISING)


@pytest.mark.parametrize("bad", [True, False, 1.0, 1.5, float("nan"), float("inf"), "1"])
def test_stakes_and_level_lengths_must_be_whole_numbers(bad):
    for field in ("small_blind", "big_blind", "ante"):
        settings = dict(small_blind=1, big_blind=2, ante=0)
        settings[field] = bad
        with pytest.raises(ValueError, match=field):
            BlindLevel(**settings)
    with pytest.raises(ValueError, match="hands_per_level"):
        BlindSchedule(RISING.levels, bad)


@pytest.mark.parametrize("flag", [0, 1, "false", None])
def test_the_ante_kind_must_be_a_boolean(flag):
    with pytest.raises(ValueError, match="big_blind_ante"):
        BlindLevel(1, 2, 1, flag)


def test_integer_like_settings_become_plain_chip_counts_and_lengths():
    class Two:
        def __index__(self):
            return 2

    level = BlindLevel(1, Two(), Two())
    schedule = BlindSchedule([level, BlindLevel(2, 4)], Two())
    assert type(level.big_blind) is type(level.ante) is type(schedule.hands_per_level) is int
    assert schedule.stakes(2) == BlindLevel(1, 2, 2)
    assert schedule.stakes(3) == BlindLevel(2, 4)
