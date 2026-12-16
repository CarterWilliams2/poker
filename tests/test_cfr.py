import json
import os
import subprocess
import sys
import numpy as np
import pytest
import cfr
from cfr import MCCFR, Solver, build_tree, exploitability, game_value
from cfr_games import Kuhn, Leduc

KUHN_VALUE = -1 / 18
# Player 0's value in Leduc hold'em, as published solvers report it.
LEDUC_VALUE = -0.0856


@pytest.fixture(scope="module")
def kuhn():
    return build_tree(Kuhn())


@pytest.fixture(scope="module")
def leduc():
    return build_tree(Leduc())


def strategy_for(tree, choose):
    """A pure strategy: at each information set, the action choose(key, labels) names, or
    uniform where it returns None."""
    strategy = tree.empty()
    for info, (key, labels) in enumerate(zip(tree.keys, tree.labels)):
        label = choose(key, labels)
        if label is None:
            strategy[info, :len(labels)] = 1 / len(labels)
        else:
            strategy[info, labels.index(label)] = 1
    return strategy


# The games

def test_the_trees_have_the_known_sizes(kuhn, leduc):
    assert (kuhn.node_count, kuhn.infoset_count) == (55, 12)
    # 18 first-round sets plus 270 second-round ones, with cards told apart by rank only.
    assert (leduc.node_count, leduc.infoset_count) == (9451, 288)
    assert list(kuhn.level_starts[:2]) == [0, 1] and kuhn.level_starts[-1] == 55


def test_kuhn_pays_the_ante_or_the_bet():
    game = Kuhn()
    assert game.payoff(((2, 0), "kk")) == 1
    assert game.payoff(((0, 2), "bc")) == -2
    assert game.payoff(((0, 2), "bf")) == 1
    assert game.payoff(((2, 0), "kbf")) == -1
    assert game.chance(((2, 0), "")) is None
    assert game.infoset(((2, 0), "k")) == (0, "k")


def test_leduc_counts_bets_by_round():
    game = Leduc()
    # A bet of 2 and a raise to 4 in the first round, called; then a bet of 4, called.
    state = ((0, 2), 4, ("bbc", "bc"))
    assert game.is_terminal(state) and game._put_in(state[2]) == [9, 9]
    # Player 1's king pairs the board.
    assert game.payoff(state) == -9
    assert game.payoff(((4, 2), 0, ("kk", "kk"))) == 1
    assert game.payoff(((2, 3), 0, ("kk", "kk"))) == 0
    # Player 0's queen pairs the board, which beats a king.
    assert game.payoff(((2, 4), 3, ("kk", "bc"))) == 5


def test_leduc_folds_pay_what_the_folder_put_in():
    game = Leduc()
    assert game.payoff(((0, 2), None, ("bf",))) == 1
    assert game.payoff(((0, 2), None, ("bbf",))) == -3
    assert game.payoff(((0, 2), 4, ("kk", "kbf"))) == -1


def test_leduc_allows_a_bet_and_one_raise_a_round():
    game = Leduc()
    labels = lambda state: [label for label, _ in game.actions(state)]
    assert labels(((0, 2), None, ("",))) == ["k", "b"]
    assert labels(((0, 2), None, ("b",))) == ["f", "c", "b"]
    assert labels(((0, 2), None, ("bb",))) == ["f", "c"]
    # Calling ends the first round, and the public card comes next.
    after = dict(game.actions(((0, 2), None, ("b",))))
    assert after["c"] == ((0, 2), None, ("bc", "")) and len(game.chance(after["c"])) == 4
    assert after["f"] == ((0, 2), None, ("bf",))
    assert game.infoset(((0, 3), 4, ("kk", "b"))) == (1, 2, "kk/b")


class Mixed(Kuhn):
    """Kuhn poker with one information set's actions changed at a single node."""

    def actions(self, state):
        if state == ((2, 1), "k"):
            return [("b", (state[0], "kb")), ("k", (state[0], "kk"))]
        return super().actions(state)


def test_inconsistent_information_sets_are_refused():
    with pytest.raises(ValueError, match="isn't consistent"):
        build_tree(Mixed())


class Biased(Kuhn):
    """Kuhn poker with an uneven deal: the six deals come up 1 to 6 times in 21."""

    def chance(self, state):
        outcomes = super().chance(state)
        return None if outcomes is None else \
            [(child, (number + 1) / 21) for number, (child, _) in enumerate(outcomes)]


