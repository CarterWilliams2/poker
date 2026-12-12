"""The tuned hand strength bot with two betting habits borrowed from solver-trained poker AIs.

SharpAgent starts from TUNED_SETTINGS and changes only how it bets after the flop. Each change
has its own switch, and with both off it plays move for move like agents.BOTS["tuned"].
agents.BOTS["sharp"] turns both on, with SHARP_SETTINGS:

- geometric: a raise after the flop bets the same fraction of the pot on every street left,
  so the stacks go in by the river if it's called each time, rather than tuned's 1.75 times
  the pot at once. Solvers size strong hands this way to win the whole stack.
- river_value: heads-up on the river with nothing to call, it bets half the pot with a chance
  of winning of at least river_value, below the postflop_raise it needs to bet at all
  otherwise. These are the thin value bets Pluribus was known for.

Before the flop it plays exactly as tuned does. It only ever sees its own TableView, and like
every agent in this repo it keeps its random source as _rng and nothing else that changes as
it plays, so a saved match can rebuild it by name.
"""
import random
from game import Action, Street
from hand_strength_agent import TUNED_SETTINGS, HandStrengthAgent, equity
from table_view import TableView

# A thin value bet on the river is this fraction of the pot.
THIN_SIZE = 0.5

# How many betting rounds are left, this one included, for geometric sizing.
STREETS_LEFT = {Street.FLOP: 3, Street.TURN: 2, Street.RIVER: 1}

# What agents.BOTS["sharp"] plays with.
SHARP_SETTINGS = {"geometric": True, "river_value": 0.55}


class SharpAgent(HandStrengthAgent):
    """A HandStrengthAgent with TUNED_SETTINGS as its defaults, and the two switches the
    module's docstring describes, both off by default."""

    def __init__(self, rng: random.Random | None = None,
                 preflop_raise: int = TUNED_SETTINGS["preflop_raise"],
                 preflop_call: int = TUNED_SETTINGS["preflop_call"],
                 postflop_raise: float = TUNED_SETTINGS["postflop_raise"],
                 call_margin: float = TUNED_SETTINGS["call_margin"],
                 raise_size: float = TUNED_SETTINGS["raise_size"], raiser_floor: int = -1,
                 samples: int = 100, geometric: bool = False, river_value: float | None = None):
        super().__init__(rng, preflop_raise, preflop_call, postflop_raise, call_margin,
                         raise_size, raiser_floor, samples)
        self._geometric = geometric
        self._river_value = river_value

    def __call__(self, view: TableView):
        if view.street == Street.PREFLOP:
            return super().__call__(view)
        # As HandStrengthAgent does after the flop, drawing the same samples.
        legal = view.legal
        in_hand = {seat.name for seat in view.opponents if not seat.folded}
        raisers = {record.name for record in view.history if record.name in in_hand
                   and record.street == Street.PREFLOP and record.action == Action.RAISE}
        chance = equity(list(view.hand), list(view.community_cards), len(in_hand),
                        self._samples, self._rng, len(raisers), self._raiser_floor)
        should_raise = chance >= self._postflop_raise
        price = legal.to_call / (view.pot + legal.to_call)
        should_call = chance > price + self._call_margin
        if should_raise and legal.can_raise:
            return Action.RAISE, self._raise_to(view)
        if (self._river_value is not None and view.street == Street.RIVER and len(in_hand) == 1
                and not legal.can_call and legal.can_raise and chance >= self._river_value):
            thin = view.current_bet + round(THIN_SIZE * view.pot)
            return Action.RAISE, max(legal.min_raise_to, min(thin, legal.max_raise_to))
        if not legal.can_call:
            return Action.CHECK, 0
        if should_raise or should_call:
            return Action.CALL, 0
        return Action.FOLD, 0

    def _raise_to(self, view: TableView):
        if not self._geometric or view.street == Street.PREFLOP:
            return super()._raise_to(view)
        legal = view.legal
        return max(legal.min_raise_to, min(_geometric_to(view), legal.max_raise_to))


def _geometric_to(view: TableView):
    """The raise that bets the same fraction of the pot on every street left, this one
    included, so the stacks are all in by the river if it's called each time. With b the
    fraction, a pot p grows to p(1 + 2b) each street, so with s chips behind and n streets
    left, b = ((1 + 2s/p)^(1/n) - 1) / 2."""
    pot = view.pot + view.legal.to_call
    # The chips that can still go in past the current bet: the most any opponent still in has,
    # or this player's own after calling, whichever is fewer.
    theirs = max(seat.chips + seat.committed_this_round for seat in view.opponents
                 if not seat.folded) - view.current_bet
    behind = max(0, min(view.chips - view.legal.to_call, theirs))
    fraction = ((1 + 2 * behind / pot) ** (1 / STREETS_LEFT[view.street]) - 1) / 2
    return view.current_bet + round(fraction * pot)
