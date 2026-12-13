"""Small poker games with known solutions, for testing solvers: Kuhn poker and Leduc hold'em.

Each game describes its tree through a few methods on immutable states, which cfr.build_tree
walks once to lay the tree out in arrays:
    root()                  the state before anything is dealt
    is_terminal(state)      whether the hand is over
    payoff(state)           what player 0 wins from player 1 in a finished hand
    chance(state)           at a chance node, its outcomes as [(state, probability)], else None
    player(state)           who acts, 0 or 1
    actions(state)          the acting player's actions, as [(label, state)]
    infoset(state)          what the acting player knows: their own cards and all the actions
Both games have antes of 1 from each player, and player 0 acts first in every betting round.
"""
from itertools import permutations

CHECK, BET, CALL, FOLD = "k", "b", "c", "f"


class Kuhn:
    """Three cards, J Q K as 0 1 2. Each player gets one; there's one round of betting with a
    bet of 1, and no raises. Player 0's value in equilibrium is -1/18."""

    def root(self):
        return (None, "")

    def chance(self, state):
        if state[0] is not None:
            return None
        deals = list(permutations(range(3), 2))
        return [((deal, ""), 1 / len(deals)) for deal in deals]

    def is_terminal(self, state):
        return state[1] in ("kk", "bc", "bf", "kbc", "kbf")

    def payoff(self, state):
        cards, history = state
        if history.endswith(FOLD):
            # The player who bet wins the other's ante.
            return 1 if len(history) % 2 == 0 else -1
        stake = 2 if history.endswith(CALL) else 1
        return stake if cards[0] > cards[1] else -stake

    def player(self, state):
        return len(state[1]) % 2

    def actions(self, state):
        cards, history = state
        facing_bet = history.endswith(BET)
        labels = (FOLD, CALL) if facing_bet else (CHECK, BET)
        return [(label, (cards, history + label)) for label in labels]

    def infoset(self, state):
        cards, history = state
        return (cards[self.player(state)], history)


class Leduc:
    """Six cards, two each of J Q K as 0 1 2 (the card's rank is its number halved, rounded
    down). Each player gets one, and a round of betting follows with bets of 2. Then one
    public card is dealt and a second round follows with bets of 4. Each round allows a bet
    and one raise. At the showdown a player whose card pairs the public card wins, otherwise
    the higher card does, and equal cards split the pot."""

    BETS = (2, 4)
    MAX_RAISES = 2

    def root(self):
        return (None, None, ("",))

    def chance(self, state):
        cards, public, rounds = state
        if cards is None:
            deals = list(permutations(range(6), 2))
            return [((deal, None, rounds), 1 / len(deals)) for deal in deals]
        if public is None and len(rounds) == 2:
            left = [card for card in range(6) if card not in cards]
            return [((cards, card, rounds), 1 / len(left)) for card in left]
        return None

    @staticmethod
    def _round_over(history):
        return history in ("kk",) or history.endswith(CALL) or history.endswith(FOLD)

    def is_terminal(self, state):
        rounds = state[2]
        return rounds[-1].endswith(FOLD) or len(rounds) == 2 and self._round_over(rounds[-1])

    def _put_in(self, rounds):
        """What each player has put in, antes included."""
        totals = [1, 1]
        for number, history in enumerate(rounds):
            level, put = 0, [0, 0]
            for index, label in enumerate(history):
                if label == BET:
                    level += self.BETS[number]
                if label in (BET, CALL):
                    put[index % 2] = level
            totals = [totals[0] + put[0], totals[1] + put[1]]
        return totals

    def payoff(self, state):
        cards, public, rounds = state
        put_in = self._put_in(rounds)
        last = rounds[-1]
        if last.endswith(FOLD):
            folder = (len(last) - 1) % 2
            return -put_in[0] if folder == 0 else put_in[1]
        strength = [self._strength(card, public) for card in cards]
        if strength[0] == strength[1]:
            return 0
        return put_in[1] if strength[0] > strength[1] else -put_in[0]

    @staticmethod
    def _strength(card, public):
        rank = card // 2
        return 10 + rank if rank == public // 2 else rank

    def player(self, state):
        return len(state[2][-1]) % 2

    def actions(self, state):
        cards, public, rounds = state
        history = rounds[-1]
        facing_bet = history.endswith(BET)
        labels = [FOLD, CALL] if facing_bet else [CHECK]
        if history.count(BET) < self.MAX_RAISES:
            labels.append(BET)
        result = []
        for label in labels:
            after = rounds[:-1] + (history + label,)
            if len(after) == 1 and self._round_over(after[-1]) and label != FOLD:
                after += ("",)
            result.append((label, (cards, public, after)))
        return result

    def infoset(self, state):
        cards, public, rounds = state
        return (cards[self.player(state)] // 2, None if public is None else public // 2,
                "/".join(rounds))
