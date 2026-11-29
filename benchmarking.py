"""A fixed benchmark: the same seeded matchups score any bot the same way on every run.

The suite plays the bot against each registered opponent in turn, heads-up over duplicate
cash deals, then at one six-handed duplicate cash table. Every deal starts from fresh stacks, so
each matchup is measured in big blinds won per 100 hands (bb/100), with a 95% confidence
interval. The overall score is the mean of the matchups' bb/100, each weighing the same.

Every matchup has a fixed seed and deal count, and is played with CashSimulation's workers, so
the score is exactly the same whatever the number of workers, on any machine. The suite itself
is pinned by the tests: changing a matchup, a seed, a deal count or the stakes changes every
score, so it means bumping SUITE_VERSION, which is in every result, so scores from different
suites are never compared by mistake.
"""
import json
import math
import random
from dataclasses import dataclass, field
from typing import Callable
from agents import AGENTS
from simulation import Builder, CashSimulation

SUITE_VERSION = 1
# Every matchup's stakes: 100-chip stacks with blinds of 1 and 2, so 50 big blinds deep.
STARTING_CHIPS = 100
SMALL_BLIND = 1
BIG_BLIND = 2
# The bot's seat name in every matchup. Opponents sit under their AGENTS names.
BOT_SEAT = "Bot"


@dataclass(frozen=True)
class Matchup:
    """The bot against opponents, by AGENTS name, over deals duplicate cash deals, shuffled
    from seed. One opponent makes a heads-up matchup, and more make a table."""
    name: str
    opponents: tuple[str, ...]
    deals: int
    seed: int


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
    margin the half width of a 95% interval around it."""
    bot: str
    results: tuple[MatchupResult, ...]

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
            "suite": SUITE_VERSION, "bot": self.bot, "score": self.score, "margin": self.margin,
            "stakes": {"starting_chips": STARTING_CHIPS, "small_blind": SMALL_BLIND,
                       "big_blind": BIG_BLIND},
            "matchups": [{"name": r.matchup.name, "opponents": list(r.matchup.opponents),
                          "deals": r.matchup.deals, "seed": r.matchup.seed, "hands": r.hands,
                          "bb_per_100": r.bb_per_100, "margin": r.margin, "others": r.others}
                         for r in self.results],
        }, indent=2) + "\n"

    def report(self):
        """A short table of the matchups and the overall score, for people."""
        width = max(len("Overall score"), *(len(r.matchup.name) for r in self.results))
        lines = [f"Benchmark suite {SUITE_VERSION}: {self.bot}", "",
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
    for matchup in suite:
        unknown = [opponent for opponent in matchup.opponents if opponent not in AGENTS]
        if unknown:
            raise ValueError(f"{matchup.name} has opponents that aren't in AGENTS: "
                             f"{', '.join(unknown)}.")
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
    return BenchmarkResult(name, tuple(results))
