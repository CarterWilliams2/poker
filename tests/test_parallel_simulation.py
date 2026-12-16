import functools
import gc
import io
import multiprocessing
import random
import weakref
from concurrent.futures import Future
import pytest
from agents import AGENTS
from blinds import BlindLevel, BlindSchedule
from game import Action
from hand_history import HandHistoryWriter, read_records
from match import IllegalActionError
from random_agent import RandomAgent
from simulation import (DEALS_A_JOB, GAMES_A_JOB, JOBS_IN_FLIGHT_PER_WORKER, CashSimulation,
                        Simulation, _Deals, _Games, _in_order, _jobs, _play_deals, _play_games,
                        worker_pool)

# Spawned workers import what they run by name, so every builder here is a top-level function,
# a class or a partial, never a lambda.
MIXED = [("Tuned", AGENTS["tuned"]), ("Tight", AGENTS["tight"]), ("Random", AGENTS["random"]),
         ("Aggressive", AGENTS["aggressive"])]
HEADS_UP = [("Tuned", AGENTS["tuned"]), ("Tight", AGENTS["tight"])]
FIXED = BlindSchedule.fixed(1, 2)
RISING = BlindSchedule((BlindLevel(1, 2, 1), BlindLevel(2, 4, 4, True)), 5)


def tournament(seed, workers, games=8, schedule=FIXED):
    """Plays seeded independent games, and returns everything they produce."""
    file = io.StringIO()
    numbers = []
    results = Simulation(MIXED, 30, max_hands=60, rng=random.Random(seed),
                         history=HandHistoryWriter(file), workers=workers,
                         schedule=schedule).run(
        games, lambda number, match: numbers.append((number, match)))
    outcome = {name: (r.wins, r.places) for name, r in results.records.items()}
    return outcome, results.games, results.draws, results.hands, numbers, file.getvalue()


def cash(seed, workers, duplicate=True, deals=12, seats=HEADS_UP, schedule=FIXED):
    file = io.StringIO()
    numbers = []
    results = CashSimulation(seats, 100, duplicate=duplicate, rng=random.Random(seed),
                             history=HandHistoryWriter(file), workers=workers,
                             schedule=schedule).run(
        deals, numbers.append)
    return ({name: r.deals for name, r in results.records.items()}, results.hands, numbers,
            file.getvalue())


@pytest.mark.parametrize("seed", [1, 2])
def test_every_worker_count_plays_the_same_games(seed):
    one = tournament(seed, 1)
    assert tournament(seed, 2) == one
    assert tournament(seed, 3) == one
    # on_game is told about every game in order, with no match, since workers played them.
    assert one[4] == [(number, None) for number in range(1, 9)]
    assert one[1] == 8 and one[3] > 0


@pytest.mark.parametrize("seed, duplicate", [(1, True), (2, True), (3, False)])
def test_every_worker_count_plays_the_same_deals(seed, duplicate):
    one = cash(seed, 1, duplicate)
    assert cash(seed, 2, duplicate) == one
    assert cash(seed, 3, duplicate) == one
    assert one[1] == 12 * (2 if duplicate else 1)
    assert one[2] == list(range(1, 13))


def test_every_worker_count_plays_the_same_antes_and_levels():
    one = tournament(1, 1, schedule=RISING)
    assert tournament(1, 2, schedule=RISING) == one
    records = list(read_records(io.StringIO(one[5])))
    assert {r["level"] for r in records if r["type"] == "hand"} == {1, 2}
    # Not what the same games give at fixed blinds.
    assert one[0] != tournament(1, 1)[0]
    each = BlindSchedule.fixed(1, 2, 1)
    deals = cash(1, 1, schedule=each)
    assert cash(1, 2, schedule=each) == deals
    assert deals[0] != cash(1, 1)[0]
    assert all(len(r["antes"]) == 2 for r in read_records(io.StringIO(deals[3]))
               if r["type"] == "hand")


def test_the_games_and_deals_compared_differ_from_each_other():
    # The premise of the tests above: what they compare isn't the same every game or deal.
    outcome = tournament(1, 1)[0]
    assert len({tuple(places) for _, places in outcome.values()}) > 1
    assert all(len(set(places)) > 1 for _, places in outcome.values())
    assert len(set(cash(1, 1)[0]["Tuned"])) > 3


def folder_bot(rng):
    return lambda view: ((Action.CHECK, 0) if view.legal.can_check else (Action.FOLD, 0))


