"""Counterfactual regret minimization for two-player zero-sum games.

build_tree lays a game (see cfr_games) out in flat numpy arrays once. The solvers then run
over those arrays in loops that numba compiles:
    Solver(tree, "cfr")   vanilla CFR, with simultaneous updates
    Solver(tree, "cfr+")  CFR+: regrets floored at zero, alternating updates, and an average
                          that weights iteration t by t (Tammelin 2014)
    Solver(tree, "dcfr")  discounted CFR with alpha 1.5, beta 0 and gamma 2 (Brown and
                          Sandholm 2019), alternating updates
    MCCFR(tree, seed)     external-sampling Monte Carlo CFR (Lanctot et al. 2009), which
                          samples chance and the opponent's actions instead of walking the
                          whole tree
exploitability measures how far a strategy is from equilibrium, with exact best responses.

Numba and coverage: coverage can't see inside compiled code, so tests/conftest.py sets
NUMBA_DISABLE_JIT=1 before anything imports this module. The kernels then run as the plain
Python they're written in, and every line is measured. One test runs them compiled in a
separate process and checks they agree. Set NUMBA_DISABLE_JIT=1 yourself to debug them.
"""
from dataclasses import dataclass
from operator import index
import numpy as np
from numba import njit

TERMINAL, CHANCE, DECISION = 0, 1, 2

VARIANTS = ("cfr", "cfr+", "dcfr")

# DCFR's discounts, the ones Brown and Sandholm recommend.
ALPHA, BETA, GAMMA = 1.5, 0.0, 2.0

# L'Ecuyer's combined generator (1988), whose period is about 2.3e18. Its arithmetic fits in
# 64-bit ints, so compiled and plain Python runs draw the same numbers.
_MODULI = (2147483563, 2147483399)
_MULTIPLIERS = (40014, 40692)
# One seed for each starting state, so different seeds never start the same.
_MAX_SEED = (_MODULI[0] - 1) * (_MODULI[1] - 1)


@dataclass
class Tree:
    """A game tree in breadth-first order: a node's children are contiguous and come after
    it, and depth never decreases along the arrays.

    Per node: kind (TERMINAL, CHANCE or DECISION); player, who acts, or -1; infoset, the
    acting player's information set, or -1; first_child and child_count; probability, the
    chance of reaching it from its parent if that's a chance node, else 1; payoff, what
    player 0 wins at a terminal node, else 0. level_starts holds where each depth starts,
    then the node count.

    Per information set: its player, its action count, and its key and action labels from
    the game. Every information set sits at one depth, which the best response relies on."""
    kind: np.ndarray
    player: np.ndarray
    infoset: np.ndarray
    first_child: np.ndarray
    child_count: np.ndarray
    probability: np.ndarray
    payoff: np.ndarray
    level_starts: np.ndarray
    infoset_player: np.ndarray
    action_count: np.ndarray
    keys: list
    labels: list

    @property
    def node_count(self):
        return len(self.kind)

    @property
    def infoset_count(self):
        return len(self.keys)

    def arrays(self):
        """The node arrays the kernels take, in their order."""
        return (self.kind, self.player, self.infoset, self.first_child, self.child_count,
                self.probability, self.payoff)

    def empty(self):
        """A zeroed array with a row per information set and a column per action."""
        return np.zeros((self.infoset_count, int(self.action_count.max())))


