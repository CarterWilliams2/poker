import functools
import random
from dataclasses import dataclass, field
from typing import Callable
from agent import Agent
from aggressive_agent import AggressiveAgent
from calling_station_agent import CallingStationAgent
from hand_strength_agent import TIGHT_SETTINGS, TUNED_SETTINGS, HandStrengthAgent
from random_agent import RandomAgent
from sharp_agent import SHARP_SETTINGS, SharpAgent

@dataclass(frozen=True)
class Bot:
    """A bot that can be picked by name. build makes one from its own random source, and
    settings are what it passes to its agent's class beyond that class's defaults."""
    description: str
    build: Callable[[random.Random], Agent]
    settings: dict = field(default_factory=dict)

def _strength_bot(description: str, settings: dict):
    return Bot(description, functools.partial(HandStrengthAgent, **settings), dict(settings))

# Builders are top-level functions, classes or partials rather than lambdas, so they can be
# sent to worker processes, as Tuner does with its pool opponents.
def _calling_station(rng: random.Random):
    return CallingStationAgent()

def _aggressive(rng: random.Random):
    return AggressiveAgent()

# Every bot by name, in the order they're listed to people choosing one. New bots get added here.
# Each agent class keeps every argument it takes, other than rng, as an attribute of the same
# name with a leading underscore, which is how benchmarking.describe_bot reads its settings.
BOTS = {
    "random": Bot("Picks any legal move at random.", RandomAgent),
    "calling": Bot("Calls every bet and never raises or folds.", _calling_station),
    "aggressive": Bot("Raises the size of the pot whenever it can, and never folds.",
                      _aggressive),
    "strength": _strength_bot("Bets on how strong its hand is, with the default settings.", {}),
    "tuned": _strength_bot("Bets on how strong its hand is, with settings tuned against the "
                           "other bots.", TUNED_SETTINGS),
    "tight": _strength_bot("Plays only the strongest 11% of starting hands, and raises each one "
                           "before the flop.", TIGHT_SETTINGS),
    "sharp": Bot("Plays like tuned, but after the flop sizes its bets to get all in by the "
                 "river, and on the river bets half the pot into one player when it wins at "
                 "least 55% of the time.",
                 functools.partial(SharpAgent, **SHARP_SETTINGS), dict(SHARP_SETTINGS)),
}

# Each bot's build function by name, for code that only needs to make one.
AGENTS = {name: bot.build for name, bot in BOTS.items()}