def test_a_game_stopped_with_the_chip_lead_tied_is_a_draw_with_workers_too():
    results = Simulation([("A", folder_bot), ("B", folder_bot)], 100, 1, 2, max_hands=2,
                         workers=1).run(3)
    assert results.draws == 3
    assert all(record.wins == 0 for record in results.records.values())


def test_saving_histories_with_workers_changes_no_results():
    plain = Simulation(MIXED, 30, 1, 2, max_hands=60, rng=random.Random(1), workers=2).run(8)
    assert {name: (r.wins, r.places) for name, r in plain.records.items()} == tournament(1, 2)[0]
    plain_cash = CashSimulation(HEADS_UP, 100, 1, 2, rng=random.Random(1), workers=1).run(12)
    assert {name: r.deals for name, r in plain_cash.records.items()} == cash(1, 1)[0]


def test_histories_from_workers_read_back_in_order():
    _, _, _, hands, _, text = tournament(4, 2)
    records = list(read_records(io.StringIO(text)))
    starts = [r for r in records if r["type"] == "match"]
    assert [r["match"] for r in starts] == list(range(1, 9))
    # The seating still rotates game by game.
    assert [r["players"][0] for r in starts] == [name for name, _ in MIXED] * 2
    assert sum(r["type"] == "hand" for r in records) == hands
    assert sum(r["type"] == "match_over" for r in records) == 8
    _, cash_hands, _, cash_text = cash(4, 2)
    cash_records = list(read_records(io.StringIO(cash_text)))
    assert [r["info"]["deal"] for r in cash_records if r["type"] == "match"] == \
        [deal for deal in range(1, 13) for _ in range(2)]
    assert sum(r["type"] == "hand" for r in cash_records) == cash_hands


def test_each_game_and_deal_depends_only_on_its_own_seed():
    # Why the worker count can't matter: playing one unit alone, from the seed the run drew
    # for it, gives what the whole run gave for it.
    seeds = [random.Random(6).getrandbits(64) for _ in range(5)]
    deal_seatings = (((0, 1), (1, 0)),) * len(seeds)
    whole = _play_deals(_Deals(HEADS_UP, 100, FIXED, deal_seatings, tuple(seeds), False))
    alone = [_play_deals(_Deals(HEADS_UP, 100, FIXED, (seatings,), (seed,), False))[0]
             for seatings, seed in zip(deal_seatings, seeds)]
    assert whole == alone
    seatings = ((0, 1, 2, 3), (1, 2, 3, 0), (3, 1, 0, 2), (2, 0, 3, 1), (0, 1, 2, 3))
    games = _play_games(_Games(MIXED, 30, FIXED, 60, seatings, tuple(seeds), False))
    assert games == [_play_games(_Games(MIXED, 30, FIXED, 60, (seating,), (seed,), False))[0]
                     for seating, seed in zip(seatings, seeds)]


def test_without_workers_nothing_changes_and_agents_still_work():
    seats = [("A", RandomAgent(random.Random(1))), ("B", RandomAgent(random.Random(2)))]
    assert CashSimulation(seats, 50, 1, 2, rng=random.Random(3)).run(3).hands == 6


def shover(view):
    if view.legal.can_raise:
        return Action.RAISE, view.legal.max_raise_to
    return Action.CALL, 0


def ignores_the_table(view):
    return Action.FOLD, 0


@pytest.mark.parametrize("seat, message", [
    (RandomAgent(random.Random(1)), "needs a function building its agent"),
    (shover, "needs a function building its agent"),
    (ignores_the_table, "returned"),
])
def test_workers_need_builders_not_agents(seat, message):
    with pytest.raises(TypeError, match=message):
        CashSimulation([("A", seat), ("B", AGENTS["random"])], 50, 1, 2, workers=1)
    with pytest.raises(TypeError, match=message):
        Simulation([("A", AGENTS["random"]), ("B", seat)], 50, 1, 2, workers=1)


def test_more_than_one_worker_needs_picklable_builders():
    lambda_seats = [("A", lambda rng: RandomAgent(rng)), ("B", AGENTS["random"])]
    with pytest.raises(TypeError, match="picklable"):
        CashSimulation(lambda_seats, 50, 1, 2, workers=2)
    # In this process nothing is sent anywhere, so a lambda is fine.
    assert CashSimulation(lambda_seats, 50, 1, 2, workers=1).run(2).hands == 4


