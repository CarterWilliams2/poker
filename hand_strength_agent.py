import functools
import itertools
import math
import random
from typing import NamedTuple
from card import Card
from game import Action, Street
from hand_evaluator import CODE_SUITS, VALUE_RANKS, card_code, score_codes
from table_view import TableView

_VALUES = list(VALUE_RANKS)

# Found by tune.py against itself and a random, calling and aggressive agent
# (python3 tune.py --rounds 8 --deals 2000 --seed 1). Over 10,000 fresh duplicate deals they
# beat the defaults by 275.6 +/- 12.9 big blinds per 100 hands across that pool, and by 38.3
# heads-up.
# The benchmark suite plays against this bot, so changing these, or a default below, means
# bumping benchmarking.SUITE_VERSION.
TUNED_SETTINGS = {"preflop_raise": 10, "preflop_call": 3, "postflop_raise": 0.65,
                  "call_margin": 0.05, "raise_size": 1.75}

# A tight opponent: raises the top 11% of starting hands (a Chen score of 8 or more) and folds
# everything else before the flop, so its raises really do mean a strong hand.
# Also in the benchmark suite, so changing these means bumping benchmarking.SUITE_VERSION.
TIGHT_SETTINGS = {"preflop_raise": 8, "preflop_call": 8}

def chen_score(hand: list[Card]):
    """Rates two starting cards with the Chen formula, from -1 (7-2 offsuit) to 20 (aces)."""
    high, low = sorted((VALUE_RANKS[card.value] for card in hand), reverse=True)
    points = {14: 10, 13: 8, 12: 7, 11: 6}.get(high, high / 2)
    if high == low:
        return max(5, math.ceil(points * 2))
    if hand[0].suit == hand[1].suit:
        points += 2
    gap = high - low - 1
    points -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
    if gap <= 1 and high < 12:
        points += 1
    return math.ceil(points)

# Tries at dealing a raiser a hand from its range that doesn't clash with cards already dealt,
# before giving up and dealing it random cards.
RANGE_TRIES = 20

class Equity(NamedTuple):
    """How a hand does at showdown, as equity_parts estimates it: win, the share of samples it
    wins outright, tie, the share it ties for the best hand, and share, the share of the pot
    it can expect, which is what equity returns."""
    win: float
    tie: float
    share: float


def equity(hand: list[Card], board: list[Card], opponents: int, samples: int,
           rng: random.Random, raisers: int = 0, raiser_floor: int = -1):
    """Estimates the share of the pot this hand can expect at showdown, against opponents
    holding random cards.

    Each sample deals the opponents' cards and the rest of the board, so draws count for the
    times they hit. A win counts as 1, and a tie between k hands as 1/k, the share of the pot
    each gets. raisers of the opponents are dealt only starting hands with a Chen score of at
    least raiser_floor, since they raised before the flop. A floor of -1 lets them hold
    anything.
    """
    return equity_parts(hand, board, opponents, samples, rng, raisers, raiser_floor).share


def equity_parts(hand: list[Card], board: list[Card], opponents: int, samples: int,
                 rng: random.Random, raisers: int = 0, raiser_floor: int = -1):
    """equity's estimate as an Equity, with how often the hand wins outright and ties too,
    from the same samples, so the same rng gives the same share."""
    # Cards are numbered by card_code and scored by score_codes, which is much faster than
    # Card objects and evaluate. The unseen cards stay in a fresh deck's order, so every draw
    # from rng picks the same cards it did when this worked on Card objects.
    mine = [card_code(card) for card in hand]
    known = [card_code(card) for card in board]
    seen = set(mine + known)
    unseen = [code for code in range(52) if code not in seen]
    to_come = 5 - len(board)
    in_range = []
    if raisers and raiser_floor > -1:
        in_range = [pair for pair in _pairs_from(raiser_floor)
                    if pair[0] not in seen and pair[1] not in seen]
    count = 2 * opponents + to_come
    # With the whole board out, this hand's score is the same in every sample.
    fixed = score_codes(mine + known) if not to_come else None
    wins = ties = 0
    total = 0.0
    for _ in range(samples):
        if in_range:
            dealt = _deal_with_ranges(unseen, in_range, raisers, count, rng)
        else:
            dealt = rng.sample(unseen, count)
        final_board = known + dealt[:to_come]
        score = fixed if fixed is not None else score_codes(mine + final_board)
        theirs = [score_codes(dealt[i:i + 2] + final_board) for i in range(to_come, count, 2)]
        best = max(theirs)
        if score > best:
            wins += 1
            total += 1.0
        elif score == best:
            ties += 1
            total += 1.0 / (1 + theirs.count(best))
    return Equity(wins / samples, ties / samples, total / samples)