def expected(game, tree, strategy, state):
    """What player 0 expects to win from state, by walking the game itself."""
    if game.is_terminal(state):
        return game.payoff(state)
    outcomes = game.chance(state)
    if outcomes is None:
        info = tree.keys.index(game.infoset(state))
        outcomes = [(child, strategy[info, a]) for a, (_, child) in
                    enumerate(game.actions(state))]
    return sum(chance * expected(game, tree, strategy, child) for child, chance in outcomes)


def random_strategy(tree, seed):
    strategy = np.random.default_rng(seed).random(tree.empty().shape)
    for info, actions in enumerate(tree.action_count):
        strategy[info, actions:] = 0
    return strategy / strategy.sum(axis=1, keepdims=True)


@pytest.mark.parametrize("game", [Biased(), Leduc()])
def test_values_and_reach_match_walking_the_game(game):
    tree = build_tree(game)
    strategy = random_strategy(tree, 7)
    assert game_value(tree, strategy) == pytest.approx(expected(game, tree, strategy,
                                                                game.root()))
    # Every hand ends at exactly one terminal node.
    reach = cfr._reach(*tree.arrays()[:6], strategy).prod(axis=1)
    assert reach[tree.kind == cfr.TERMINAL].sum() == pytest.approx(1)


def test_an_uneven_deal_solves_too():
    tree = build_tree(Biased())
    assert exploitability(tree, Solver(tree, "cfr+").run(1000).average_strategy()) < 1e-3


def test_the_average_weights_each_strategy_by_its_own_reach(kuhn):
    solver = Solver(kuhn, "cfr").run(1)
    total = lambda key: list(solver.strategy_sum[kuhn.keys.index(key)])
    # Both start uniform. Player 0 holds a jack at two nodes each time: at the start, which
    # they always reach, and after checking and facing a bet, which they reach half the time.
    assert total((0, "")) == [1, 1] and total((0, "kb")) == [0.5, 0.5]


# Best responses

def test_a_best_response_to_a_calling_station(kuhn):
    # Player 1 checks behind and calls every bet. Player 0 bets a king to win 2, checks a jack
    # to lose 1, and breaks even with a queen either way.
    station = strategy_for(kuhn, lambda key, labels: "c" if "c" in labels else "k")
    assert cfr.best_response_value(kuhn, station, 0) == pytest.approx(1 / 3)


def test_the_equilibrium_isnt_exploitable(kuhn):
    # Kuhn poker's equilibrium where player 0 never bets first. Facing a bet, either player
    # folds a jack, calls a queen a third of the time and calls a king. Checked to, player 1
    # bets a king, checks a queen and bluffs a jack a third of the time.
    mixed = {(1, "b"): [2 / 3, 1 / 3], (1, "kb"): [2 / 3, 1 / 3], (0, "k"): [2 / 3, 1 / 3]}

    def choose(key, labels):
        card, history = key
        if key in mixed:
            return None
        if history == "":
            return "k"
        if history in ("b", "kb"):
            return "f" if card == 0 else "c"
        return "k" if card == 1 else "b"
    strategy = strategy_for(kuhn, choose)
    for key, frequencies in mixed.items():
        strategy[kuhn.keys.index(key), :2] = frequencies
    assert exploitability(kuhn, strategy) == pytest.approx(0, abs=1e-12)
    assert game_value(kuhn, strategy) == pytest.approx(KUHN_VALUE)


# Solvers, run as plain Python

@pytest.mark.parametrize("variant", ["cfr+", "dcfr"])
def test_kuhn_solves_to_its_value(kuhn, variant):
    solver = Solver(kuhn, variant).run(1000)
    strategy = solver.average_strategy()
    assert exploitability(kuhn, strategy) < 1e-3
    assert game_value(kuhn, strategy) == pytest.approx(KUHN_VALUE, abs=1e-3)
    # Player 1 never calls with a jack, and always calls with a king.
    calls = {card: strategy[kuhn.keys.index((card, "b")), 1] for card in (0, 2)}
    assert calls[0] < 0.01 and calls[2] > 0.99


def test_dcfr_leaves_its_first_iteration_alone(kuhn):
    # With nothing yet to discount, DCFR's first iteration adds what a plain CFR pass does.
    dcfr, plain = Solver(kuhn, "dcfr").run(1), Solver(kuhn, "cfr").run(1)
    assert np.allclose(dcfr.strategy_sum, plain.strategy_sum)
    first = kuhn.infoset_player == 0
    assert np.allclose(dcfr.regret[first], plain.regret[first])


