"""Blind levels and schedules: how big the blinds and antes are in each hand of a match.

A BlindLevel is the small blind, big blind and ante of one level. A BlindSchedule is the levels
a match goes through, hands_per_level hands each, staying on the last one once it gets there.
The level only changes between hands, never during one: hand h of a match, counting from 1, is
played at level (h - 1) // hands_per_level + 1, or at the last level if there are fewer.
Without a schedule, a match plays every hand at fixed blinds with no ante, which is a schedule
of one level.

Antes are dead money. They go into the pot without being anyone's bet, so nobody has to match
them, and the bet to call before the flop is still the big blind. There are two kinds:

- Each player's ante (big_blind_ante False): everyone dealt in puts in the ante before the
  blinds are posted, so a stack too short for both goes to the ante first. A player who can't
  cover the ante puts in all they have and is all in. An ante counts toward what its player put
  in this hand, so side pots are built the usual way: an all-in player wins at most what they
  put in from each other player, antes included.
- The big blind ante (big_blind_ante True): the big blind puts in one ante for the whole table,
  after the blind. That's "big blind first", as Poker TDA Recommended Procedure 11 has had it
  since 2024, so a big blind too short for both posts the blind and then the ante with what's
  left. The ante goes into the main pot, which everyone still in can win, and doesn't count
  toward what the big blind has to be matched for: the others only have to call the blind.
"""
from dataclasses import dataclass
from operator import index


def _integer(value, name):
    if not isinstance(value, bool):
        try:
            return index(value)
        except TypeError:
            pass
    raise ValueError(f"{name} must be an integer, got {value!r}.")


@dataclass(frozen=True)
class BlindLevel:
    """One level: the blinds, and the ante, which is 0 for none. The small blind is at least 1
    and no more than the big blind, as the betting rules need: with no blinds a hand could end
    with nothing in the pot, and a small blind over the big blind would leave it nothing legal
    to do. With big_blind_ante, the big blind posts the ante once for the whole table, instead
    of each player posting one, so it needs an ante: a level with none is the same whoever
    would post it, and only one way of writing it keeps levels that play the same equal.
    Raises ValueError for anything else."""
    small_blind: int
    big_blind: int
    ante: int = 0
    big_blind_ante: bool = False

    def __post_init__(self):
        for name in ("small_blind", "big_blind", "ante"):
            object.__setattr__(self, name, _integer(getattr(self, name), name))
        if not isinstance(self.big_blind_ante, bool):
            raise ValueError("big_blind_ante must be True or False.")
        if not 1 <= self.small_blind <= self.big_blind:
            raise ValueError(f"The small blind must be at least 1 and no more than the big "
                             f"blind, got {self.small_blind} and {self.big_blind}.")
        if self.ante < 0:
            raise ValueError(f"An ante can't be negative, got {self.ante}.")
        if self.big_blind_ante and self.ante == 0:
            raise ValueError("A big blind ante needs an ante above 0.")


@dataclass(frozen=True)
class BlindSchedule:
    """The levels a match plays, in order, each for hands_per_level hands. The last level lasts
    for the rest of the match. hands_per_level can be None only with a single level."""
    levels: tuple[BlindLevel, ...]
    hands_per_level: int | None = None

    def __post_init__(self):
        # A list of levels is fine too, but the schedule keeps a tuple, so it stays frozen.
        object.__setattr__(self, "levels", tuple(self.levels))
        if not self.levels:
            raise ValueError("A blind schedule needs at least one level.")
        if self.hands_per_level is None and len(self.levels) > 1:
            raise ValueError("A blind schedule with more than one level needs hands_per_level.")
        if self.hands_per_level is None:
            return
        object.__setattr__(self, "hands_per_level", _integer(self.hands_per_level, "hands_per_level"))
        if self.hands_per_level < 1:
            raise ValueError(f"hands_per_level must be at least 1, got {self.hands_per_level}.")

    @classmethod
    def fixed(cls, small_blind: int, big_blind: int, ante: int = 0,
              big_blind_ante: bool = False):
        """The same blinds and ante for every hand."""
        return cls((BlindLevel(small_blind, big_blind, ante, big_blind_ante),))

    def level(self, hand: int):
        """The level hand is played at, both counting from 1."""
        if self.hands_per_level is None:
            return 1
        return min((hand - 1) // self.hands_per_level, len(self.levels) - 1) + 1

    def stakes(self, hand: int):
        """The BlindLevel hand is played at, counting hands from 1."""
        return self.levels[self.level(hand) - 1]

    @property
    def is_fixed_blinds(self):
        """Whether every hand has the same blinds and no ante, as a match without a schedule
        plays."""
        return len(self.levels) == 1 and self.levels[0].ante == 0


def parse_levels(text: str, big_blind_ante: bool = False):
    """Blind levels written as small/big or small/big/ante, separated by commas, such as
    "1/2,2/4/1,3/6/2", as simulate.py takes them. With big_blind_ante, the big blind posts the
    ante of each level that has one. Returns a tuple of BlindLevels, or raises ValueError."""
    levels = []
    for part in text.split(","):
        numbers = part.strip().split("/")
        if len(numbers) not in (2, 3) or not all(number.isdigit() for number in numbers):
            raise ValueError(f"A blind level is small/big or small/big/ante in whole numbers, "
                             f"like 1/2 or 2/4/1, not {part.strip()!r}.")
        small, big, ante = [int(number) for number in numbers] + [0] * (3 - len(numbers))
        levels.append(BlindLevel(small, big, ante, big_blind_ante and ante > 0))
    return tuple(levels)


def blind_schedule(small_blind: int | None, big_blind: int | None,
                   schedule: BlindSchedule | None):
    """The schedule a match plays to, from the small_blind, big_blind and schedule that Match,
    Game and the simulations take: the schedule if there is one, or else fixed blinds, which
    must make a BlindLevel. With both, the schedule's first level must have those blinds.
    Raises ValueError otherwise, or if there are neither blinds nor a schedule."""
    if schedule is None:
        if small_blind is None or big_blind is None:
            raise ValueError("Give the small and big blinds, or a blind schedule.")
        return BlindSchedule.fixed(small_blind, big_blind)
    first = schedule.levels[0]
    if (small_blind, big_blind) not in ((None, None), (first.small_blind, first.big_blind)):
        raise ValueError(f"The blinds are {small_blind} and {big_blind}, but the schedule starts "
                         f"at {first.small_blind} and {first.big_blind}.")
    return schedule
