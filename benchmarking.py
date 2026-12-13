"""A fixed benchmark: the same seeded matchups score any bot the same way on every run.

The suite plays the bot against each registered opponent in turn, heads-up over duplicate
cash deals, then at one six-handed duplicate cash table. Every deal starts from fresh stacks, so
each matchup is measured in big blinds won per 100 hands (bb/100), with a 95% confidence
interval. The overall score is the mean of the matchups' bb/100, each weighing the same.

Every matchup has a fixed seed and deal count, and is played with CashSimulation's workers, so
the score is exactly the same whatever the number of workers, on any machine.

The suite is pinned by the tests, and SUITE_VERSION is in every result, so scores from different
suites are never compared by mistake. Changing anything that moves the scores means bumping
SUITE_VERSION: a matchup, a seed, a deal count or the stakes, and also how any opponent plays,
whether that's its settings in agents.py (such as TUNED_SETTINGS and TIGHT_SETTINGS), a default
in its agent's class (such as HandStrengthAgent's preflop_call) or its code. describe_bot puts
every opponent's agent and settings in the result, read from a built agent so that settings
passed any way are seen, and the tests pin both those and a short seeded game per opponent, so
such a change fails a test rather than quietly moving every score.
"""
import inspect
import json
import math
import os
import random
from dataclasses import dataclass, field
from typing import Callable
from agents import AGENTS, BOTS
from simulation import Builder, CashSimulation

# 1: the first suite. 2: the hand strength bots price calls on what calling can win, and split
# ties between every hand in them.
SUITE_VERSION = 2
# Every matchup's stakes: 100-chip stacks with blinds of 1 and 2, so 50 big blinds deep.
STARTING_CHIPS = 100
SMALL_BLIND = 1
BIG_BLIND = 2
# The bot's seat name in every matchup. Opponents sit under their AGENTS names.
BOT_SEAT = "Bot"


@dataclass(frozen=True)
class Matchup:
    """The bot against opponents, by AGENTS name, over deals duplicate cash deals, shuffled
    from seed. One opponent makes a heads-up matchup, and more make a table. opponents can be
    given as any sequence, and is kept as a tuple."""
    name: str
    opponents: tuple[str, ...]
    deals: int
    seed: int

    def __post_init__(self):
        object.__setattr__(self, "opponents", tuple(self.opponents))


# 150,000 hands in all: about 35 seconds at 8 workers, with an overall 95% margin of about 11
# bb/100 for the tuned bot. The names are spelled out, not taken from AGENTS, so registering a
# new bot doesn't quietly change the suite.
SUITE = (
    Matchup("heads-up vs random", ("random",), 10_000, 501),
    Matchup("heads-up vs calling", ("calling",), 10_000, 502),
    Matchup("heads-up vs aggressive", ("aggressive",), 10_000, 503),
    Matchup("heads-up vs strength", ("strength",), 10_000, 504),
    Matchup("heads-up vs tight", ("tight",), 10_000, 505),
    Matchup("heads-up vs tuned", ("tuned",), 10_000, 506),
    Matchup("six-handed table", ("random", "calling", "aggressive", "tight", "tuned"), 5_000, 507),
)


@dataclass(frozen=True)
class MatchupResult:
    """How the bot did in one matchup. others is every opponent's own bb/100 at the same
    table, by name, which is mostly of use at the six-handed table."""
    matchup: Matchup
    hands: int
    bb_per_100: float
    margin: float
    others: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class BenchmarkResult:
    """A bot's score over the whole suite: score is the mean of its matchups' bb/100, and
    margin the half width of a 95% interval around it. suite_version is SUITE_VERSION for the
    official suite, and None for any other, so their scores aren't mixed up."""
    bot: str
    results: tuple[MatchupResult, ...]
    suite_version: int | None = None

    @property
    def score(self):
        return sum(r.bb_per_100 for r in self.results) / len(self.results)

    @property
    def margin(self):
        """The matchups are independent, so their margins add in quadrature, then scale like
        the mean."""
        return math.sqrt(sum(r.margin ** 2 for r in self.results)) / len(self.results)

    def to_json(self):
        """The result as JSON, the same bytes for the same bot and suite whatever the number
        of workers, so files from different commits can be compared directly."""
        return json.dumps({
            "suite": self.suite_version, "bot": self.bot, "score": self.score,
            "margin": self.margin,
            "stakes": {"starting_chips": STARTING_CHIPS, "small_blind": SMALL_BLIND,
                       "big_blind": BIG_BLIND},
            "matchups": [{"name": r.matchup.name, "opponents": list(r.matchup.opponents),
                          "opponent_bots": {name: describe_bot(name) for name in r.matchup.opponents},
                          "deals": r.matchup.deals, "seed": r.matchup.seed, "hands": r.hands,
                          "bb_per_100": r.bb_per_100, "margin": r.margin, "others": r.others}
                         for r in self.results],
        }, indent=2) + "\n"

    def report(self):
        """A short table of the matchups and the overall score, for people."""
        width = max(len("Overall score"), *(len(r.matchup.name) for r in self.results))
        suite = f"suite {self.suite_version}" if self.suite_version else "custom suite"
        lines = [f"Benchmark {suite}: {self.bot}", "",
                 f"{'Matchup':<{width}}  {'Deals':>6}  {'Hands':>7}  {'bb/100':>8}  "
                 f"{'95% interval':>18}"]
        for r in self.results:
            lines.append(f"{r.matchup.name:<{width}}  {r.matchup.deals:>6}  {r.hands:>7}  "
                         f"{r.bb_per_100:>+8.1f}  {_interval(r.bb_per_100, r.margin):>18}")
        lines.append(f"{'Overall score':<{width}}  {'':>6}  {sum(r.hands for r in self.results):>7}  "
                     f"{self.score:>+8.1f}  {_interval(self.score, self.margin):>18}")
        return "\n".join(lines) + "\n"