def test_dcfr_discounts_once_an_iteration(kuhn):
    solver = Solver(kuhn, "dcfr").run(1)
    regret, strategy_sum = solver.regret.copy(), solver.strategy_sum.copy()
    solver.run(1)
    # Before iteration 2 adds anything, positive regrets are scaled by 1^1.5/(1^1.5+1),
    # negative ones by 1^0/(1^0+1), and the average's total by (1/2)^2.
    regret *= np.where(regret > 0, 0.5, 0.5)
    strategy_sum *= 0.25
    for traverser in (0, 1):
        cfr._iterate(*kuhn.arrays(), kuhn.action_count, regret, strategy_sum, traverser, 1.0)
    assert np.allclose(solver.regret, regret) and np.allclose(solver.strategy_sum, strategy_sum)


def test_dcfr_discount_factors():
    regret, strategy_sum = np.array([[2.0, -2.0]]), np.array([[1.0, 1.0]])
    cfr._discount(regret, strategy_sum, 3)
    # Two iterations done: positive regrets times 2^1.5/(2^1.5+1), negative times 1/2.
    assert regret[0, 0] == pytest.approx(2 * 2 ** 1.5 / (2 ** 1.5 + 1))
    assert regret[0, 1] == pytest.approx(-1)
    assert strategy_sum[0, 0] == pytest.approx((2 / 3) ** 2)


def test_vanilla_cfr_converges_more_slowly(kuhn):
    distances = [exploitability(kuhn, Solver(kuhn, "cfr").run(n).average_strategy())
                 for n in (10, 100, 1000)]
    assert distances[0] > distances[1] > distances[2] > 1e-3
    assert distances[2] < 0.01


def test_leduc_improves_in_a_few_iterations(leduc):
    solver = Solver(leduc, "cfr+")
    # Before any iteration the average is uniform, which loses a lot.
    first = exploitability(leduc, solver.average_strategy())
    assert first > 1
    assert exploitability(leduc, solver.run(10).average_strategy()) < first
    assert solver.iterations == 10


def test_mccfr_converges_on_kuhn(kuhn):
    distances = [exploitability(kuhn, MCCFR(kuhn, 3).run(n).average_strategy())
                 for n in (100, 3000)]
    assert distances[1] < distances[0] and distances[1] < 0.03


def test_mccfr_repeats_from_a_seed(kuhn):
    first, second = MCCFR(kuhn, 5).run(200), MCCFR(kuhn, 5).run(100).run(100)
    assert np.array_equal(first.strategy_sum, second.strategy_sum)
    assert second.iterations == 200
    assert not np.array_equal(first.strategy_sum, MCCFR(kuhn, 6).run(200).strategy_sum)


def test_mccfr_draws_from_lecuyers_combined_generator(kuhn):
    # Worked by hand from L'Ecuyer (1988), with Python's integers.
    first, second = 2 ** 40 % 2147483562 + 1, 2 ** 40 // 2147483562 + 1
    expected = []
    for _ in range(5):
        first, second = first * 40014 % 2147483563, second * 40692 % 2147483399
        combined = first - second
        expected.append((combined if combined >= 1 else combined + 2147483562) / 2147483563)
    state = MCCFR(kuhn, 2 ** 40).state
    assert [cfr._uniform(state) for _ in range(5)] == expected


def test_bad_settings_are_refused(kuhn):
    with pytest.raises(ValueError, match="variant"):
        Solver(kuhn, "cfr++")
    with pytest.raises(ValueError, match="seed"):
        MCCFR(kuhn, -1)
    with pytest.raises(ValueError, match="seed"):
        MCCFR(kuhn, 2147483562 * 2147483398)


# What compiled loops or int arithmetic would take for a whole number, and what they wouldn't.
NOT_WHOLE = [2.5, 2.0, True, False, np.True_, np.float64(2), float("nan"), "2", None]
BAD_COUNTS = [(-1, ValueError), (np.int64(-3), ValueError)] + \
    [(value, TypeError) for value in NOT_WHOLE]


def refusal(tree, name, count):
    """The error run(count) raises on a solver that's already running, or None, and whether
    the solver was left as it was."""
    solver = (MCCFR(tree, 5) if name == "mccfr" else Solver(tree, name)).run(3)
    parts = [solver.regret, solver.strategy_sum] + ([solver.state] if name == "mccfr" else [])
    before = [part.copy() for part in parts]
    try:
        solver.run(count)
        error = None
    except Exception as problem:
        error = type(problem).__name__
    same = all(np.array_equal(old, new) for old, new in zip(before, parts))
    return [error, same and solver.iterations == 3]