def build_tree(game):
    """Walks game from its root and returns its Tree. Raises ValueError if an information
    set's nodes disagree on who acts or what they can do, or sit at different depths."""
    states, depths, chances = [game.root()], [0], [1.0]
    kind, player, infoset, first, count, payoff = [], [], [], [], [], []
    index_of, keys, labels, owner, depth_of = {}, [], [], [], []
    for state, depth in zip(states, depths):
        first.append(len(states))
        if game.is_terminal(state):
            kind.append(TERMINAL), player.append(-1), infoset.append(-1), count.append(0)
            payoff.append(float(game.payoff(state)))
            continue
        payoff.append(0.0)
        outcomes = game.chance(state)
        if outcomes is not None:
            kind.append(CHANCE), player.append(-1), infoset.append(-1)
        else:
            acting, key, actions = game.player(state), game.infoset(state), game.actions(state)
            names = [label for label, _ in actions]
            if key not in index_of:
                index_of[key] = len(keys)
                keys.append(key), labels.append(names), owner.append(acting)
                depth_of.append(depth)
            number = index_of[key]
            if (labels[number], owner[number], depth_of[number]) != (names, acting, depth):
                raise ValueError(f"Information set {key!r} isn't consistent.")
            kind.append(DECISION), player.append(acting), infoset.append(number)
            outcomes = [(child, 1.0) for _, child in actions]
        count.append(len(outcomes))
        for child, chance in outcomes:
            states.append(child), depths.append(depth + 1), chances.append(chance)
    level_starts = [i for i in range(len(depths)) if i == 0 or depths[i] != depths[i - 1]]
    return Tree(np.array(kind, np.int64), np.array(player, np.int64),
                np.array(infoset, np.int64), np.array(first, np.int64),
                np.array(count, np.int64), np.array(chances), np.array(payoff),
                np.array(level_starts + [len(depths)], np.int64), np.array(owner, np.int64),
                np.array([len(names) for names in labels], np.int64), keys, labels)


@njit
def _current_strategy(regret, action_count):
    """Regret matching: each action in proportion to its positive regret, or uniform when
    none is positive."""
    strategy = np.zeros(regret.shape)
    for info in range(regret.shape[0]):
        actions = action_count[info]
        total = 0.0
        for a in range(actions):
            total += max(regret[info, a], 0.0)
        for a in range(actions):
            strategy[info, a] = max(regret[info, a], 0.0) / total if total > 0 else 1 / actions
    return strategy


@njit
def _reach(kind, player, infoset, first, count, probability, strategy):
    """Each node's reach probability, split into player 0's, player 1's and chance's parts."""
    reach = np.ones((len(kind), 3))
    for node in range(len(kind)):
        for a in range(count[node]):
            child = first[node] + a
            reach[child] = reach[node]
            # Only chance and decision nodes have children.
            if kind[node] == CHANCE:
                reach[child, 2] *= probability[child]
            else:
                reach[child, player[node]] *= strategy[infoset[node], a]
    return reach


@njit
def _values(kind, infoset, first, count, probability, payoff, strategy):
    """What player 0 expects to win from each node when both players play strategy."""
    value = np.zeros(len(kind))
    for node in range(len(kind) - 1, -1, -1):
        if kind[node] == TERMINAL:
            value[node] = payoff[node]
        for a in range(count[node]):
            child = first[node] + a
            weight = probability[child] if kind[node] == CHANCE else strategy[infoset[node], a]
            value[node] += weight * value[child]
    return value


@njit
def _iterate(kind, player, infoset, first, count, probability, payoff, action_count, regret,
             strategy_sum, traverser, average_weight):
    """One CFR pass. Adds each information set's instant regrets to regret and its reach-
    weighted strategy, times average_weight, to strategy_sum, for traverser's information
    sets, or for both players' when traverser is -1."""
    strategy = _current_strategy(regret, action_count)
    reach = _reach(kind, player, infoset, first, count, probability, strategy)
    value = _values(kind, infoset, first, count, probability, payoff, strategy)
    for node in range(len(kind)):
        acting = player[node]
        if kind[node] != DECISION or traverser != -1 and acting != traverser:
            continue
        info = infoset[node]
        sign = 1.0 if acting == 0 else -1.0
        weight = reach[node, 1 - acting] * reach[node, 2]
        for a in range(count[node]):
            regret[info, a] += weight * sign * (value[first[node] + a] - value[node])
            strategy_sum[info, a] += average_weight * reach[node, acting] * strategy[info, a]


def _whole(value, name):
    """value as a Python int. Raises TypeError for a bool or anything else that isn't an
    integer, even 2.0: compiled loops would take them, and int arithmetic would round them."""
    if not isinstance(value, bool):
        try:
            return index(value)
        except TypeError:
            pass
    raise TypeError(f"The {name} must be an int, not {value!r}.")


def _iteration_count(iterations):
    iterations = _whole(iterations, "number of iterations")
    if iterations < 0:
        raise ValueError(f"The number of iterations can't be negative, but it's {iterations}.")
    return iterations


