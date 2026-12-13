import dataclasses
import functools
import inspect
import random
import pytest
from agents import AGENTS, BOTS
from game import Action
from hand_strength_agent import TUNED_SETTINGS, HandStrengthAgent
from match import Match
from sharp_agent import SHARP_SETTINGS, SharpAgent
from simulation import CashSimulation, Simulation
from table_view import LegalActions
from conftest import LOOK, view_at

FOLD = (Action.FOLD, 0)
CHECK = (Action.CHECK, 0)
CALL = (Action.CALL, 0)

# Heads-up with blinds of 5 and 10: A is the button and small blind, and acts first before the
# flop. A has aces and B K-7. After a burn the flop is A 9 4, giving A a set, then the turn J
# and the river 8.
SET_DECK = "AS KD AH 7C 2S AD 9C 4S 5D JH 6D 8C"
# A raises to 30 and B calls, then B checks the flop to A: a pot of 60.
FLOP_CHECKED_TO_A = [(Action.RAISE, 30), CALL, CHECK, LOOK]
# The same, with both checking the flop and B checking the turn.
TURN_CHECKED_TO_A = [(Action.RAISE, 30), CALL, CHECK, CHECK, CHECK, LOOK]
RIVER_CHECKED_TO_A = [(Action.RAISE, 30), CALL, CHECK, CHECK, CHECK, CHECK, CHECK, LOOK]


def decide(chips, actions, deck=None, **settings):
    """Asks a seeded SharpAgent what it would do at the LOOK marker."""
    view = view_at(chips, actions, deck) if deck else view_at(chips, actions)
    return SharpAgent(random.Random(0), **settings)(view)


def chance_of(monkeypatch, chance):
    """Makes every equity estimate the agent asks for come out at chance."""
    monkeypatch.setattr("sharp_agent.equity", lambda *args: chance)


def test_defaults_are_the_tuned_settings_with_both_switches_off():
    agent = SharpAgent()
    assert isinstance(agent, HandStrengthAgent) and isinstance(agent._rng, random.Random)
    for setting, value in TUNED_SETTINGS.items():
        assert getattr(agent, f"_{setting}") == value
    assert (agent._raiser_floor, agent._samples) == (-1, 100)
    assert (agent._geometric, agent._river_value) == (False, None)


def results(build, seed):
    """Seeded duplicate cash deals heads-up and six-handed, and short tournaments, with build in
    the first seat: every seat's winnings deal by deal, and every game's places."""
    heads_up = [("Bot", build), ("Random", AGENTS["random"])]
    table = [("Bot", build)] + [(name, AGENTS[name])
                                for name in ("random", "calling", "aggressive", "tight", "tuned")]
    cash = [CashSimulation(seats, 100, 1, 2, rng=random.Random(seed), workers=1).run(50)
            for seats in (heads_up, table)]
    games = Simulation(table, 60, 1, 2, max_hands=40, rng=random.Random(seed), workers=1).run(2)
    return ([{name: record.deals for name, record in result.records.items()} for result in cash],
            {name: record.places for name, record in games.records.items()}, games.hands)


def test_with_both_switches_off_it_plays_exactly_like_tuned():
    assert results(SharpAgent, 11) == results(AGENTS["tuned"], 11)


def test_with_both_switches_off_it_plays_exactly_like_hand_strength_with_a_raiser_floor():
    # Tuned leaves raiser_floor at -1, which ignores who raised, so this checks that too.
    floor = {**TUNED_SETTINGS, "raiser_floor": 8}
    assert results(functools.partial(SharpAgent, raiser_floor=8), 11) == \
        results(functools.partial(HandStrengthAgent, **floor), 11)


@pytest.mark.parametrize("switch", [{"geometric": True}, {"river_value": 0.55}, SHARP_SETTINGS])
def test_each_switch_changes_how_it_plays(switch):
    # So the test above isn't passing only because these games never reach a switch.
    assert results(functools.partial(SharpAgent, **switch), 11) != results(AGENTS["tuned"], 11)


def test_keeps_only_its_random_source_and_settings_which_never_change():
    # A saved match rebuilds a bot by name from its random source, so the agent must keep that
    # as _rng, and nothing else that changes as it plays.
    agent = SharpAgent(random.Random(3), **SHARP_SETTINGS)
    settings = [name for name in inspect.signature(SharpAgent).parameters if name != "rng"]
    assert set(vars(agent)) == {"_rng"} | {f"_{name}" for name in settings}
    before = {key: value for key, value in vars(agent).items() if key != "_rng"}
    seats = [("Sharp", agent), ("Calling", AGENTS["calling"](random.Random(1))),
             ("Random", AGENTS["random"](random.Random(2)))]
    Match(seats, 100, 1, 2, rng=random.Random(4)).run(max_hands=30)
    assert {key: value for key, value in vars(agent).items() if key != "_rng"} == before
    assert agent._rng.getstate() != random.Random(3).getstate()