def call_price(view: TableView):
    """The share of what a call can win that it puts at risk: view.to_call_matched over
    view.winnable, or to_call over the pot after calling for a view without either of them.
    Calling pays when the hand's equity beats it."""
    to_call = view.legal.to_call
    if view.winnable is None or view.to_call_matched is None:
        return to_call / (view.pot + to_call)
    return view.to_call_matched / view.winnable

# Every starting hand as a pair of card codes, in itertools.combinations order over a fresh
# deck, with its Chen score.
_ALL_PAIRS = [(pair, chen_score([Card(_VALUES[a >> 2], CODE_SUITS[a & 3]) for a in pair]))
              for pair in itertools.combinations(range(52), 2)]

@functools.cache
def _pairs_from(floor: int):
    """The starting hands with a Chen score of at least floor, in the order above."""
    return [pair for pair, score in _ALL_PAIRS if score >= floor]

def _deal_with_ranges(unseen: list[int], in_range: list[tuple[int, int]], raisers: int,
                      count: int, rng: random.Random):
    """Deals count cards like rng.sample would, laid out as the rest of the board followed by
    two cards per opponent, but with the last raisers pairs drawn from in_range."""
    taken: list[int] = []
    for _ in range(raisers):
        for _ in range(RANGE_TRIES):
            pair = rng.choice(in_range)
            if pair[0] not in taken and pair[1] not in taken:
                taken.extend(pair)
                break
    rest = rng.sample([card for card in unseen if card not in taken], count - len(taken))
    return rest + taken

class HandStrengthAgent:
    """Bets on how strong its hand is: raises strong hands, calls when the price is right, and
    otherwise checks or folds.

    Before the flop it rates its cards with the Chen formula. After the flop it estimates its
    equity, its chance of winning at showdown, by dealing random cards to the players still in
    and to the rest of the board. Anyone still in who raised before the flop is only dealt
    starting hands with a Chen score of at least raiser_floor; the default of -1 lets them
    hold anything. It calls when that equity beats call_price, what calling costs over what
    it can win, by call_margin.
    """

    def __init__(self, rng: random.Random | None = None, preflop_raise: int = 10,
                 preflop_call: int = 7, postflop_raise: float = 0.75, call_margin: float = 0.0,
                 raise_size: float = 1.0, raiser_floor: int = -1, samples: int = 100):
        self._rng = rng or random.Random()
        self._preflop_raise = preflop_raise
        self._preflop_call = preflop_call
        self._postflop_raise = postflop_raise
        # How much the chance of winning must beat the price by before calling after the flop.
        self._call_margin = call_margin
        # Raises are this fraction of the pot after calling.
        self._raise_size = raise_size
        self._raiser_floor = raiser_floor
        self._samples = samples

    def __call__(self, view: TableView):
        if view.street == Street.PREFLOP:
            score = chen_score(list(view.hand))
            should_raise = score >= self._preflop_raise
            should_call = score >= self._preflop_call
        else:
            in_hand = {seat.name for seat in view.opponents if not seat.folded}
            raisers = {record.name for record in view.history if record.name in in_hand
                       and record.street == Street.PREFLOP and record.action == Action.RAISE}
            chance = equity(list(view.hand), list(view.community_cards), len(in_hand),
                            self._samples, self._rng, len(raisers), self._raiser_floor)
            should_raise = chance >= self._postflop_raise
            should_call = chance > call_price(view) + self._call_margin

        legal = view.legal
        if should_raise and legal.can_raise:
            return Action.RAISE, self._raise_to(view)
        if not legal.can_call:
            return Action.CHECK, 0
        if should_raise or should_call:
            return Action.CALL, 0
        return Action.FOLD, 0

    def _raise_to(self, view: TableView):
        """Raises by raise_size times the pot after calling, kept inside the legal range."""
        legal = view.legal
        target = view.current_bet + round(self._raise_size * (view.pot + legal.to_call))
        return max(legal.min_raise_to, min(target, legal.max_raise_to))