@pytest.mark.parametrize("workers", [0, -1])
def test_workers_must_be_at_least_one(workers):
    with pytest.raises(ValueError, match="at least 1"):
        Simulation(MIXED, 50, 1, 2, workers=workers)


def test_one_worker_plays_in_this_process():
    with worker_pool(1) as pool:
        assert pool is None
    with worker_pool(2) as pool:
        assert pool is not None
        assert pool.submit(sum, [1, 2]).result() == 3
    assert multiprocessing.active_children() == []


def test_workers_really_are_other_processes_and_all_stop_after():
    children = []
    CashSimulation(HEADS_UP, 100, 1, 2, rng=random.Random(1), workers=3).run(
        40, lambda number: children.append(len(multiprocessing.active_children())))
    assert set(children) == {3}
    assert multiprocessing.active_children() == []


def counting_random_agent(rng, path):
    """A random agent that adds a line to path each time one is built: once a seat a deal."""
    with open(path, "a") as file:
        file.write("built\n")
    return RandomAgent(rng)


@pytest.mark.parametrize("error", [KeyboardInterrupt, BrokenPipeError])
def test_an_error_mid_run_cancels_the_queued_deals_and_stops_the_workers(error, tmp_path):
    # Ctrl-C reaches the run as a KeyboardInterrupt, and printing progress into a closed pipe
    # raises BrokenPipeError. 2,000 deals build 4,000 agents, plus one a seat for the check.
    path = tmp_path / "builds.txt"
    build = functools.partial(counting_random_agent, path=str(path))

    def on_deal(number):
        raise error

    simulation = CashSimulation([("A", build), ("B", build)], 100, 1, 2,
                                rng=random.Random(1), workers=2)
    with pytest.raises(error):
        simulation.run(2000, on_deal)
    # The first deal is reported once its job of 20 is read back, and by then one more job has
    # been sent than the window holds. So however slow this process is, at most 7 of the 100
    # jobs were ever sent, and the rest never ran.
    window = JOBS_IN_FLIGHT_PER_WORKER * 2
    assert 2 + 2 * DEALS_A_JOB <= len(path.read_text().splitlines()) <= 2 + 2 * DEALS_A_JOB * (window + 1)
    assert multiprocessing.active_children() == []


class CountingPool:
    """Stands in for a process pool, running each job as it's sent, and counts the jobs sent."""

    def __init__(self):
        self.sent = 0

    def submit(self, function, argument):
        self.sent += 1
        future = Future()
        future.set_result(function(argument))
        return future


@pytest.mark.parametrize("workers", [1, 2, 8])
def test_only_a_few_jobs_a_worker_are_in_flight_and_read_ones_are_let_go(workers):
    pool = CountingPool()
    window = JOBS_IN_FLIGHT_PER_WORKER * workers
    results = _in_order(pool, workers, Payload, range(100))
    alive = []
    for read, result in enumerate(results, start=1):
        assert result.job == read - 1
        # Sent but not yet read back: never more than the window.
        assert pool.sent - read <= window
        alive.append(weakref.ref(result))
        del result
        gc.collect()
        # Nothing keeps a result once it's been read and the next is asked for: only the one
        # just handed over can still be alive.
        assert all(ref() is None for ref in alive[:-1])
    assert pool.sent == 100


class Payload:
    """A job's result that can be watched with weakref."""

    def __init__(self, job):
        self.job = job


def cheater(rng):
    return lambda view: (Action.RAISE, 0)


def make_cheater(rng):
    return cheater(rng)


def test_an_error_in_a_worker_comes_back_and_stops_the_workers():
    simulation = Simulation([("A", make_cheater), ("B", AGENTS["random"])], 50, 1, 2,
                            rng=random.Random(1), workers=2)
    with pytest.raises(IllegalActionError, match="tried to raise 0"):
        simulation.run(30)
    assert multiprocessing.active_children() == []