@pytest.mark.parametrize("name", [*cfr.VARIANTS, "mccfr"])
def test_bad_iteration_counts_are_refused_before_anything_changes(kuhn, name):
    for count, error in BAD_COUNTS:
        assert refusal(kuhn, name, count) == [error.__name__, True], repr(count)
    # Zero iterations are allowed, and do nothing.
    for zero in (0, np.int64(0)):
        assert refusal(kuhn, name, zero) == [None, True]


@pytest.mark.parametrize("make", [Solver, MCCFR])
def test_numpy_integers_count_iterations_like_pythons(kuhn, make):
    plain, counted = make(kuhn).run(3), make(kuhn).run(np.int8(1)).run(np.uint64(2))
    assert np.array_equal(plain.strategy_sum, counted.strategy_sum)
    assert counted.iterations == 3 and type(counted.iterations) is int


@pytest.mark.parametrize("seed", NOT_WHOLE)
def test_a_seed_that_isnt_whole_is_refused(kuhn, seed):
    # 2.5 and True used to start the generator where 2 and 1 do.
    with pytest.raises(TypeError, match="seed"):
        MCCFR(kuhn, seed)


def test_numpy_seeds_start_where_pythons_do(kuhn):
    for seed in (np.int8(5), np.int64(5), np.uint64(5)):
        assert MCCFR(kuhn, seed).state.tolist() == MCCFR(kuhn, 5).state.tolist()


def test_each_seed_starts_the_generator_somewhere_new(kuhn):
    # Seeds map one to one onto the generator's starting states, top and bottom included.
    top = 2147483562 * 2147483398 - 1
    assert MCCFR(kuhn, 0).state.tolist() == [1, 1]
    assert MCCFR(kuhn, top).state.tolist() == [2147483562, 2147483398]
    assert MCCFR(kuhn, top - 2147483562).state.tolist() == [2147483562, 2147483397]


# Solvers, compiled

COMPILED = """
import json, cfr, cfr_games
from tests.test_cfr import BAD_COUNTS, random_strategy, refusal
kuhn, leduc = cfr.build_tree(cfr_games.Kuhn()), cfr.build_tree(cfr_games.Leduc())
solvers = {v: cfr.Solver(kuhn, v).run(50) for v in cfr.VARIANTS}
out = {"kuhn": {v: [s.regret.tolist(), s.strategy_sum.tolist()] for v, s in solvers.items()},
       "mccfr": cfr.MCCFR(kuhn, 9).run(500).strategy_sum.tolist()}
kind, _, infoset, first, count, probability, payoff = leduc.arrays()
mixed = random_strategy(leduc, 11)
out["values"] = cfr._values(kind, infoset, first, count, probability, payoff, mixed).tolist()
out["responses"] = [cfr.best_response_value(leduc, mixed, seat) for seat in (0, 1)]
out["refusals"] = {name: [refusal(kuhn, name, count) for count, _ in [*BAD_COUNTS, (0, None)]]
                   for name in [*cfr.VARIANTS, "mccfr"]}
for v in ("cfr+", "dcfr"):
    strategy = cfr.Solver(leduc, v).run(1000).average_strategy()
    out[v] = [cfr.exploitability(leduc, strategy), cfr.game_value(leduc, strategy)]
print(json.dumps(out))
"""


def test_compiled_kernels_match_plain_python_and_solve_leduc(kuhn, leduc):
    env = {**os.environ, "NUMBA_DISABLE_JIT": "0"}
    run = subprocess.run([sys.executable, "-c", COMPILED], env=env, capture_output=True,
                         text=True, timeout=300,
                         cwd=os.path.dirname(os.path.abspath(cfr.__file__)))
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout)
    for variant in cfr.VARIANTS:
        solver = Solver(kuhn, variant).run(50)
        assert np.allclose(out["kuhn"][variant], [solver.regret, solver.strategy_sum])
    assert np.allclose(out["mccfr"], MCCFR(kuhn, 9).run(500).strategy_sum)
    refused = [[error.__name__, True] for _, error in BAD_COUNTS] + [[None, True]]
    assert out["refusals"] == {name: refused for name in [*cfr.VARIANTS, "mccfr"]}
    mixed = random_strategy(leduc, 11)
    kind, _, infoset, first, count, probability, payoff = leduc.arrays()
    assert np.allclose(out["values"], cfr._values(kind, infoset, first, count, probability,
                                                  payoff, mixed))
    assert np.allclose(out["responses"],
                       [cfr.best_response_value(leduc, mixed, seat) for seat in (0, 1)])
    for variant in ("cfr+", "dcfr"):
        distance, value = out[variant]
        assert distance < 1e-3
        assert value == pytest.approx(LEDUC_VALUE, abs=1e-3)
