import itertools
import math
import multiprocessing
from collections import deque
import operator
import pickle
import random
import statistics
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator
from agent import Agent
from blinds import BlindSchedule, blind_schedule
from hand_history import HandHistoryWriter
from match import Match

# A function building an agent from its own random source, like the ones in agents.AGENTS.
Builder = Callable[[random.Random], Agent]

@contextmanager
def worker_pool(workers: int):
    """A pool of worker processes for the length of a with block, or None for one worker,
    which means playing in this process. Workers are started with spawn on every platform, as
    macOS does by default. On Ctrl-C or any error, the work still queued is dropped before
    waiting for what's running, then the error carries on, so it stops in seconds."""
    if workers == 1:
        yield None
        return
    pool = ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))
    try:
        yield pool
    except BaseException:
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    else:
        pool.shutdown(wait=True)

def _run_count(value: int, name: str) -> int:
    """Check before drawing a seating or deal seed, in either execution mode."""
    if isinstance(value, bool):
        raise TypeError(f"{name} must be an integer, got {value}.")
    count = operator.index(value)
    if count < 0:
        raise ValueError(f"{name} cannot be negative, got {count}.")
    return count


def _check_chips(starting_chips: int):
    """Refuses stacks a game can't start with, which would leave nobody to place."""
    if starting_chips < 1:
        raise ValueError(f"starting_chips must be at least 1, got {starting_chips}.")

# How the seats are ordered from one game or deal to the next. "rotate" keeps the seats in the
# order given, moving everyone one seat round each time, so each player always has the same
# neighbours. "mixed" shuffles the order for every round of len(seats) games or deals, then
# rotates it through that round, so every player still sits in every seat equally often, and
# over many rounds sits next to everyone, on either side, equally often too.
SEATINGS = ("rotate", "mixed")

def _check_seating(seating: str):
    if seating not in SEATINGS:
        raise ValueError(f"seating must be one of {', '.join(SEATINGS)}, got {seating!r}.")

def _order_rng(seating: str, rng: random.Random):
    """The random source for mixed seating, drawn from rng, or None for rotate, which draws
    nothing so rng goes on exactly as it always has."""
    return random.Random(rng.getrandbits(64)) if seating == "mixed" else None

def _seatings(count: int, order_rng: random.Random | None) -> Iterator[tuple[int, ...]]:
    """Every game's or hand's seating in turn, without end, as indexes into the seats in seat
    order. They go in rounds of count, each round taking one order and rotating it a seat
    further each time: the seats' own order without order_rng, as it always has been, or a
    random one from it."""
    while True:
        order = list(range(count)) if order_rng is None else order_rng.sample(range(count), count)
        for shift in range(count):
            yield tuple(order[shift:] + order[:shift])

def _seated(seats: list, seating: tuple[int, ...]):
    return [seats[index] for index in seating]

def _check_workers(workers: int | None, seats: list[tuple[str, Builder]]):
    """With workers, checks every seat holds a builder, and that the builders can be sent to
    worker processes when there's more than one."""
    if workers is None:
        return
    if workers < 1:
        raise ValueError(f"workers must be at least 1, got {workers}.")
    for name, build in seats:
        try:
            agent = build(random.Random(0))
        except Exception as error:
            raise TypeError(f"With workers, each seat needs a function building its agent from a "
                            f"random.Random, like agents.AGENTS['random'], but {name}'s failed "
                            f"or was an agent.") from error
        if not callable(agent):
            raise TypeError(f"With workers, {name}'s builder returned {agent!r}, not an agent.")
    if workers > 1:
        try:
            pickle.dumps(seats)
        except Exception as error:
            raise TypeError("With more than one worker, seat builders must be picklable: functions "
                            "defined at the top of a module, classes or functools.partial of one, "
                            "not lambdas or nested functions.") from error

# The most games or deals a worker is sent at once. A game is often hundreds of hands, so it's
# worth sending alone. A deal is a hand from each seat, so deals go in twenties: big enough that
# sending them costs little, and small enough that Ctrl-C waits a fraction of a second.
GAMES_A_JOB = 1
DEALS_A_JOB = 20

def _built(seats: list[tuple[str, Builder]], seed: int):
    """Every seat's agent for one game or deal, built from that unit's seed in seat order,
    and the deck's random source."""
    rng = random.Random(seed)
    agents = [(name, build(random.Random(rng.getrandbits(64)))) for name, build in seats]
    return agents, random.Random(rng.getrandbits(64))

