import random
import statistics
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable
from agent import Agent
from hand_strength_agent import HandStrengthAgent
from blinds import BlindSchedule
from simulation import CashSimulation, ChipRecord, worker_pool

# The name a trial gives to the head-to-head game between the challenger and the current best.
HEAD_TO_HEAD = "head-to-head"

@dataclass(frozen=True)
class Parameter:
    """One setting the tuner may change, by step at a time, staying between low and high."""
    name: str
    step: float
    low: float
    high: float

@dataclass(frozen=True)
class Trial:
    """One challenger tried against the current best settings. bb_per_100 and margin are the
    challenger's edge over the current best, averaged over every opponent, so a positive
    bb_per_100 means the challenger did better. by_opponent breaks the edge down by opponent."""
    round: int
    settings: dict
    bb_per_100: float
    margin: float
    by_opponent: dict[str, float] = field(default_factory=dict)

    @property
    def accepted(self):
        """Whether the challenger won by more than the margin of error."""
        return self.bb_per_100 - self.margin > 0

def make_strength_agent(settings: dict, rng: random.Random, samples: int = 100):
    """Builds a HandStrengthAgent from a settings dict, as a Tuner's make_agent. Pass
    functools.partial(make_strength_agent, samples=n) for other sample counts: unlike a lambda,
    that can be sent to worker processes."""
    return HandStrengthAgent(rng, samples=samples, **settings)

@dataclass(frozen=True)
class _Play:
    """One heads-up run of a trial: settings against opponent over duplicate deals, with the
    three seeds for the two agents' random sources and the deck."""
    make_agent: Callable[[dict, random.Random], Agent]
    settings: dict
    opponent: dict | Callable[[random.Random], Agent]
    seeds: tuple[float, float, float]
    deals: int
    starting_chips: int
    small_blind: int
    big_blind: int
    ante: int = 0
    big_blind_ante: bool = False

def _run_play(play: _Play):
    """Plays a _Play and returns what its settings won on each deal, in big blinds. Worker
    processes run this, and so does the Tuner itself with one worker, so both give the same."""
    seeds = play.seeds
    other = (play.make_agent(play.opponent, random.Random(seeds[1]))
             if isinstance(play.opponent, dict) else play.opponent(random.Random(seeds[1])))
    seats = [("Challenger", play.make_agent(play.settings, random.Random(seeds[0]))),
             ("Opponent", other)]
    schedule = BlindSchedule.fixed(play.small_blind, play.big_blind, play.ante,
                                   play.big_blind_ante)
    simulation = CashSimulation(seats, play.starting_chips, rng=random.Random(seeds[2]),
                                schedule=schedule)
    return simulation.run(play.deals).records["Challenger"].deals