def test_independent_seeding_is_pinned():
    # Recorded when workers were added. A change here changes every seeded run with workers,
    # so make it on purpose. The default without workers is pinned in test_hand_strength_agent.
    # The tournament was recorded again when heads-up play started giving the button to the
    # last big blind, and folded small blinds started getting back what a short all-in big
    # blind couldn't win. Cash deals don't change: each is one hand from full stacks.
    assert cash(1, 1)[0]["Tuned"] == [0.0, 0.75, -24.75, 7.0, -0.25, 0.75, -0.25, -1.0, 0.75,
                                      -0.25, 0.0, 0.0]
    assert cash(3, 1, duplicate=False)[0]["Tuned"] == [-9.0, 0.5, 1.0, 0.5, -1.0, 0.5, -0.5,
                                                       0.5, -1.0, 0.5, 4.5, 0.5]
    outcome, _, _, hands, _, _ = tournament(1, 1)
    assert outcome == {"Tuned": (3, [4, 2, 1, 1, 4, 4, 1, 2]),
                       "Tight": (2, [3, 1, 4, 2, 2, 2, 2, 1]),
                       "Random": (1, [1, 3, 2, 4, 3, 3, 3, 3]),
                       "Aggressive": (2, [2, 4, 3, 3, 1, 1, 4, 4])}
    assert hands == 184


def test_a_deals_replays_get_the_same_cards_from_each_seat():
    records = list(read_records(io.StringIO(cash(5, 2, seats=MIXED[:3])[3])))
    hands = [r for r in records if r["type"] == "hand"]
    for deal in range(12):
        replays = hands[3 * deal:3 * deal + 3]
        assert len({str([seat["cards"] for seat in hand["seats"]]) for hand in replays}) == 1
    assert len({str(hand["seats"][0]["cards"]) for hand in hands}) > 1


CHEAP = [("Random", AGENTS["random"]), ("Calling", AGENTS["calling"]),
         ("Aggressive", AGENTS["aggressive"])]


def test_jobs_of_many_games_or_deals_give_the_same_results():
    # With more than eight deals a worker, a job holds several of them, numbered on from the
    # job's first, so the split itself has to keep every deal. Games go one a job.
    def run(workers):
        file = io.StringIO()
        games = Simulation(CHEAP, 20, 1, 2, max_hands=40, rng=random.Random(8),
                           history=HandHistoryWriter(file), workers=workers).run(60)
        deals = CashSimulation(CHEAP, 50, 1, 2, rng=random.Random(9), workers=workers).run(150)
        return ({name: r.places for name, r in games.records.items()}, games.hands,
                {name: r.deals for name, r in deals.records.items()}, deals.hands,
                file.getvalue())

    one = run(1)
    assert run(2) == one
    assert run(3) == one
    assert len(one[0]["Random"]) == 60 and len(one[2]["Random"]) == 150


def test_jobs_cover_every_unit_once_in_order_and_stay_short():
    rng = random.Random(1)
    expected = random.Random(1)
    jobs = list(_jobs(rng, 100_003, 8, DEALS_A_JOB))
    assert [seed for job in jobs for seed in job] == [expected.getrandbits(64) for _ in range(100_003)]
    assert max(map(len, jobs)) == DEALS_A_JOB == 20
    assert len(jobs[-1]) == 3
    assert [len(job) for job in _jobs(rng, 160, 2, DEALS_A_JOB)] == [10] * 16
    assert all(len(job) == 1 for job in _jobs(rng, 50, 1, DEALS_A_JOB))
    assert all(len(job) == GAMES_A_JOB == 1 for job in _jobs(rng, 500, 8, GAMES_A_JOB))


def test_seed_batches_only_draw_as_needed_and_carry_duplicates_across_jobs():
    rng = random.Random(42)
    expected = random.Random(42)
    jobs = _jobs(rng, 300_000, 2, 2, repeats=3)
    assert rng.getstate() == expected.getstate()
    first = expected.getrandbits(64)
    assert next(jobs) == (first, first)
    assert rng.getstate() == expected.getstate()
    assert next(jobs) == (first, expected.getrandbits(64))
    assert rng.getstate() == expected.getstate()


@pytest.mark.parametrize("kind", [Simulation, CashSimulation])
@pytest.mark.parametrize("workers", [None, 1, 2])
def test_invalid_run_counts_leave_the_random_source_alone(kind, workers):
    rng = random.Random(85)
    seats = HEADS_UP if workers else [(name, build(rng)) for name, build in HEADS_UP]
    simulation = kind(seats, 30, schedule=FIXED, rng=rng, workers=workers, seating="mixed")
    before = rng.getstate()
    for count, error in [(-1, ValueError), (False, TypeError), (True, TypeError),
                         (1.0, TypeError), (2.5, TypeError)]:
        with pytest.raises(error):
            simulation.run(count, lambda *_: pytest.fail("reported progress"))
        assert rng.getstate() == before

    class Zero:
        def __index__(self):
            return 0

    assert simulation.run(Zero()).hands == 0