def _jobs(rng: random.Random, units: int, workers: int, most: int, repeats: int = 1):
    """Draw one job of seeds at a time, repeating a seed for each duplicate tournament
    in a round. Keep the seed stream independent of job boundaries and worker count.
    With one worker report progress after each unit. Otherwise aim for eight jobs per
    worker, capped to keep cancellation responsive."""
    size = 1 if workers == 1 else min(most, max(1, math.ceil(units / (8 * workers))))
    seeds = (seed for _ in range(units // repeats)
             for seed in itertools.repeat(rng.getrandbits(64), repeats))
    for first in range(0, units, size):
        yield tuple(itertools.islice(seeds, size))


# How many jobs each worker may have sent but not yet read back: enough that no worker waits
# for its next job, and few enough that memory stays flat however long the run.
JOBS_IN_FLIGHT_PER_WORKER = 3

def _in_order(pool: ProcessPoolExecutor | None, workers: int, play: Callable,
              jobs: Iterable) -> Iterator:
    """Each job's result in job order, played by the pool, or here one job at a time.

    With a pool, at most JOBS_IN_FLIGHT_PER_WORKER jobs a worker are sent ahead. Another is
    sent each time one is read, and a job is let go of once read, so a long run with a history
    never holds more than a few jobs' events, and fast workers can't run far ahead."""
    if pool is None:
        for job in jobs:
            yield play(job)
        return
    jobs = iter(jobs)
    in_flight = deque(pool.submit(play, job)
                      for job in itertools.islice(jobs, JOBS_IN_FLIGHT_PER_WORKER * workers))
    while in_flight:
        result = in_flight.popleft().result()
        upcoming = next(jobs, None)
        if upcoming is not None:
            in_flight.append(pool.submit(play, upcoming))
        yield result

def _replay(history: HandHistoryWriter | None, events: list | None):
    if history is not None:
        for event in events:
            history(event)

@dataclass
class AgentRecord:
    """How one agent did across every game it played."""
    wins: int = 0
    # Each game's place, from 1. Players still in and tied on chips share the places they
    # cover, so a place can be a half, such as 1.5 for two tied for first.
    places: list[float] = field(default_factory=list)

    @property
    def games(self):
        return len(self.places)

    @property
    def win_rate(self):
        return self.wins / self.games if self.games else 0.0

    @property
    def average_place(self):
        return sum(self.places) / self.games if self.games else 0.0

@dataclass
class SimulationResults:
    records: dict[str, AgentRecord]
    games: int = 0
    # Games stopped by max_hands with two or more players tied for the chip lead, so nobody won.
    draws: int = 0
    hands: int = 0

    def ranked(self):
        """(name, record) pairs from most wins to fewest, then by best average place."""
        return sorted(self.records.items(), key=lambda item: (-item[1].wins, item[1].average_place))

class Simulation:
    """Plays many matches between the same agents and counts how often each one wins.

    The seating order rotates every game so no agent always starts on the button. A game
    stopped by max_hands is won by the chip leader, or is a draw if the lead is tied. rng
    shuffles every deck; pass a seeded one for repeatable results.

    seating is one of SEATINGS. With the default, "rotate", each agent always has the same
    neighbours, so an agent sitting after a wild one gains or loses from that alone. "mixed"
    changes the order every round of len(seats) games, which takes that out over many rounds.

    With duplicate, each round rotates every agent through every seat using the same shuffle
    seed for each game. Each seat gets the same opening cards. Later hands can differ as
    players go out. The number of games must be a whole number of rounds.

    history, if given, saves every game to it: a match line, its hands, and a match_over line,
    one game after another in the order they're played (see hand_history). With duplicate, the
    match line's info is {"deal": n}, numbering the rounds, so a round's games can be matched up.

    workers plays games in that many processes. By default, None, the agents and the deck's
    random source carry on from one game to the next, as they always have. Given a number,
    seats hold builders instead of agents, like agents.AGENTS["random"], and every game gets
    its own seed from rng, which builds that game's agents and deck. Games are then independent,
    so any number of workers gives exactly the same results and history, but not the same as
    workers=None with the same seed. workers=1 plays that way in this process. on_game is still
    called in game order, but with None for the match, which was played elsewhere.
    Seeds are drawn as jobs are sent. Keep rng private to the simulation during a run,
    including in progress callbacks.

    schedule, if given, raises the blinds and antes in every game as Match's does, each game
    starting again from its first level, with small_blind and big_blind left out or its first
    level's.
    """

    def __init__(self, seats: list[tuple[str, Agent]] | list[tuple[str, Builder]],
                 starting_chips: int, small_blind: int | None = None,
                 big_blind: int | None = None, max_hands: int | None = None,
                 rng: random.Random | None = None, history: HandHistoryWriter | None = None,
                 workers: int | None = None, schedule: BlindSchedule | None = None,
                 seating: str = "rotate", duplicate: bool = False):
        schedule = blind_schedule(small_blind, big_blind, schedule)
        _check_chips(starting_chips)
        if max_hands is not None and max_hands < 1:
            raise ValueError(f"max_hands must be at least 1, got {max_hands}.")
        _check_seating(seating)
        # Building one match up front checks the seats the same way every game will.
        Match(seats, starting_chips, schedule=schedule)
        _check_workers(workers, seats)
        self._workers = workers
        self._seats = seats
        self._starting_chips = starting_chips
        self._schedule = schedule
        self._max_hands = max_hands
        self._rng = rng or random.Random()
        self._history = history
        self._seating = seating
        self._duplicate = duplicate

    def run(self, games: int, on_game: Callable[[int, Match | None], None] | None = None):
        games = _run_count(games, "games")
        count = len(self._seats)
        if self._duplicate and games % count:
            raise ValueError(f"With duplicate, games are played in rounds of {count}, one from "
                             f"every seat, so {games} games won't do.")
        results = SimulationResults({name: AgentRecord() for name, _ in self._seats})
        if self._workers is not None:
            return self._run_independent(games, on_game, results)
        seatings = _seatings(count, _order_rng(self._seating, self._rng))
        for number in range(games):
            seats = _seated(self._seats, next(seatings))
            if self._duplicate and number % count == 0:
                # Every game of the round shuffles with the same seed, so starts with the same cards.
                round_seed = self._rng.getrandbits(64)
            deck = random.Random(round_seed) if self._duplicate else self._rng
            if self._history is not None:
                self._history.start_match([name for name, _ in seats], self._starting_chips,
                                          None, None, self._max_hands,
                                          info=self._info(number), schedule=self._schedule)
            match = Match(seats, self._starting_chips, rng=deck, on_event=self._history,
                          schedule=self._schedule)
            standings = match.run(self._max_hands)
            _add_game(results, [(p.name, p.chips) for p in standings], match.hands_played)
            if on_game:
                on_game(number + 1, match)
        return results

    def _info(self, number: int):
        """The match line's info for game number, counted from 0."""
        return {"deal": number // len(self._seats) + 1} if self._duplicate else None

    def _run_independent(self, games: int, on_game: Callable[[int, None], None] | None,
                         results: SimulationResults):
        count = len(self._seats)
        # Draw the seating seed before the game seeds so extending a run keeps its prefix.
        seatings = _seatings(count, _order_rng(self._seating, self._rng))
        batches = _jobs(self._rng, games, self._workers, GAMES_A_JOB,
                        count if self._duplicate else 1)
        # Made as they're sent, so the seatings are never all held at once.
        jobs = (_Games(self._seats, self._starting_chips, self._schedule, self._max_hands,
                       tuple(itertools.islice(seatings, len(job_seeds))), job_seeds,
                       self._history is not None)
                for job_seeds in batches)
        number = 0
        with worker_pool(self._workers) as pool:
            for played in _in_order(pool, self._workers, _play_games, jobs):
                for names, standings, hands, events in played:
                    if self._history is not None:
                        self._history.start_match(names, self._starting_chips, None, None,
                                                  self._max_hands, info=self._info(number),
                                                  schedule=self._schedule)
                    number += 1
                    _replay(self._history, events)
                    _add_game(results, standings, hands)
                    if on_game:
                        on_game(number, None)
        return results

def _add_game(results: SimulationResults, standings: list[tuple[str, int]], hands: int):
    """Counts one game, from its standings as (name, chips) pairs, first to last. Players
    still in with the same chips, as when max_hands stops a game, share the places they
    cover, so two tied for first each get 1.5."""
    results.games += 1
    results.hands += hands
    place = 1
    for chips, tied in itertools.groupby(standings, key=lambda standing: standing[1]):
        tied = list(tied)
        # Busted players are placed by when and with what they went out, not their 0 chips.
        shares = len(tied) > 1 and chips > 0
        for offset, (name, _) in enumerate(tied):
            results.records[name].places.append(place + (len(tied) - 1) / 2 if shares
                                                else place + offset)
        place += len(tied)
    if len(standings) > 1 and standings[0][1] == standings[1][1]:
        results.draws += 1
    else:
        results.records[standings[0][0]].wins += 1

@dataclass(frozen=True)
class _Games:
    """A run of independent games for a worker, one seating and one seed each."""
    seats: list[tuple[str, Builder]]
    starting_chips: int
    schedule: BlindSchedule
    max_hands: int | None
    seatings: tuple[tuple[int, ...], ...]
    seeds: tuple[int, ...]
    record: bool

def _play_games(job: _Games):
    """Plays a _Games and returns each game's seating, standings as (name, chips), hands
    played, and events if they're being recorded. Workers run this, and so does Simulation
    itself with one worker, so both give the same."""
    played = []
    for seating, seed in zip(job.seatings, job.seeds):
        agents, deck = _built(job.seats, seed)
        seats = _seated(agents, seating)
        events = [] if job.record else None
        match = Match(seats, job.starting_chips, rng=deck,
                      on_event=events.append if job.record else None, schedule=job.schedule)
        standings = match.run(job.max_hands)
        played.append(([name for name, _ in seats], [(p.name, p.chips) for p in standings],
                       match.hands_played, events))
    return played

@dataclass
class ChipRecord:
    """How many big blinds one agent won, one entry per deal. With duplicate deals, an entry is
    the average over every seat the agent played that deal from."""
    deals: list[float] = field(default_factory=list)

    @property
    def bb_per_100(self):
        """Big blinds won per 100 hands."""
        return 100 * statistics.fmean(self.deals) if self.deals else 0.0

    @property
    def margin(self):
        """Half the width of a 95% confidence interval around bb_per_100. Infinite with fewer
        than two deals, since there's nothing to measure the spread with."""
        if len(self.deals) < 2:
            return math.inf
        return 100 * 1.96 * statistics.stdev(self.deals) / math.sqrt(len(self.deals))

@dataclass
class CashResults:
    records: dict[str, ChipRecord]
    hands: int = 0

    def ranked(self):
        """(name, record) pairs from the most big blinds won to the fewest."""
        return sorted(self.records.items(), key=lambda item: -item[1].bb_per_100)

class CashSimulation:
    """Measures agents by the chips they win, like a cash game: every hand starts with fresh
    stacks of starting_chips, so a lucky early hand can't carry the rest.

    With duplicate on, each deal is replayed once per seat, rotating the agents so every agent
    gets every seat's cards and position. Good and bad cards then cancel out, and what's left
    is mostly skill. Without it, each deal is played once and the seating rotates between deals.

    seating is one of SEATINGS, as for Simulation. Replaying a deal from every seat keeps the
    agents in the same order, so with the default, "rotate", each agent always has the same
    neighbours, and one sitting after a wild agent gains or loses from that alone. "mixed" gives
    every deal its own order, which takes that out over many deals; without duplicate it changes
    the order every round of len(seats) deals instead.

    history, if given, saves every hand to it as a match of its own: a match line with info
    {"deal": n}, so the replays of one deal can be matched up, then a hand line and a busted
    line for anyone who lost their stack. There's no match_over line, since the match is only
    played for one hand (see hand_history).

    workers plays deals in that many processes, the same way as Simulation's workers: by
    default the agents carry on from one deal to the next, and given a number, seats hold
    builders and each deal gets its own seed for its agents and deck. One deal's replays share
    its agents and cards. Any number of workers gives exactly the same results and history.
    As in Simulation, keep rng private to the run while jobs are being sent.

    schedule, if given, sets the blinds and ante instead of small_blind and big_blind, which
    can then be left out. Every hand is the first of its own match, so the schedule can only
    have one level: it's for playing with antes. Chips won are still counted in big blinds.
    """

    def __init__(self, seats: list[tuple[str, Agent]] | list[tuple[str, Builder]],
                 starting_chips: int, small_blind: int | None = None,
                 big_blind: int | None = None, duplicate: bool = True,
                 rng: random.Random | None = None, history: HandHistoryWriter | None = None,
                 workers: int | None = None, schedule: BlindSchedule | None = None,
                 seating: str = "rotate"):
        schedule = blind_schedule(small_blind, big_blind, schedule)
        if len(schedule.levels) > 1:
            raise ValueError("Each hand of a CashSimulation is a match of its own, played at the "
                             "first level, so its schedule can only have one.")
        _check_chips(starting_chips)
        _check_seating(seating)
        # Checks the seats the same way every hand will.
        Match(seats, starting_chips, schedule=schedule)
        _check_workers(workers, seats)
        self._workers = workers
        self._seats = seats
        self._starting_chips = starting_chips
        self._schedule = schedule
        self._big_blind = schedule.levels[0].big_blind
        self._duplicate = duplicate
        self._rng = rng or random.Random()
        self._history = history
        self._seating = seating

    def _deal_seatings(self) -> Iterator[tuple[tuple[int, ...], ...]]:
        """Each deal's seatings in turn, without end: one for every seat with duplicate,
        otherwise one. Mixed seating draws its random source from rng now, not when the
        first deal's seatings are taken."""
        count = len(self._seats)
        hands = count if self._duplicate else 1
        seatings = _seatings(count, _order_rng(self._seating, self._rng))
        return (tuple(itertools.islice(seatings, hands)) for _ in itertools.count())

    def run(self, deals: int, on_deal: Callable[[int], None] | None = None):
        deals = _run_count(deals, "deals")
        results = CashResults({name: ChipRecord() for name, _ in self._seats})
        if self._workers is not None:
            return self._run_independent(deals, on_deal, results)
        deal_seatings = self._deal_seatings()
        for number in range(deals):
            # Every replay of a deal shuffles with the same seed, so starts with the same cards.
            seed = self._rng.getrandbits(64)
            seatings = next(deal_seatings)
            won = {name: 0 for name, _ in self._seats}
            for seating in seatings:
                seats = _seated(self._seats, seating)
                if self._history is not None:
                    self._history.start_match([name for name, _ in seats], self._starting_chips,
                                              None, None, max_hands=1, info={"deal": number + 1},
                                              schedule=self._schedule)
                match = Match(seats, self._starting_chips, rng=random.Random(seed),
                              on_event=self._history, schedule=self._schedule)
                match.play_hand()
                results.hands += 1
                for player in match.players:
                    won[player.name] += player.chips - self._starting_chips
            for name, chips in won.items():
                results.records[name].deals.append(chips / self._big_blind / len(seatings))
            if on_deal:
                on_deal(number + 1)
        return results

    def _run_independent(self, deals: int, on_deal: Callable[[int], None] | None,
                         results: CashResults):
        # As for tournaments, seating must be independent of the number of deals.
        deal_seatings = self._deal_seatings()
        # Made as they're sent, so the seatings are never all held at once.
        jobs = (_Deals(self._seats, self._starting_chips, self._schedule,
                       tuple(itertools.islice(deal_seatings, len(job_seeds))), job_seeds,
                       self._history is not None)
                for job_seeds in _jobs(self._rng, deals, self._workers, DEALS_A_JOB))
        number = 0
        with worker_pool(self._workers) as pool:
            for played in _in_order(pool, self._workers, _play_deals, jobs):
                for won, matches in played:
                    number += 1
                    for names, events in matches:
                        if self._history is not None:
                            self._history.start_match(names, self._starting_chips, None, None,
                                                      max_hands=1, info={"deal": number},
                                                      schedule=self._schedule)
                        _replay(self._history, events)
                    results.hands += len(matches)
                    for name, chips in won.items():
                        results.records[name].deals.append(chips / self._big_blind / len(matches))
                    if on_deal:
                        on_deal(number)
        return results

@dataclass(frozen=True)
class _Deals:
    """A run of independent deals for a worker, each with its hands' seatings and a seed."""
    seats: list[tuple[str, Builder]]
    starting_chips: int
    schedule: BlindSchedule
    seatings: tuple[tuple[tuple[int, ...], ...], ...]
    seeds: tuple[int, ...]
    record: bool

def _play_deals(job: _Deals):
    """Plays a _Deals and returns each deal's chips won by name, and each of its hands' seating
    and events if they're being recorded. Workers run this, and so does CashSimulation itself
    with one worker, so both give the same."""
    played = []
    for seatings, seed in zip(job.seatings, job.seeds):
        agents, deck = _built(job.seats, seed)
        # Every replay of a deal shuffles with the same seed, so starts with the same cards.
        deck_seed = deck.getrandbits(64)
        won = {name: 0 for name, _ in job.seats}
        matches = []
        for seating in seatings:
            seats = _seated(agents, seating)
            events = [] if job.record else None
            match = Match(seats, job.starting_chips, rng=random.Random(deck_seed),
                          on_event=events.append if job.record else None,
                          schedule=job.schedule)
            match.play_hand()
            for player in match.players:
                won[player.name] += player.chips - job.starting_chips
            matches.append(([name for name, _ in seats], events))
        played.append((won, matches))
    return played