class Tuner:
    """Improves an agent's settings by playing them against each other and against a pool of
    other agents.

    Each round, every parameter is nudged up and then down by its step, and the nudged agent is
    measured against the current best over duplicate deals: once heads-up against it, and once
    against each opponent in the pool, where both play the same deals and the edge is how many
    more chips the challenger won. A change is kept only when its edge, averaged over all of
    these, beats the 95% margin of error, so luck rarely moves the settings and settings that
    only beat copies of themselves don't get kept. Tuning stops when a round keeps nothing, or
    after the given number of rounds.

    make_agent builds an agent from a settings dict and its own random source. opponents maps
    each pool opponent's name to a function building it from its own random source.

    workers is how many processes play heads-up runs at once. With more than one, every trial
    left in a round starts at once, as if none will be kept, and those planned from settings a
    kept trial replaced are cancelled. Each run has its own seeds, drawn in the order one
    worker would draw them, so the results are exactly the same as with one worker, which
    plays every run in this process, one trial at a time. With more than one, make_agent and the
    opponents must be picklable: functions defined at the top of a module, functools.partial of
    one, or classes, but not lambdas or nested functions. Workers are started with spawn on
    every platform, as macOS does by default, and are kept for a whole tune or compare call,
    since each takes a moment to start.

    ante, if given, has every deal played with that ante, which the big blind posts for the
    table with big_blind_ante, and each player otherwise (see blinds).
    """

    def __init__(self, make_agent: Callable[[dict, random.Random], Agent],
                 parameters: list[Parameter], deals: int,
                 opponents: dict[str, Callable[[random.Random], Agent]] | None = None,
                 starting_chips: int = 100, small_blind: int = 1, big_blind: int = 2,
                 rng: random.Random | None = None, workers: int = 1, ante: int = 0,
                 big_blind_ante: bool = False):
        if workers < 1:
            raise ValueError(f"workers must be at least 1, got {workers}.")
        # Checked here rather than in the first deal, which may be in a worker.
        BlindSchedule.fixed(small_blind, big_blind, ante, big_blind_ante)
        self._ante = ante
        self._big_blind_ante = big_blind_ante
        self._make_agent = make_agent
        self._parameters = parameters
        self._deals = deals
        self._opponents = opponents or {}
        self._starting_chips = starting_chips
        self._small_blind = small_blind
        self._big_blind = big_blind
        self._rng = rng or random.Random()
        self._workers = workers
        self._pool: ProcessPoolExecutor | None = None

    @contextmanager
    def _workers_started(self):
        """Starts the worker processes for the length of a with block, unless there's only one
        worker. On Ctrl-C or an error they stop in seconds (see simulation.worker_pool)."""
        with worker_pool(self._workers) as pool:
            self._pool = pool
            try:
                yield
            finally:
                self._pool = None

    def tune(self, settings: dict, rounds: int, on_trial: Callable[[Trial], None] | None = None):
        """Returns the best settings found, starting from settings."""
        with self._workers_started():
            return self._tune(settings, rounds, on_trial)

    def _tune(self, settings: dict, rounds: int, on_trial: Callable[[Trial], None] | None):
        best = dict(settings)
        for number in range(1, rounds + 1):
            improved = False
            first = 0
            while first < len(self._parameters):
                kept = self._try_from(number, first, best, on_trial)
                if kept is None:
                    break
                index, best = kept
                improved = True
                first = index + 1
            if not improved:
                break
        return best

    def _challengers(self, first: int, best: dict):
        """The trials left in a round from parameter first on, if none of them is kept, as
        (parameter index, challenger settings): each parameter nudged up, then down."""
        for index in range(first, len(self._parameters)):
            parameter = self._parameters[index]
            for direction in (1, -1):
                value = best[parameter.name] + direction * parameter.step
                # Rounding keeps steps like 0.05 from drifting to 0.7999999.
                value = round(min(parameter.high, max(parameter.low, value)), 6)
                if value != best[parameter.name]:
                    yield index, {**best, parameter.name: value}

    def _try_from(self, number: int, first: int, best: dict,
                  on_trial: Callable[[Trial], None] | None):
        """Tries the round's challengers from parameter first on, in order, until one is kept,
        and returns its (parameter index, settings), or None when none is.

        A parameter's down step is only tried when its up step isn't kept, and a kept change
        moves straight on to the next parameter, so which trials come next depends on the ones
        before. With workers, every trial left in the round gets its seeds and starts at once,
        as if none will be kept, so the workers have more than one trial's runs to share.
        They're read in order, and when one is kept, the later ones are cancelled and the random
        source goes back to just after the kept trial's seeds, so the trials planned next get
        the same seeds they would one at a time."""
        challengers = self._challengers(first, best)
        planned = deque()

        def plan_next():
            upcoming = next(challengers, None)
            if upcoming is None:
                return False
            index, challenger = upcoming
            results = _Results(self._plays(challenger, best), self._pool)
            planned.append((index, challenger, results, self._rng.getstate()))
            return True

        while plan_next() and self._pool is not None:
            pass
        while planned:
            index, challenger, results, state_after = planned.popleft()
            trial = self._trial(number, challenger, results.get())
            if on_trial:
                on_trial(trial)
            if trial.accepted:
                for _, _, later, _ in planned:
                    later.cancel()
                self._rng.setstate(state_after)
                return index, trial.settings
            if self._pool is None:
                plan_next()
        return None

    def compare(self, number: int, challenger: dict, current: dict):
        """Measures challenger against current, heads-up and through the pool, and returns the
        challenger's result."""
        plays = self._plays(challenger, current)
        with self._workers_started():
            won = _Results(plays, self._pool).get()
        return self._trial(number, challenger, won)

    def _plays(self, challenger: dict, current: dict):
        """A trial's heads-up runs, drawing their seeds: challenger against current, then
        challenger and current against each pool opponent, on the same deals."""
        plays = [self._play(challenger, current, self._seeds())]
        for make_opponent in self._opponents.values():
            # Both sides play the same deals against the same opponent, so the cards cancel out.
            seeds = self._seeds()
            plays += [self._play(challenger, make_opponent, seeds),
                      self._play(current, make_opponent, seeds)]
        return plays

    def _trial(self, number: int, challenger: dict, won: list[list[float]]):
        """Scores a trial from what its runs won, in the order _plays lists them."""
        edges = {HEAD_TO_HEAD: won[0]}
        for index, name in enumerate(self._opponents):
            mine, theirs = won[1 + 2 * index], won[2 + 2 * index]
            edges[name] = [a - b for a, b in zip(mine, theirs)]
        # Each deal's edge is averaged over every opponent, so the margin counts them all.
        record = ChipRecord([statistics.fmean(deal) for deal in zip(*edges.values())])
        by_opponent = {name: ChipRecord(deals).bb_per_100 for name, deals in edges.items()}
        return Trial(number, challenger, record.bb_per_100, record.margin, by_opponent)

    def _seeds(self):
        return tuple(self._rng.random() for _ in range(3))

    def _play(self, settings: dict, opponent: dict | Callable[[random.Random], Agent],
              seeds: tuple[float, float, float]):
        """A heads-up run of settings against opponent, settings for another copy of the agent
        or a function building one."""
        return _Play(self._make_agent, settings, opponent, seeds, self._deals,
                     self._starting_chips, self._small_blind, self._big_blind, self._ante,
                     self._big_blind_ante)

class _Results:
    """What a trial's runs won, from worker processes when there's a pool, or played here when
    asked for when there isn't."""

    def __init__(self, plays: list[_Play], pool: ProcessPoolExecutor | None):
        self._plays = plays
        self._futures = [pool.submit(_run_play, play) for play in plays] if pool else []

    def get(self):
        if not self._futures:
            return [_run_play(play) for play in self._plays]
        return [future.result() for future in self._futures]

    def cancel(self):
        """Drops runs that haven't started. Runs already going finish, unread."""
        for future in self._futures:
            future.cancel()
