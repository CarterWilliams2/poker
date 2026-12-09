"""Stress tests for the engine: every registered bot, and FuzzAgent, playing many seeded hands
at every table size, tournaments and duplicate cash, with a Referee checking each one.

Every hand is checked for illegal moves (Match raises IllegalActionError), for anything the
Referee finds against the rules or the chip counts, and for a hand history that doesn't read
back as the events played. In this process, every view of the table an agent decides from is
checked too, and so is what every player is told when a hand is over, with the engine's
stacks after it. Every tournament must end with a MatchOver, and the Payouts its game kept
for its last hand must be the pots it paid.

The work is split into chunks, each a seeded Simulation or CashSimulation of one table, played
from its seed alone, so a chunk plays the same on any worker, and a failure names the chunk to
play again. tests/test_stress_testing.py runs a couple of thousand hands on every pytest run,
and stress.py runs millions by hand.
"""
import itertools
import math
import random
import traceback
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, wait
from dataclasses import dataclass
from typing import Callable, Iterable
from agents import AGENTS
from blinds import BlindLevel, BlindSchedule
from fuzz_agent import FuzzAgent
from hand_history import HandHistoryWriter
from match import MAX_PLAYERS, MIN_PLAYERS
from referee import Audited, HistoryCheck, Referee, RuleBroken
from simulation import CashSimulation, Simulation, worker_pool

# Every registered bot, so a new one is stress tested as soon as it's added, and the fuzz agent.
STRESS_BOTS = {**AGENTS, "fuzz": FuzzAgent}

TOURNAMENT = "tournament"
CASH = "cash"

# Starting stacks and blinds for random_chunks to pick from: stacks of a blind or two, where
# blinds put players all in, up to deep ones with room for many raises.
STACKS = (1, 3, 10, 25, 60, 100, 200, 400)
BLINDS = ((1, 2), (2, 5), (5, 10))
# The antes random_chunks picks from, as fractions of the big blind: none, a small one, and
# antes as big as the big blind, which put the shortest stacks all in before any blind.
ANTES = (0, 0.2, 1)
# How many hands each level of a tournament's blind schedule lasts, when it has one.
HANDS_PER_LEVEL = (5, 10, 25)
# How many levels a schedule has, each doubling the last one's blinds and ante.
LEVELS = 4
# Roughly how many hands a chunk from random_chunks plays.
HANDS_A_CHUNK = 200
# The most hands a tournament from random_chunks plays before it goes to the chip leader, so
# a table of calling bots can't go on for ever.
MAX_HANDS = 150


@dataclass(frozen=True)
class Chunk:
    """A seeded run at one table, bots by their STRESS_BOTS names in seat order: units games
    of a tournament, each up to max_hands hands, or units duplicate cash deals.

    The blinds start at small_blind and big_blind with an ante of ante, which with
    big_blind_ante the big blind posts for the table. later_levels are the levels after that,
    as (small blind, big blind, ante), each lasting hands_per_level hands."""
    kind: str
    bots: tuple[str, ...]
    starting_chips: int
    small_blind: int
    big_blind: int
    units: int
    seed: int
    max_hands: int | None = None
    ante: int = 0
    big_blind_ante: bool = False
    later_levels: tuple[tuple[int, int, int], ...] = ()
    hands_per_level: int | None = None

    def schedule(self):
        """The chunk's blinds and antes as a BlindSchedule."""
        levels = [(self.small_blind, self.big_blind, self.ante), *self.later_levels]
        return BlindSchedule(tuple(BlindLevel(small, big, ante, self.big_blind_ante)
                                   for small, big, ante in levels), self.hands_per_level)


class StressFailure(Exception):
    """A chunk found something wrong. The message names the chunk, so it can be played again
    with run_chunk, and says what went wrong where."""


def run_chunk(chunk: Chunk):
    """Plays a chunk with a Referee checking every hand and every view, and returns a Counter
    of the odd spots it went through (see referee.SPOTS). Raises StressFailure if anything
    breaks a rule or fails, such as an IllegalActionError."""
    try:
        return _play(chunk)
    except Exception as error:
        raise StressFailure(f"{chunk!r} failed. Play it again with "
                            f"stress_testing.run_chunk(stress_testing.{chunk!r}).\n"
                            f"{traceback.format_exc()}") from error


def _play(chunk: Chunk):
    rng = random.Random(chunk.seed)
    history = HistoryCheck()
    schedule = chunk.schedule()
    referee = Referee(None, None, history, schedule)
    writer = HandHistoryWriter(history, on_event=referee)
    names = [f"{bot} {seat}" for seat, bot in enumerate(chunk.bots, start=1)]
    seats = [(name, Audited(STRESS_BOTS[bot](random.Random(rng.getrandbits(64))), referee, name))
             for name, bot in zip(names, chunk.bots)]
    deck = random.Random(rng.getrandbits(64))
    if chunk.kind == TOURNAMENT:
        # Simulation hands over each game's Match once it's over, so the Payouts its game kept
        # for the last hand can be checked. CashSimulation keeps its matches to itself.
        Simulation(seats, chunk.starting_chips, max_hands=chunk.max_hands, rng=deck,
                   history=writer, schedule=schedule).run(
            chunk.units, on_game=lambda number, match: referee.check_payouts(match.game.payouts))
    else:
        CashSimulation(seats, chunk.starting_chips, rng=deck, history=writer,
                       schedule=schedule).run(chunk.units)
    seen = referee.finish()
    # A cash deal plays one hand a match, with no MatchOver, but every tournament must end.
    if chunk.kind == TOURNAMENT and seen["matches over"] != chunk.units:
        raise RuleBroken(f"{chunk.units} tournaments were played, but {seen['matches over']} "
                         f"ended with a MatchOver")
    return seen


