import random
from game import Action
from table_view import LegalActions, TableView

def legal_moves(legal: LegalActions):
    """Every move legal is open to, as (action, amount) pairs: folding, checking or calling,
    and raising to each total from min_raise_to to max_raise_to."""
    moves = [(Action.FOLD, 0), (Action.CALL, 0) if legal.can_call else (Action.CHECK, 0)]
    if legal.can_raise:
        moves.extend((Action.RAISE, total)
                     for total in range(legal.min_raise_to, legal.max_raise_to + 1))
    return moves

class FuzzAgent:
    """Picks uniformly among every legal move, each raise total counting as a move of its own,
    so it mostly raises, and folds as often as it checks.

    It isn't a bot to play against. It's for stress tests: raising to any total, and folding
    when it could check, it reaches spots that sensible bots rarely do, like short all-ins
    that don't reopen the betting, side pots and everyone all-in. It isn't registered in
    agents.py, so it stays out of the lists of bots people choose from.
    """

    def __init__(self, rng: random.Random | None = None):
        self._rng = rng or random.Random()

    def __call__(self, view: TableView):
        legal = view.legal
        # Counted rather than listed, since a deep stack has hundreds of raise totals.
        raises = legal.max_raise_to - legal.min_raise_to + 1 if legal.can_raise else 0
        pick = self._rng.randrange(2 + raises)
        if pick == 0:
            return Action.FOLD, 0
        if pick == 1:
            return (Action.CALL, 0) if legal.can_call else (Action.CHECK, 0)
        return Action.RAISE, legal.min_raise_to + pick - 2
