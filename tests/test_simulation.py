import random
import pytest
from agents import AGENTS
from game import Action
from random_agent import RandomAgent
from simulation import (AgentRecord, CashResults, CashSimulation, ChipRecord, Simulation,
                        SimulationResults, _add_game)

FOLD = (Action.FOLD, 0)
CHECK = (Action.CHECK, 0)
CALL = (Action.CALL, 0)


def random_seats(count, seed=0):
    return [(f"Bot {i}", RandomAgent(random.Random(seed + i))) for i in range(count)]


def shover(view):
    """Goes all-in whenever it can, otherwise calls."""
    if view.legal.can_raise:
        return Action.RAISE, view.legal.max_raise_to
    return CALL


def folder(view):
    return CHECK if view.legal.can_check else FOLD


def test_checks_the_seats_up_front():
    with pytest.raises(ValueError, match="2 to 8"):
        Simulation(random_seats(9), 100, 1, 2)


def test_every_game_has_exactly_one_winner_when_played_out():
    results = Simulation(random_seats(4), 50, 1, 2).run(20)
    assert results.games == 20
    assert results.draws == 0
    assert sum(r.wins for r in results.records.values()) == 20
    assert all(r.games == 20 for r in results.records.values())
    assert sorted(place for r in results.records.values() for place in r.places) == \
        sorted(list(range(1, 5)) * 20)
    assert results.hands > 0


def test_the_better_agent_wins_every_game():
    # The folder gives up its blind every hand it can't check, so the shover always ends up with it all.
    results = Simulation([("Shover", shover), ("Folder", folder)], 20, 1, 2).run(6)
    assert results.records["Shover"].wins == 6
    assert results.records["Folder"].wins == 0
    assert results.records["Shover"].average_place == 1
    assert results.records["Folder"].average_place == 2
    assert [name for name, _ in results.ranked()] == ["Shover", "Folder"]


def test_seating_rotates_each_game():
    first_seat = []

    def on_game(number, match):
        first_seat.append(match.players[0].name)

    Simulation(random_seats(3), 20, 1, 2).run(4, on_game)
    assert first_seat == ["Bot 0", "Bot 1", "Bot 2", "Bot 0"]


def test_max_hands_gives_the_game_to_the_chip_leader():
    # Whoever has the button, the folder folds the only hand, so the shover leads after it.
    results = Simulation([("Shover", shover), ("Folder", folder)], 1000, 1, 2,
                         max_hands=1).run(2)
    assert results.hands == 2
    assert results.draws == 0
    assert results.records["Shover"].wins == 2


def test_a_tied_chip_lead_is_a_draw():
    # Two folders just trade blinds, so after two hands they're level.
    results = Simulation([("A", folder), ("B", folder)], 100, 1, 2, max_hands=2).run(3)
    assert results.draws == 3
    assert all(r.wins == 0 for r in results.records.values())


def test_records_with_no_games_are_zero():
    record = AgentRecord()
    assert record.win_rate == 0
    assert record.average_place == 0
    assert SimulationResults({"A": record}).ranked() == [("A", record)]


def test_the_same_seed_plays_the_same_games():
    def standings(seed):
        places = []
        Simulation(random_seats(3), 20, 1, 2, rng=random.Random(seed)).run(
            3, lambda number, match: places.append([p.name for p in match.standings()]))
        return places

    assert standings(5) == standings(5)


def test_cash_hands_start_from_fresh_stacks():
    # The shover takes the folder's blind every hand. Fresh stacks mean the folder never busts,
    # so every hand counts the same.
    results = CashSimulation([("Shover", shover), ("Folder", folder)], 20, 1, 2,
                             duplicate=False).run(10)
    assert results.hands == 10
    # Each hand the folder either folds its small blind (0.5 big blinds) or, in the big blind,
    # faces the shove and folds 1 big blind. Seats alternate, so that averages to 0.75.
    assert results.records["Shover"].bb_per_100 == pytest.approx(75)
    assert results.records["Folder"].bb_per_100 == pytest.approx(-75)
    assert [name for name, _ in results.ranked()] == ["Shover", "Folder"]


def test_duplicate_deals_are_played_once_from_every_seat():
    seen = set()

    def watcher(view):
        seen.add((view.name, " ".join(f"{card.value}{card.suit}" for card in view.hand)))
        return shover(view)

    seats = [("A", watcher), ("B", watcher), ("C", watcher)]
    results = CashSimulation(seats, 20, 1, 2, rng=random.Random(3)).run(1)
    assert results.hands == 3
    assert all(len(record.deals) == 1 for record in results.records.values())
    # The three replays hand out the same three sets of cards, and each agent gets each one.
    hands = {hand for _, hand in seen}
    assert len(hands) == 3
    assert seen == {(name, hand) for name in "ABC" for hand in hands}


