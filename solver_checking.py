"""Checks solver_game against game.Game, hand by hand.

Each check deals a heads-up hand with random stacks and blinds and plays random legal actions
through Game. At every decision the model must name the same player to act and the same
legal actions as the player's TableView, and must accept or refuse a few random probes, legal
or not, as Game.is_legal does. At the end of the hand the model must be over
and must agree with Game on what each player won. solver_check.py runs a million of these;
the tests run a few thousand.
"""
import random
from concurrent.futures import ProcessPoolExecutor
from game import Action, Game
from hand_evaluator import evaluate
from player import Player
import solver_game
from table_view import TableView

BLINDS = [(1, 2), (1, 1), (5, 10), (2, 5), (25, 50)]

_ACTIONS = {Action.FOLD: solver_game.FOLD, Action.CHECK: solver_game.CHECK,
            Action.CALL: solver_game.CALL, Action.RAISE: solver_game.RAISE}


class Mismatch(AssertionError):
    """The model and Game disagree."""


def random_setup(rng: random.Random):
    """Random stacks and blinds, sometimes shorter than the blinds."""
    small, big = rng.choice(BLINDS)
    depth = rng.choice([big, 3 * big, 20 * big, 100 * big, 400 * big])
    return (rng.randint(1, depth), rng.randint(1, depth)), small, big


def random_action(legal, rng: random.Random):
    """A random legal action, as (Action, amount), with raises often at the edges."""
    can_check, to_call, low, high = legal
    roll = rng.random()
    if low is not None and roll < 0.35:
        amount = rng.choice([low, high, rng.randint(low, high)])
        return Action.RAISE, amount
    if roll < 0.45:
        return Action.FOLD, 0
    return (Action.CHECK, 0) if can_check else (Action.CALL, 0)


def random_probes(legal, rng: random.Random):
    """A check, a call and a few raise amounts around the legal edges, as (Action, amount)."""
    _, to_call, low, high = legal
    edges = [amount for amount in (low, high) if amount is not None]
    around = [edge + step for edge in edges for step in (-1, 0, 1)]
    amounts = around or [to_call, to_call + 1, 2 * to_call + 1]
    return [(Action.CHECK, 0), (Action.CALL, 0)] + \
        [(Action.RAISE, rng.choice(amounts)) for _ in range(2)]


def check_hand(rng: random.Random):
    """Plays one random hand through Game and the model side by side, and returns how many
    decisions it had. Raises Mismatch at the first disagreement."""
    chips, small, big = random_setup(rng)
    players = [Player("Button", chips[0]), Player("Big blind", chips[1])]
    state = solver_game.start(chips, small, big)
    seats = {player: seat for seat, player in enumerate(players)}
    decisions = 0

    def get_action(player, game):
        nonlocal state, decisions
        if solver_game.is_over(state) or solver_game.actor(state) != seats[player]:
            raise Mismatch(f"Game asks {player.name} to act, the model "
                           f"{'says the hand is over' if solver_game.is_over(state) else 'asks seat ' + str(solver_game.actor(state))}"
                           f", after {decisions} decisions from {chips} at {small}/{big}.")
        view = TableView.for_player(player, game).legal
        engine = (view.can_check, view.to_call, view.min_raise_to, view.max_raise_to)
        model = solver_game.legal(state)
        if engine != model:
            raise Mismatch(f"Legal actions differ: Game {engine}, model {model}, after "
                           f"{decisions} decisions from {chips} at {small}/{big}.")
        for probe, probe_amount in random_probes(model, rng):
            allowed = game.is_legal(player, probe, probe_amount)
            try:
                solver_game.apply(state, _ACTIONS[probe], probe_amount)
            except ValueError:
                accepted = False
            else:
                accepted = True
            if allowed != accepted:
                raise Mismatch(f"{probe.name} {probe_amount} is {'legal' if allowed else 'illegal'}"
                               f" in Game but not in the model, after {decisions} decisions from "
                               f"{chips} at {small}/{big}.")
        action, amount = random_action(model, rng)
        state = solver_game.apply(state, _ACTIONS[action], amount)
        decisions += 1
        return action, amount

    game = Game(players, small, big, get_action, rng=random.Random(rng.random()))
    game.play_hand()
    if not solver_game.is_over(state):
        raise Mismatch(f"Game ended the hand but the model has seat {solver_game.actor(state)} "
                       f"to act, after {decisions} decisions from {chips} at {small}/{big}.")
    showdown = 0
    if not any(player.folded for player in players):
        board = game.community_cards
        first, second = (evaluate(player.hand + board) for player in players)
        showdown = (first > second) - (first < second)
    engine_won = players[0].chips - chips[0]
    if players[1].chips - chips[1] != -engine_won:
        raise Mismatch("Game's winnings don't add up to zero.")
    model_won = solver_game.won(state, showdown)
    if engine_won != model_won:
        raise Mismatch(f"Seat 0 won {engine_won} in Game but {model_won} in the model, from "
                       f"{chips} at {small}/{big}.")
    return decisions


def check_hands(count: int, seed: int):
    """Checks count hands from one seed, and returns how many decisions they had."""
    rng = random.Random(seed)
    return sum(check_hand(rng) for _ in range(count))


def check_many(count: int, seed: int, workers: int = 1, chunk: int = 10_000):
    """Checks count hands in chunks of chunk, each from its own seed drawn from seed, spread
    over workers processes, and returns (hands, decisions). A Mismatch names the chunk's seed,
    which replays it with check_hands."""
    rng = random.Random(seed)
    chunks = []
    while count > 0:
        chunks.append((min(chunk, count), rng.randrange(2 ** 32)))
        count -= chunk
    if workers == 1:
        decisions = [_check_chunk(job) for job in chunks]
    else:
        with ProcessPoolExecutor(workers) as pool:
            decisions = list(pool.map(_check_chunk, chunks))
    return sum(size for size, _ in chunks), sum(decisions)


def _check_chunk(job):
    size, seed = job
    try:
        return check_hands(size, seed)
    except Mismatch as error:
        raise Mismatch(f"Chunk seed {seed}: {error}") from None