def _interval(centre: float, margin: float):
    return f"{centre - margin:+.1f} to {centre + margin:+.1f}"


def run_benchmark(bot: Builder, name: str, workers: int = 1, suite: tuple[Matchup, ...] = SUITE,
                  on_matchup: Callable[[MatchupResult], None] | None = None):
    """Scores bot, a function building it from its own random source like the ones in
    agents.AGENTS, over every matchup in suite, and returns a BenchmarkResult named name.

    workers plays each matchup's deals in that many processes, which gives exactly the same
    result as one. With more than one, bot must be picklable: a function defined at the top of
    a module, a class or functools.partial of one, not a lambda. on_matchup is called with each
    matchup's result as it finishes, in suite order."""
    _check_suite(suite)
    results = []
    for matchup in suite:
        seats = [(BOT_SEAT, bot)] + [(opponent, AGENTS[opponent]) for opponent in matchup.opponents]
        played = CashSimulation(seats, STARTING_CHIPS, SMALL_BLIND, BIG_BLIND,
                                rng=random.Random(matchup.seed), workers=workers).run(matchup.deals)
        record = played.records[BOT_SEAT]
        others = {opponent: played.records[opponent].bb_per_100 for opponent in matchup.opponents}
        result = MatchupResult(matchup, played.hands, record.bb_per_100, record.margin, others)
        results.append(result)
        if on_matchup:
            on_matchup(result)
    return BenchmarkResult(name, tuple(results), SUITE_VERSION if suite == SUITE else None)


def _check_suite(suite: tuple[Matchup, ...]):
    """Refuses a suite that couldn't be scored, before any of it is played."""
    if not suite:
        raise ValueError("A benchmark suite needs at least one matchup.")
    for matchup in suite:
        unknown = [opponent for opponent in matchup.opponents if opponent not in AGENTS]
        if unknown:
            raise ValueError(f"{matchup.name} has opponents that aren't in AGENTS: "
                             f"{', '.join(unknown)}.")
        if not 1 <= len(matchup.opponents) <= 7:
            raise ValueError(f"{matchup.name} needs 1 to 7 opponents, got "
                             f"{len(matchup.opponents)}.")
        # Every seat at a table needs a different name, and opponents sit under theirs.
        seats = (BOT_SEAT,) + matchup.opponents
        repeated = sorted({name for name in seats if seats.count(name) > 1})
        if repeated:
            raise ValueError(f"{matchup.name} seats {', '.join(repeated)} more than once, but "
                             f"every seat needs a different name.")
        # With one deal there's no spread to measure, so no interval.
        if matchup.deals < 2:
            raise ValueError(f"{matchup.name} needs at least 2 deals, got {matchup.deals}.")
        # The result describes every opponent, so one that can't be described, or whose
        # settings JSON can't save, is refused now, with describe_bot's TypeError, rather than
        # once the whole suite has been played.
        for opponent in matchup.opponents:
            describe_bot(opponent)


def describe_bot(name: str):
    """What a registered bot plays with: its agent's class and every setting it's built with,
    defaults included, as {"agent": ..., "settings": {...}}, settings in the order the class
    takes them.

    The settings are read from a freshly built agent rather than from how the bot is built, so
    none are missed however the builder passes them: as keywords or positional arguments to a
    functools.partial, or inside a function. That relies on every agent keeping each argument
    its class takes, other than rng, as an attribute of the same name with a leading
    underscore, as HandStrengthAgent keeps preflop_call as _preflop_call. An agent that
    doesn't is refused with a TypeError rather than described without that setting, and so is
    a setting JSON can't save, since the description goes into results that are saved."""
    agent = BOTS[name].build(random.Random(0))
    kind = type(agent)
    settings = {}
    for parameter in inspect.signature(kind).parameters:
        if parameter == "rng":
            continue
        if not hasattr(agent, f"_{parameter}"):
            raise TypeError(f"Can't describe {name}: its {kind.__name__} takes {parameter} but "
                            f"doesn't keep it as _{parameter}.")
        value = getattr(agent, f"_{parameter}")
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise TypeError(f"Can't describe {name}: its {parameter}, {value!r}, isn't something "
                            f"JSON can save.") from error
        settings[parameter] = value
    return {"agent": kind.__name__, "settings": settings}


def json_path_problem(path: str):
    """Why a result couldn't be saved to path, or None if it can. benchmark.py asks before
    playing, so a bad --json path doesn't throw a whole run away at the end."""
    # A link is written through, to the file it links to, which needn't exist yet but needs a
    # folder that does.
    target = os.path.realpath(path) if os.path.islink(path) else path
    folder = os.path.dirname(os.path.abspath(target))
    if os.path.isdir(target):
        return f"{path} is a folder"
    if not os.path.isdir(folder):
        return f"there's no folder {folder}"
    if os.path.exists(target):
        # Writing over a file only needs write permission on the file, whatever its folder's.
        return None if os.access(path, os.W_OK) else f"{path} can't be written to"
    # Making a file needs write permission on its folder, and search (execute) permission too.
    if not os.access(folder, os.W_OK | os.X_OK):
        return f"{folder} can't be written to"
    return None