def every_table(seed: int):
    """Chunks covering every bot alone at every table size, then a mixed table of every size,
    each as a tournament of up to 20 hands and as a duplicate cash deal, with stacks of 30 and
    blinds of 1 and 2. Mixed tables seat bots in turn from a seeded shuffle, so each size has
    as many different bots as it can.

    Each mixed table also plays two tournaments of up to 40 hands with blinds going up every 8
    hands, one with each player posting an ante and one with a big blind ante, and a cash deal
    with stacks of 4 against antes of 3, so most players are all in before the blinds."""
    rng = random.Random(seed)
    names = list(STRESS_BOTS)
    tables = [(bot,) * seats for bot in names for seats in range(MIN_PLAYERS, MAX_PLAYERS + 1)]
    mixed = []
    for seats in range(MIN_PLAYERS, MAX_PLAYERS + 1):
        order = rng.sample(names, len(names))
        mixed.append(tuple(itertools.islice(itertools.cycle(order), seats)))
    chunks = []
    for bots in tables + mixed:
        chunks.append(Chunk(TOURNAMENT, bots, 30, 1, 2, 1, rng.getrandbits(64), 20))
        chunks.append(Chunk(CASH, bots, 30, 1, 2, 1, rng.getrandbits(64)))
    for bots in mixed:
        chunks.append(Chunk(TOURNAMENT, bots, 30, 1, 2, 1, rng.getrandbits(64), 40, 1,
                            later_levels=((2, 4, 1), (3, 6, 2)), hands_per_level=8))
        chunks.append(Chunk(TOURNAMENT, bots, 30, 1, 2, 1, rng.getrandbits(64), 40, 2, True,
                            later_levels=((2, 4, 4), (3, 6, 6)), hands_per_level=8))
        chunks.append(Chunk(CASH, bots, 4, 1, 2, 1, rng.getrandbits(64), ante=3))
    return chunks


def random_chunks(seed: int):
    """An endless run of chunks, each about HANDS_A_CHUNK hands at a random table: a random
    size, everyone the same bot a third of the time and a random mix otherwise, a random stack
    from STACKS and blinds from BLINDS, alternating tournaments and duplicate cash.

    Each also gets an ante from ANTES, as a share of the big blind but at least 1, posted by
    each player or as a big blind ante. Half the tournaments have a blind schedule of LEVELS
    levels, each doubling the blinds and ante, every so many hands from HANDS_PER_LEVEL."""
    rng = random.Random(seed)
    names = list(STRESS_BOTS)
    kind = CASH
    while True:
        kind = TOURNAMENT if kind == CASH else CASH
        seats = rng.randint(MIN_PLAYERS, MAX_PLAYERS)
        if rng.random() < 1 / 3:
            bots = (rng.choice(names),) * seats
        else:
            bots = tuple(rng.choice(names) for _ in range(seats))
        chips = rng.choice(STACKS)
        small, big = rng.choice(BLINDS)
        share = rng.choice(ANTES)
        ante = max(1, round(share * big)) if share else 0
        # Drawn even with no ante, so every chunk takes as many numbers from rng.
        big_blind_ante = rng.random() < 1 / 2 and ante > 0
        blinds = {"ante": ante, "big_blind_ante": big_blind_ante}
        if kind == TOURNAMENT:
            if rng.random() < 1 / 2:
                blinds["later_levels"] = tuple((small * 2 ** level, big * 2 ** level,
                                                ante * 2 ** level) for level in range(1, LEVELS))
                blinds["hands_per_level"] = rng.choice(HANDS_PER_LEVEL)
            # A tournament is often over in a few dozen hands, more with deeper stacks.
            games = max(1, HANDS_A_CHUNK // min(MAX_HANDS, 10 + 2 * chips // big))
            yield Chunk(kind, bots, chips, small, big, games, rng.getrandbits(64), MAX_HANDS,
                        **blinds)
        else:
            yield Chunk(kind, bots, chips, small, big, math.ceil(HANDS_A_CHUNK / seats),
                        rng.getrandbits(64), **blinds)


# How many chunks each worker may have queued at once, so memory stays flat however long the
# run, and no worker waits for its next chunk.
CHUNKS_IN_FLIGHT_PER_WORKER = 3


def run_stress(chunks: Iterable[Chunk], workers: int = 1,
               on_chunk: Callable[[Chunk, Counter], None] | None = None):
    """Plays every chunk, in workers processes, and returns the Counter of spots they all went
    through. Each chunk plays the same in any process, so the total is the same for any number
    of workers. on_chunk is called with each chunk and its Counter as it finishes, which with
    more than one worker isn't always in order. Raises StressFailure at the first chunk that
    fails, after stopping the rest."""
    seen = Counter()

    def done(chunk: Chunk, counts: Counter):
        seen.update(counts)
        if on_chunk:
            on_chunk(chunk, counts)

    with worker_pool(workers) as pool:
        if pool is None:
            for chunk in chunks:
                done(chunk, run_chunk(chunk))
            return seen
        chunks = iter(chunks)
        running = {pool.submit(run_chunk, chunk): chunk
                   for chunk in itertools.islice(chunks, CHUNKS_IN_FLIGHT_PER_WORKER * workers)}
        while running:
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in finished:
                chunk = running.pop(future)
                done(chunk, future.result())
                upcoming = next(chunks, None)
                if upcoming is not None:
                    running[pool.submit(run_chunk, upcoming)] = upcoming
    return seen
