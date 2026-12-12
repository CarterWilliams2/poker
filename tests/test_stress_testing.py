import dataclasses
import itertools
import random
import pytest
import hand_history
import stress_testing
import table_view
from agents import AGENTS
from blinds import BlindLevel, BlindSchedule
from fuzz_agent import FuzzAgent
from game import Action, Game
from hand_history import HandHistoryWriter
from match import MatchOver
from player import Player
from referee import SPOTS, HistoryCheck, Referee
from simulation import CashSimulation, Simulation
from stress_testing import (ANTES, BLINDS, CASH, HANDS_A_CHUNK, HANDS_PER_LEVEL, LEVELS,
                            MAX_HANDS, STACKS, STRESS_BOTS, TOURNAMENT, Chunk, StressFailure,
                            every_table, random_chunks, run_chunk, run_stress)

# Spelled out, so a bot dropped from the stress test fails here.
BOT_NAMES = ["random", "calling", "aggressive", "strength", "tuned", "tight", "sharp", "fuzz"]
SIZES = range(2, 9)


def test_every_registered_bot_and_the_fuzz_agent_are_stress_tested():
    assert list(STRESS_BOTS) == BOT_NAMES
    assert all(STRESS_BOTS[name] is AGENTS[name] for name in AGENTS)
    assert STRESS_BOTS["fuzz"] is FuzzAgent


def test_every_table_has_each_bot_alone_and_mixed_tables_at_every_size():
    chunks = every_table(5)
    tables = {chunk.bots for chunk in chunks}
    assert {(name,) * size for name in BOT_NAMES for size in SIZES} < tables
    mixed = sorted((bots for bots in tables if len(set(bots)) > 1), key=len)
    assert [len(bots) for bots in mixed] == list(SIZES)
    # As many different bots as there are seats, up to all eight.
    assert [len(set(bots)) for bots in mixed] == [2, 3, 4, 5, 6, 7, 8]
    # Every table as a tournament and as duplicate cash, at fixed blinds of 1 and 2.
    fixed = [chunk for chunk in chunks if chunk.schedule() == BlindSchedule.fixed(1, 2)]
    assert sorted((chunk.bots, chunk.kind) for chunk in fixed) == \
        sorted((bots, kind) for bots in tables for kind in (TOURNAMENT, CASH))
    # And each mixed table with each player posting an ante and with a big blind ante, the
    # blinds and antes going up, and as cash with antes most stacks can't cover with a blind.
    antes = [chunk for chunk in chunks if chunk not in fixed]
    assert sorted((chunk.bots, chunk.kind, chunk.big_blind_ante, len(chunk.schedule().levels))
                  for chunk in antes) == \
        sorted((bots, kind, big_blind_ante, levels) for bots in mixed
               for kind, big_blind_ante, levels in [(TOURNAMENT, False, 3), (TOURNAMENT, True, 3),
                                                    (CASH, False, 1)])
    for chunk in antes:
        schedule = chunk.schedule()
        assert all(level.ante > 0 for level in schedule.levels)
        if chunk.kind == CASH:
            assert chunk.starting_chips < chunk.ante + chunk.big_blind
        else:
            assert schedule.hands_per_level < chunk.max_hands // 2
    assert every_table(5) == chunks and every_table(6) != chunks


def test_every_bot_alone_and_mixed_at_every_table_size_plays_by_the_rules():
    # Every hand is checked by a Referee, every view the bots decide from too, and the hand
    # history must read back. run_stress raises StressFailure at anything wrong. Two workers
    # play it in about half the time, and outside the coverage tracing, which slows it a lot.
    chunks = every_table(5)
    played = []
    seen = run_stress(chunks, workers=2, on_chunk=lambda chunk, counts: played.append(
        (chunk, counts["hands"])))
    assert sorted((chunk for chunk, _ in played), key=chunks.index) == chunks
    # Every chunk played hands: a tournament at least one, and a cash deal one from each seat.
    assert all(hands >= (1 if chunk.kind == TOURNAMENT else len(chunk.bots))
               for chunk, hands in played)
    assert seen["hands"] == sum(hands for _, hands in played) > 1000
    assert seen["showdowns"] and seen["side pots"] and seen["busted"]