def test_duplicate_deals_cancel_out_the_cards_between_equal_agents():
    # The same deterministic agent in every seat plays each seat once, so everyone breaks even.
    results = CashSimulation([("A", shover), ("B", shover), ("C", shover)], 20, 1, 2,
                             rng=random.Random(4)).run(20)
    assert all(record.bb_per_100 == pytest.approx(0) for record in results.records.values())
    assert all(record.margin == pytest.approx(0) for record in results.records.values())


def test_cash_progress_is_reported_after_each_deal():
    numbers = []
    CashSimulation(random_seats(2), 20, 1, 2).run(3, numbers.append)
    assert numbers == [1, 2, 3]


def test_cash_simulation_checks_the_seats_up_front():
    with pytest.raises(ValueError, match="2 to 8"):
        CashSimulation(random_seats(1), 100, 1, 2)


def test_the_margin_shrinks_as_deals_add_up():
    assert ChipRecord([1.0]).margin == float("inf")
    assert ChipRecord([1.0, -1.0] * 2).margin > ChipRecord([1.0, -1.0] * 50).margin
    assert ChipRecord([0.5, 1.5]).bb_per_100 == 100


def test_chip_records_with_no_deals_are_zero():
    record = ChipRecord()
    assert record.bb_per_100 == 0
    assert record.margin == float("inf")
    assert CashResults({"A": record}).ranked() == [("A", record)]


@pytest.mark.parametrize("kind", [Simulation, CashSimulation])
@pytest.mark.parametrize("chips", [0, -1])
def test_a_simulation_needs_chips_to_start_with(kind, chips):
    # Otherwise every game would end before it began, with nobody to place.
    seats = [("A", RandomAgent(random.Random(1))), ("B", RandomAgent(random.Random(2)))]
    with pytest.raises(ValueError, match=f"starting_chips must be at least 1, got {chips}"):
        kind(seats, chips, 1, 2)


def test_a_tournament_needs_at_least_one_hand():
    seats = [("A", RandomAgent(random.Random(1))), ("B", RandomAgent(random.Random(2)))]
    with pytest.raises(ValueError, match="max_hands must be at least 1, got 0"):
        Simulation(seats, 100, 1, 2, max_hands=0)
    Simulation(seats, 100, 1, 2, max_hands=None)


def test_players_tied_for_the_lead_share_first_and_second():
    # Codex's case: one hand of two calling bots, which ends level, so nobody wins, and
    # neither came first.
    seats = [("A", AGENTS["calling"](random.Random(1))), ("B", AGENTS["calling"](random.Random(2)))]
    results = Simulation(seats, 100, 1, 2, max_hands=1, rng=random.Random(19)).run(1)
    assert results.draws == 1
    assert {name: (r.wins, r.places) for name, r in results.records.items()} == {
        "A": (0, [1.5]), "B": (0, [1.5])}
    # The order they're shown in stays as it was.
    assert [name for name, _ in results.ranked()] == ["A", "B"]


@pytest.mark.parametrize("standings, places", [
    ([("A", 50), ("B", 20), ("C", 20), ("D", 20)], [1, 3, 3, 3]),
    ([("A", 30), ("B", 30), ("C", 10), ("D", 0)], [1.5, 1.5, 3, 4]),
    # Busted players keep the places they went out in, though they all have 0 chips.
    ([("A", 100), ("B", 0), ("C", 0)], [1, 2, 3]),
    ([("A", 60), ("B", 40)], [1, 2]),
], ids=["three tied behind", "two tied ahead", "busted", "no ties"])
def test_only_players_still_in_share_places(standings, places):
    results = SimulationResults({name: AgentRecord() for name, _ in standings})
    _add_game(results, standings, 10)
    assert [results.records[name].places for name, _ in standings] == [[p] for p in places]
    assert results.draws == (standings[0][1] == standings[1][1])


@pytest.mark.parametrize("kind", [Simulation, CashSimulation])
def test_integer_like_stacks_are_normalized_before_recording_history(kind):
    import io
    from hand_history import HandHistoryWriter, read_records

    class Stack:
        def __index__(self):
            return 20

    tape = io.StringIO()
    seats = [(name, RandomAgent(random.Random(i))) for i, name in enumerate("AB")]
    kind(seats, Stack(), 1, 2, rng=random.Random(1), history=HandHistoryWriter(tape)).run(1)
    tape.seek(0)
    assert next(read_records(tape))["starting_chips"] == 20
