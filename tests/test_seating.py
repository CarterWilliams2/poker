import io
import json
import random
import sys

import pytest

import simulate
from agents import AGENTS
from hand_history import HandHistoryWriter
from simulation import CashSimulation, Simulation


NAMES = ["A", "B", "C", "D"]


def play(kind, workers, duplicate):
    builders = [AGENTS[k] for k in ("random", "tight", "aggressive", "random")]
    seats = [(name, build if workers else build(random.Random(i)))
             for i, (name, build) in enumerate(zip(NAMES, builders))]
    history = io.StringIO()
    options = {"max_hands": 1} if kind is Simulation else {}
    table = kind(seats, 30, 1, 2, workers=workers, rng=random.Random(79), duplicate=duplicate,
                 seating="mixed", history=HandHistoryWriter(history), **options)
    count = 6 if kind is CashSimulation and duplicate else 24
    progress = []
    results = table.run(count, lambda n, *rest: progress.append(n))
    assert progress == list(range(1, count + 1))
    records = list(map(json.loads, history.getvalue().splitlines()))
    starts = [r for r in records if r["type"] == "match"]
    hands = [r for r in records if r["type"] == "hand"]
    ends = [r for r in records if r["type"] == "match_over"]
    assert len(starts) == len(hands) == 24
    neighbours = set()
    for i in range(0, 24, 4):
        orders = [start["players"] for start in starts[i:i + 4]]
        for position in zip(*orders):
            assert sorted(position) == NAMES
        for order in orders:
            neighbours.add(order[order.index("A") - 1])
        if duplicate:
            assert all(start["info"]["deal"] == i // 4 + 1 for start in starts[i:i + 4])
            cards = [[seat["cards"] for seat in hand["seats"]] for hand in hands[i:i + 4]]
            assert cards == [cards[0]] * 4
    assert len(neighbours) > 1
    if duplicate:
        assert hands[0]["seats"][0]["cards"] != hands[4]["seats"][0]["cards"]
    if kind is Simulation:
        assert len(ends) == 24
        for name, record in results.records.items():
            assert record.wins == sum(first["name"] == name and first["chips"] > second["chips"]
                                      for first, second, *_ in (e["standings"] for e in ends))
    else:
        for deal in range(count):
            assert sum(r.deals[deal] for r in results.records.values()) == 0
    return history.getvalue(), vars(results)


@pytest.mark.parametrize("kind", [Simulation, CashSimulation])
@pytest.mark.parametrize("duplicate", [True, False])
def test_mixed_rounds(kind, duplicate):
    assert play(kind, None, duplicate) == play(kind, None, duplicate)
    assert play(kind, 1, duplicate) == play(kind, 2, duplicate)


def test_invalid_rounds():
    seats = [(name, AGENTS["random"]) for name in NAMES]
    for kind in (CashSimulation, Simulation):
        with pytest.raises(ValueError, match="seating"):
            kind(seats, 30, 1, 2, workers=1, seating="unknown")
    with pytest.raises(ValueError, match="rounds of 4"):
        Simulation(seats, 30, 1, 2, workers=1, duplicate=True).run(5)


@pytest.mark.parametrize("args", [["--hands", "1"], ["--games", "3"], ["--no-duplicate"]])
def test_duplicate_cli_rejects_conflicts(monkeypatch, args, capsys):
    monkeypatch.setattr(sys, "argv", ["simulate.py", "--players", "2", "--duplicate", *args])
    with pytest.raises(SystemExit) as error:
        simulate.main()
    assert error.value.code == 2
    assert "--duplicate" in capsys.readouterr().err.split("error:")[-1]


@pytest.mark.parametrize("kind", [Simulation, CashSimulation])
@pytest.mark.parametrize("duplicate", [True, False])
def test_extending_a_seeded_mixed_run_preserves_earlier_history(kind, duplicate):
    # Reproduce a short run inside a longer one even when the job split changes.
    def history(count, workers):
        file = io.StringIO()
        seats = [(name, AGENTS["random"]) for name in NAMES]
        options = {"max_hands": 3} if kind is Simulation else {}
        kind(seats, 30, 1, 2, workers=workers, rng=random.Random(123),
             history=HandHistoryWriter(file), seating="mixed",
             duplicate=duplicate, **options).run(count)
        return file.getvalue()

    assert history(32, 2).startswith(history(8, 1))