def test_calls_a_hand_strong_enough_to_raise_when_raising_is_not_allowed():
    # B bets everything it has on the flop, so A can't raise its set. Even with a call margin
    # nothing reaches, a hand it would raise calls.
    actions = [(Action.RAISE, 30), CALL, (Action.RAISE, 170), LOOK]
    assert decide([200, 200], actions, SET_DECK, call_margin=0.9) == CALL


@pytest.mark.parametrize("chance, expected", [(1 / 3, FOLD), (0.34, CALL)])
def test_calls_when_its_chance_beats_the_share_of_the_pot_it_pays(monkeypatch, chance, expected):
    chance_of(monkeypatch, chance)
    # B bets 60 into 60 on the flop: calling 60 for a pot of 180 pays a third of it.
    actions = [(Action.RAISE, 30), CALL, (Action.RAISE, 60), LOOK]
    assert decide([200, 200], actions, SET_DECK, call_margin=0) == expected


# geometric

def geometric(pot, behind, streets):
    return round(((1 + 2 * behind / pot) ** (1 / streets) - 1) / 2 * pot)


def test_geometric_bets_the_same_share_of_the_pot_each_street():
    # A flops a set with 170 behind into a pot of 60. Tuned bets 1.75 times the pot, 105.
    # Three equal bets of 26, about 44% of the pot, would get all 170 in by the river.
    assert decide([200, 200], FLOP_CHECKED_TO_A, SET_DECK) == (Action.RAISE, 105)
    assert geometric(60, 170, 3) == 26
    assert decide([200, 200], FLOP_CHECKED_TO_A, SET_DECK, geometric=True) == (Action.RAISE, 26)


def test_geometric_bets_more_of_the_pot_with_fewer_streets_left():
    assert decide([200, 200], TURN_CHECKED_TO_A, SET_DECK, geometric=True) == \
        (Action.RAISE, geometric(60, 170, 2))
    # On the river that's everything.
    assert decide([200, 200], RIVER_CHECKED_TO_A, SET_DECK, geometric=True) == \
        (Action.RAISE, 170)


def test_geometric_sizes_for_the_shorter_stack():
    # B has only 70 left, so that's all that can go in, whatever A has.
    view = view_at([400, 100], RIVER_CHECKED_TO_A, SET_DECK)
    assert view.legal.max_raise_to == 370
    assert decide([400, 100], FLOP_CHECKED_TO_A, SET_DECK, geometric=True) == \
        (Action.RAISE, geometric(60, 70, 3))
    assert decide([400, 100], RIVER_CHECKED_TO_A, SET_DECK, geometric=True) == (Action.RAISE, 70)


def test_geometric_leaves_out_stacks_that_folded():
    # Three-handed, A raises to 30, B calls and C folds with 390 left. On the flop B checks to
    # A's set of aces: B's 70 is all that can still go in.
    actions = [(Action.RAISE, 30), CALL, FOLD, CHECK, LOOK]
    assert decide([200, 100, 400], actions, geometric=True) == \
        (Action.RAISE, geometric(70, 70, 3))


def test_geometric_sizes_for_the_deepest_opponent_still_in():
    # Three-handed, A raises to 30 and both call. On the flop B and C check to A's set of aces,
    # with 70 and 270 left: C can still put in all of A's 170.
    actions = [(Action.RAISE, 30), CALL, CALL, CHECK, CHECK, LOOK]
    assert decide([200, 100, 300], actions, geometric=True) == \
        (Action.RAISE, geometric(90, 170, 3))


def test_geometric_raises_a_bet_by_the_pot_after_calling():
    # B bets 20 into 60, so A calls 20 into a pot of 100 with 150 behind, and raises on top.
    actions = [(Action.RAISE, 30), CALL, (Action.RAISE, 20), LOOK]
    assert decide([200, 200], actions, SET_DECK, geometric=True) == \
        (Action.RAISE, 20 + geometric(100, 150, 3))


@pytest.mark.parametrize("chips", [[100, 400], [400, 100]])
def test_geometric_sizes_for_what_is_left_after_calling(chips):
    # On the turn B bets 20 into 60. Whichever of them is shorter has 50 left after A calls.
    actions = [(Action.RAISE, 30), CALL, CHECK, CHECK, (Action.RAISE, 20), LOOK]
    assert decide(chips, actions, SET_DECK, geometric=True) == \
        (Action.RAISE, 20 + geometric(100, 50, 2))