class Solver:
    """Full-width CFR over a Tree, in one of VARIANTS."""

    def __init__(self, tree: Tree, variant: str = "cfr+"):
        if variant not in VARIANTS:
            raise ValueError(f"Unknown variant {variant!r}; pick one of {VARIANTS}.")
        self.tree, self.variant = tree, variant
        self.regret, self.strategy_sum = tree.empty(), tree.empty()
        self.iterations = 0

    def run(self, iterations: int):
        for _ in range(_iteration_count(iterations)):
            self.iterations += 1
            t = self.iterations
            if self.variant == "cfr":
                self._pass(-1, 1.0)
                continue
            # Once an iteration. A pass only adds to its traverser's rows, and scaling the
            # other player's regrets by a positive factor doesn't change what regret matching
            # plays, so this is the same as discounting each player just before its own pass.
            if self.variant == "dcfr":
                _discount(self.regret, self.strategy_sum, t)
            for traverser in (0, 1):
                self._pass(traverser, float(t) if self.variant == "cfr+" else 1.0)
                if self.variant == "cfr+":
                    np.maximum(self.regret, 0.0, out=self.regret)
        return self

    def _pass(self, traverser, average_weight):
        _iterate(*self.tree.arrays(), self.tree.action_count, self.regret, self.strategy_sum,
                 traverser, average_weight)

    def average_strategy(self):
        return average_strategy(self.tree, self.strategy_sum)


def _discount(regret, strategy_sum, t):
    """DCFR's discounts before iteration t adds to the totals: positive regrets times
    (t-1)^a/((t-1)^a+1), negative ones times (t-1)^b/((t-1)^b+1), and the strategy total
    times ((t-1)/t)^g. They leave iteration 1 alone."""
    done = t - 1
    positive = done ** ALPHA / (done ** ALPHA + 1)
    negative = done ** BETA / (done ** BETA + 1) if done else 0.0
    regret *= np.where(regret > 0, positive, negative)
    strategy_sum *= (done / t) ** GAMMA


def average_strategy(tree: Tree, strategy_sum):
    """The strategy in strategy_sum normalized, uniform where an information set has none."""
    strategy = tree.empty()
    for info, actions in enumerate(tree.action_count):
        total = strategy_sum[info, :actions].sum()
        strategy[info, :actions] = strategy_sum[info, :actions] / total if total > 0 \
            else 1 / actions
    return strategy


@njit
def _uniform(state):
    """The generator's next number, strictly between 0 and 1, advancing state."""
    state[0] = state[0] * _MULTIPLIERS[0] % _MODULI[0]
    state[1] = state[1] * _MULTIPLIERS[1] % _MODULI[1]
    combined = state[0] - state[1]
    if combined < 1:
        combined += _MODULI[0] - 1
    return combined / _MODULI[0]


@njit
def _sample(weights, count, state):
    """An index below count drawn with the given weights, advancing the generator in
    state."""
    roll = _uniform(state)
    for index in range(count - 1):
        roll -= weights[index]
        if roll < 0:
            return index
    return count - 1


@njit
def _external_sampling(node, traverser, kind, player, infoset, first, count, probability,
                       payoff, action_count, regret, strategy_sum, state):
    """One external-sampling walk from node, returning what traverser expects to win there.
    It samples one chance outcome and one opponent action at each such node, tries every
    action at traverser's own, and updates regret there and the average at the opponent's."""
    if kind[node] == TERMINAL:
        return payoff[node] if traverser == 0 else -payoff[node]
    if kind[node] == CHANCE:
        chances = probability[first[node]:first[node] + count[node]]
        child = first[node] + _sample(chances, count[node], state)
        return _external_sampling(child, traverser, kind, player, infoset, first, count,
                                  probability, payoff, action_count, regret, strategy_sum,
                                  state)
    info = infoset[node]
    actions = action_count[info]
    strategy = np.zeros(actions)
    total = 0.0
    for a in range(actions):
        total += max(regret[info, a], 0.0)
    for a in range(actions):
        strategy[a] = max(regret[info, a], 0.0) / total if total > 0 else 1 / actions
    if player[node] != traverser:
        for a in range(actions):
            strategy_sum[info, a] += strategy[a]
        child = first[node] + _sample(strategy, actions, state)
        return _external_sampling(child, traverser, kind, player, infoset, first, count,
                                  probability, payoff, action_count, regret, strategy_sum,
                                  state)
    values = np.zeros(actions)
    expected = 0.0
    for a in range(actions):
        values[a] = _external_sampling(first[node] + a, traverser, kind, player, infoset,
                                       first, count, probability, payoff, action_count,
                                       regret, strategy_sum, state)
        expected += strategy[a] * values[a]
    for a in range(actions):
        regret[info, a] += values[a] - expected
    return expected