def test_the_fuzz_agent_takes_the_stress_test_through_every_odd_spot():
    # Fuzz, random and calling bots eight-handed, with blinds of 2 and 5 and 30 chips each, so
    # stacks are short and uneven.
    bots = ("fuzz", "random", "calling", "fuzz", "random", "calling", "random", "fuzz")
    chunks = [Chunk(TOURNAMENT, bots, 30, 2, 5, 12, seed, 200) for seed in range(4)]
    # The same with a big blind ante, going up every 10 hands.
    chunks += [Chunk(TOURNAMENT, bots, 30, 2, 5, 12, seed, 200, 5, True,
                     later_levels=((3, 6, 6), (5, 10, 10)), hands_per_level=10)
               for seed in range(2)]
    # Five-handed with stacks of 7 against each player's ante of 3, then 4, so players are
    # often all in for the ante, and now and then everyone else folds to one, each getting
    # back what they put in over it.
    short = ("fuzz", "random", "fuzz", "random", "fuzz")
    chunks += [Chunk(TOURNAMENT, short, 7, 1, 2, 12, seed, 200, 3, later_levels=((2, 4, 4),),
                     hands_per_level=6) for seed in range(12)]
    # Between them these go through every spot the referee knows.
    seen = run_stress(chunks)
    assert [spot for spot in SPOTS if not seen[spot]] == []


def test_random_chunks_cover_every_size_kind_mix_stack_and_blinds():
    chunks = list(itertools.islice(random_chunks(3), 300))
    assert chunks == list(itertools.islice(random_chunks(3), 300))
    assert chunks[:5] != list(itertools.islice(random_chunks(4), 5))
    assert {len(chunk.bots) for chunk in chunks} == set(SIZES)
    assert {bot for chunk in chunks for bot in chunk.bots} == set(BOT_NAMES)
    assert [chunk.kind for chunk in chunks[:4]] == [TOURNAMENT, CASH, TOURNAMENT, CASH]
    alone = [chunk for chunk in chunks if len(set(chunk.bots)) == 1]
    assert 0.2 < len(alone) / len(chunks) < 0.5
    assert {chunk.starting_chips for chunk in chunks} == set(STACKS)
    assert {(chunk.small_blind, chunk.big_blind) for chunk in chunks} == set(BLINDS)
    assert len({chunk.seed for chunk in chunks}) == len(chunks)
    # No ante, each player's ante and the big blind ante, at every size.
    assert {(chunk.ante > 0, chunk.big_blind_ante) for chunk in chunks} == \
        {(False, False), (True, False), (True, True)}
    assert {chunk.ante for chunk in chunks} == \
        {max(1, round(share * big)) if share else 0 for share in ANTES for _, big in BLINDS}
    # About half the tournaments have the blinds and antes doubling, level after level.
    levels = [chunk for chunk in chunks if chunk.later_levels]
    assert {chunk.kind for chunk in levels} == {TOURNAMENT}
    assert 0.3 < len(levels) / (len(chunks) / 2) < 0.7
    assert {chunk.hands_per_level for chunk in levels} == set(HANDS_PER_LEVEL)
    for chunk in levels:
        assert chunk.schedule().levels == tuple(
            BlindLevel(chunk.small_blind * 2 ** n, chunk.big_blind * 2 ** n, chunk.ante * 2 ** n,
                       chunk.big_blind_ante) for n in range(LEVELS))
    for chunk in chunks:
        if chunk.kind == CASH:
            # A deal is a hand from each seat.
            assert HANDS_A_CHUNK <= chunk.units * len(chunk.bots) < HANDS_A_CHUNK + len(chunk.bots)
        else:
            assert chunk.max_hands == MAX_HANDS and chunk.units >= 1


def test_any_number_of_workers_checks_the_same_hands():
    # Short chunks, and more of them than two workers have in flight at once.
    chunks = [dataclasses.replace(chunk, units=1)
              for chunk in itertools.islice(random_chunks(8), 10)]
    one = run_stress(chunks, workers=1)
    finished = []
    assert run_stress(chunks, workers=2, on_chunk=lambda chunk, seen: finished.append(chunk)) \
        == one
    assert sorted(finished, key=chunks.index) == chunks
    assert one["hands"] > 10


def test_simulations_played_by_workers_are_checked_from_their_events():
    # With workers the referee can't see the views, which are in other processes, but every
    # event comes back to it through the history, in order.
    bots = ["fuzz", "tuned", "random", "calling", "fuzz", "aggressive"]
    seats = [(f"{bot} {seat}", STRESS_BOTS[bot]) for seat, bot in enumerate(bots, start=1)]
    for kind, units in [(Simulation, 4), (CashSimulation, 8)]:
        history = HistoryCheck()
        referee = Referee(1, 2, history)
        writer = HandHistoryWriter(history, on_event=referee)
        if kind is Simulation:
            simulation = Simulation(seats, 40, 1, 2, max_hands=60, rng=random.Random(1),
                                    history=writer, workers=2)
        else:
            simulation = CashSimulation(seats, 40, 1, 2, rng=random.Random(2), history=writer,
                                        workers=2)
        results = simulation.run(units)
        assert referee.finish()["hands"] == results.hands > units


def cheat(rng):
    """Raises to 1, which is never a legal raise with 50 chips."""
    return lambda view: (Action.RAISE, 1)