def test_geometric_raises_at_least_the_minimum():
    # B has 10 left: three equal bets would be 3 each, but the least A can bet is 10.
    assert decide([400, 40], FLOP_CHECKED_TO_A, SET_DECK, geometric=True) == (Action.RAISE, 10)


def test_geometric_leaves_raises_before_the_flop_alone():
    # A raises its aces 1.75 times the pot after calling (20), as tuned does.
    assert decide([200, 200], [LOOK], SET_DECK, geometric=True) == (Action.RAISE, 10 + 35)


# river_value

@pytest.mark.parametrize("chance, expected", [
    # Below postflop_raise (0.65) but at least river_value: half the pot of 60.
    (0.6, (Action.RAISE, 30)),
    (0.55, (Action.RAISE, 30)),
    (0.5, CHECK),
    # Strong enough to bet anyway, by raise_size: 1.75 times the pot.
    (0.7, (Action.RAISE, 105)),
])
def test_river_value_bets_half_the_pot_with_a_thin_edge(monkeypatch, chance, expected):
    chance_of(monkeypatch, chance)
    assert decide([200, 200], RIVER_CHECKED_TO_A, SET_DECK, river_value=0.55) == expected


def test_river_value_is_off_by_default(monkeypatch):
    chance_of(monkeypatch, 0.6)
    assert decide([200, 200], RIVER_CHECKED_TO_A, SET_DECK) == CHECK


def test_river_value_waits_for_the_river(monkeypatch):
    chance_of(monkeypatch, 0.6)
    assert decide([200, 200], TURN_CHECKED_TO_A, SET_DECK, river_value=0.55) == CHECK


def test_river_value_only_bets_into_one_opponent(monkeypatch):
    chance_of(monkeypatch, 0.6)
    # Three-handed, B and C check to A on the river.
    actions = [CALL, CALL, CHECK] + [CHECK] * 8 + [LOOK]
    assert decide([200, 200, 200], actions, river_value=0.55) == CHECK


def test_river_value_never_raises_a_bet_thin(monkeypatch):
    chance_of(monkeypatch, 0.6)
    # B bets 30 into 60 on the river: A calls, as tuned would, rather than raising.
    actions = [(Action.RAISE, 30), CALL] + [CHECK] * 4 + [(Action.RAISE, 30), LOOK]
    assert decide([200, 200], actions, SET_DECK, river_value=0.55) == CALL


def test_river_value_bets_no_more_than_it_has(monkeypatch):
    chance_of(monkeypatch, 0.6)
    # A limps with 14 chips and everyone checks to A on the river: half the pot of 20 is 10,
    # but A has 4 left.
    actions = [CALL, CHECK] + [CHECK] * 5 + [LOOK]
    assert decide([14, 200], actions, SET_DECK, river_value=0.55) == (Action.RAISE, 4)


def test_river_value_checks_when_it_cannot_bet(monkeypatch):
    chance_of(monkeypatch, 0.6)
    view = view_at([200, 200], RIVER_CHECKED_TO_A, SET_DECK)
    view = dataclasses.replace(view, legal=LegalActions(True, 0, None, None))
    assert SharpAgent(random.Random(0), river_value=0.55)(view) == CHECK


# Both switches keep to whatever range of raises the table allows.

@pytest.mark.parametrize("settings, smallest, largest, expected", [
    # All in on the river is 170, but only up to 100 is allowed.
    ({"geometric": True}, 10, 100, 100),
    # A thin bet is 30, but at least 40 is needed.
    ({"river_value": 0.55}, 40, 170, 40),
])
def test_bets_inside_the_legal_range(monkeypatch, settings, smallest, largest, expected):
    chance_of(monkeypatch, 0.9 if "geometric" in settings else 0.6)
    view = view_at([200, 200], RIVER_CHECKED_TO_A, SET_DECK)
    view = dataclasses.replace(view, legal=LegalActions(True, 0, smallest, largest))
    assert SharpAgent(random.Random(0), **settings)(view) == (Action.RAISE, expected)


# The registered bot

def test_sharp_is_registered_with_its_settings():
    bot = BOTS["sharp"]
    assert bot.settings == SHARP_SETTINGS == {"geometric": True, "river_value": 0.55}
    agent = bot.build(random.Random(1))
    assert isinstance(agent, SharpAgent)
    for setting, value in SHARP_SETTINGS.items():
        assert getattr(agent, f"_{setting}") == value