@njit
def _sampled_iterations(iterations, kind, player, infoset, first, count, probability, payoff,
                        action_count, regret, strategy_sum, state):
    for _ in range(iterations):
        for traverser in range(2):
            _external_sampling(0, traverser, kind, player, infoset, first, count, probability,
                               payoff, action_count, regret, strategy_sum, state)


class MCCFR:
    """External-sampling MCCFR over a Tree. Each iteration walks the tree once for each
    player. The same seed always gives the same strategy."""

    def __init__(self, tree: Tree, seed: int = 1):
        seed = _whole(seed, "seed")
        if not 0 <= seed < _MAX_SEED:
            raise ValueError(f"The seed must be from 0 to {_MAX_SEED - 1}.")
        self.tree = tree
        self.regret, self.strategy_sum = tree.empty(), tree.empty()
        # Each part of the generator starts between 1 and its modulus less 1.
        first, second = divmod(seed, _MODULI[0] - 1)
        self.state = np.array([second + 1, first + 1], np.int64)
        self.iterations = 0

    def run(self, iterations: int):
        iterations = _iteration_count(iterations)
        _sampled_iterations(iterations, *self.tree.arrays(), self.tree.action_count,
                            self.regret, self.strategy_sum, self.state)
        self.iterations += iterations
        return self

    def average_strategy(self):
        return average_strategy(self.tree, self.strategy_sum)


@njit
def _best_response(kind, player, infoset, first, count, probability, payoff, level_starts,
                   action_count, strategy, responder):
    """What responder wins against strategy by playing their best response to it. Levels run
    from the deepest up; at each, responder picks every information set's action by its
    counterfactual value, the values of its nodes' children weighted by how likely the
    opponent and chance are to reach them."""
    reach = _reach(kind, player, infoset, first, count, probability, strategy)
    value = np.zeros(len(kind))
    action_value = np.zeros(strategy.shape)
    sign = 1.0 if responder == 0 else -1.0
    for level in range(len(level_starts) - 2, -1, -1):
        start, stop = level_starts[level], level_starts[level + 1]
        for node in range(start, stop):
            if kind[node] == TERMINAL:
                value[node] = sign * payoff[node]
            elif kind[node] == DECISION and player[node] == responder:
                weight = reach[node, 1 - responder] * reach[node, 2]
                for a in range(count[node]):
                    action_value[infoset[node], a] += weight * value[first[node] + a]
            else:
                for a in range(count[node]):
                    child = first[node] + a
                    chance = probability[child] if kind[node] == CHANCE else \
                        strategy[infoset[node], a]
                    value[node] += chance * value[child]
        for node in range(start, stop):
            if kind[node] == DECISION and player[node] == responder:
                info = infoset[node]
                best = 0
                for a in range(1, action_count[info]):
                    if action_value[info, a] > action_value[info, best]:
                        best = a
                value[node] = value[first[node] + best]
    return value[0]


def best_response_value(tree: Tree, strategy, responder: int):
    """What responder wins, on average, by best responding to the other player's strategy."""
    return _best_response(*tree.arrays(), tree.level_starts, tree.action_count, strategy,
                          responder)


def exploitability(tree: Tree, strategy):
    """How much a best response wins against strategy, averaged over the two seats: zero at
    an equilibrium, and in the game's payoff units. It's what OpenSpiel calls
    exploitability, NashConv halved."""
    return (best_response_value(tree, strategy, 0) + best_response_value(tree, strategy, 1)) / 2


def game_value(tree: Tree, strategy):
    """What player 0 expects to win when both players play strategy."""
    kind, _, infoset, first, count, probability, payoff = tree.arrays()
    return _values(kind, infoset, first, count, probability, payoff, strategy)[0]