def test_a_failing_chunk_says_how_to_play_it_again(monkeypatch):
    monkeypatch.setitem(STRESS_BOTS, "cheat", cheat)
    chunk = Chunk(CASH, ("random", "cheat"), 50, 1, 2, 3, 99)
    with pytest.raises(StressFailure) as failure:
        run_chunk(chunk)
    message = str(failure.value)
    assert message.startswith(f"{chunk!r} failed. Play it again with "
                              f"stress_testing.run_chunk(stress_testing.{chunk!r}).")
    assert "IllegalActionError: cheat 2 tried to raise 1." in message
    assert eval(f"stress_testing.{chunk!r}") == chunk
    # Blind levels too.
    levels = Chunk(TOURNAMENT, ("random",) * 3, 10, 1, 2, 1, 5, 20, 1, True, ((2, 4, 2),), 5)
    assert eval(f"stress_testing.{levels!r}") == levels


def test_a_failure_in_a_worker_comes_back_naming_its_chunk():
    # Short chunks to play while the failing one is sent to a worker.
    chunks = [dataclasses.replace(chunk, units=1)
              for chunk in itertools.islice(random_chunks(8), 3)]
    chunks.append(Chunk(CASH, ("nobody", "fuzz"), 50, 1, 2, 2, 1))
    with pytest.raises(StressFailure, match=r"(?s)Chunk\(kind='cash', bots=\('nobody'.*"
                                            r"KeyError: 'nobody'"):
        run_stress(chunks, workers=2)


def test_a_chunk_checks_every_view_the_bots_decide_from(monkeypatch):
    # Offers one raise total fewer than the rules allow, which calling bots never notice.
    real = table_view._legal_actions

    def short_by_one(player, game):
        legal = real(player, game)
        if not legal.can_raise:
            return legal
        return dataclasses.replace(legal, max_raise_to=legal.max_raise_to - 1)

    monkeypatch.setattr(table_view, "_legal_actions", short_by_one)
    with pytest.raises(StressFailure, match="was shown the wrong legal"):
        run_chunk(Chunk(CASH, ("calling", "calling", "calling"), 50, 1, 2, 2, 7))


def test_a_chunk_checks_its_hand_history_reads_back(monkeypatch):
    # Writes every player's hole cards the other way round.
    monkeypatch.setattr(hand_history, "_texts",
                        lambda cards: [hand_history.card_text(card) for card in cards][::-1])
    with pytest.raises(StressFailure, match="reads back as different events"):
        run_chunk(Chunk(CASH, ("calling", "calling"), 50, 1, 2, 2, 7))


def test_a_chunk_checks_nothing_was_left_half_done(monkeypatch):
    finished = []

    class Watched(Referee):
        def finish(self):
            finished.append(self.seen["hands"])
            return super().finish()

    monkeypatch.setattr(stress_testing, "Referee", Watched)
    seen = run_chunk(Chunk(TOURNAMENT, ("fuzz", "random", "calling"), 20, 1, 2, 2, 7, 30))
    assert finished == [seen["hands"]] and seen["hands"] > 2


def test_a_cash_chunk_checks_the_stacks_every_hand_leaves(monkeypatch):
    # Every pot pays a chip more than it holds, which the PotAwarded events don't show. A cash
    # deal is a match of one hand, so no later hand or MatchOver shows the stacks either: only
    # what each player is told when the hand is over.
    real = Player.collect
    monkeypatch.setattr(Player, "collect", lambda player, amount: real(player, amount + 1))
    with pytest.raises(StressFailure, match="was told the wrong seats, won"):
        run_chunk(Chunk(CASH, ("calling", "calling"), 50, 1, 2, 1, 7))


TOURNAMENT_CHUNK = Chunk(TOURNAMENT, ("fuzz", "random", "calling"), 20, 1, 2, 2, 7, 30)


def test_a_tournament_chunk_checks_every_game_ends(monkeypatch):
    class Unfinished(HandHistoryWriter):
        """Writes and passes on every event but MatchOver."""

        def __call__(self, event):
            if not isinstance(event, MatchOver):
                super().__call__(event)

    monkeypatch.setattr(stress_testing, "HandHistoryWriter", Unfinished)
    with pytest.raises(StressFailure, match="2 tournaments were played, but 0 ended with a "
                                            "MatchOver"):
        run_chunk(TOURNAMENT_CHUNK)


def test_a_tournament_chunk_checks_the_payouts_its_games_keep(monkeypatch):
    # Leaves out the last pot, which nothing but Game.payouts shows.
    real = Game.payouts
    monkeypatch.setattr(Game, "payouts", property(lambda game: real.fget(game)[:-1]))
    with pytest.raises(StressFailure, match="payouts aren't the pots it paid"):
        run_chunk(TOURNAMENT_CHUNK)
