import functools
import multiprocessing
import pickle
import random
from concurrent.futures import Future
import pytest
from agents import AGENTS
from game import Action
from hand_strength_agent import HandStrengthAgent
from tuning import Parameter, Trial, Tuner, _Results, make_strength_agent


def shover(view):
    if view.legal.can_raise:
        return Action.RAISE, view.legal.max_raise_to
    return Action.CALL, 0


def folder(view):
    return (Action.CHECK, 0) if view.legal.can_check else (Action.FOLD, 0)


def make_agent(settings, rng):
    """Folds at level 0 and shoves from level 1 up, so raising the level to 1 always wins."""
    return shover if settings["level"] >= 1 else folder


def run(start, rounds, parameter=Parameter("level", 1, 0, 1)):
    trials = []
    tuner = Tuner(make_agent, [parameter], deals=10, rng=random.Random(0))
    return tuner.tune(start, rounds, trials.append), trials


def test_keeps_a_change_that_wins_and_stops_when_nothing_helps():
    tuned, trials = run({"level": 0}, rounds=5)
    assert tuned == {"level": 1}
    # Round 1 keeps level 1. Round 2 can't go above the high of 1, tries 0, loses and stops.
    assert [(t.round, t.settings, t.accepted) for t in trials] == [
        (1, {"level": 1}, True),
        (2, {"level": 0}, False),
    ]
    assert trials[1].bb_per_100 < 0


def test_stops_after_the_last_round_even_while_improving():
    tuned, trials = run({"level": 0}, rounds=1, parameter=Parameter("level", 1, 0, 5))
    assert tuned == {"level": 1}
    assert len(trials) == 1


def test_a_tie_is_not_an_improvement():
    # Two folders just trade blinds, so neither direction ever wins.
    tuned, trials = run({"level": -3}, rounds=3, parameter=Parameter("level", 1, -5, -1))
    assert tuned == {"level": -3}
    assert [t.settings["level"] for t in trials] == [-2, -4]
    assert not any(t.accepted for t in trials)


def test_steps_do_not_drift():
    _, trials = run({"level": 0.7}, rounds=1, parameter=Parameter("level", 0.1, 0, 0.95))
    assert [t.settings["level"] for t in trials] == [0.8, 0.6]


def test_a_trial_is_accepted_only_beyond_the_margin():
    assert Trial(1, {}, 10.0, 5.0).accepted
    assert not Trial(1, {}, 10.0, 10.0).accepted
    assert not Trial(1, {}, -10.0, 5.0).accepted


def test_compare_works_without_a_seed():
    trial = Tuner(make_agent, [], deals=4).compare(3, {"level": 1}, {"level": 0})
    assert trial.round == 3
    assert trial.accepted


def test_tunes_without_reporting_trials():
    tuner = Tuner(make_agent, [Parameter("level", 1, 0, 1)], deals=4, rng=random.Random(1))
    assert tuner.tune({"level": 0}, rounds=2) == {"level": 1}


def calling(rng):
    return lambda view: (Action.CALL, 0) if view.legal.can_call else (Action.CHECK, 0)


def test_head_to_head_is_scored_even_without_a_pool():
    trial = Tuner(make_agent, [], deals=4, rng=random.Random(2)).compare(1, {"level": 1}, {"level": 0})
    assert list(trial.by_opponent) == ["head-to-head"]
    assert trial.by_opponent["head-to-head"] == trial.bb_per_100


def test_pool_edge_is_how_many_more_chips_the_challenger_wins_on_the_same_deals():
    # Against a folder, folding just trades blinds while shoving steals them, so the shover
    # gains in the pool too. The overall edge averages head-to-head and the pool.
    tuner = Tuner(make_agent, [], deals=10, opponents={"folder": lambda rng: folder},
                  rng=random.Random(3))
    trial = tuner.compare(1, {"level": 1}, {"level": 0})
    assert trial.by_opponent["folder"] > 0
    assert trial.bb_per_100 == pytest.approx(sum(trial.by_opponent.values()) / 2)
    assert trial.accepted


def test_deals_can_be_played_with_an_ante():
    def edge(**antes):
        tuner = Tuner(make_agent, [], deals=10, opponents={"folder": lambda rng: folder},
                      rng=random.Random(3), **antes)
        return tuner.compare(1, {"level": 1}, {"level": 0}).by_opponent["folder"]

    # Heads-up against a folder, shoving wins the big blind from the button and the small blind
    # from the big blind, 3 chips over 2 hands at blinds of 1 and 2, where folding breaks even.
    assert edge() == pytest.approx(75)
    # Each player's ante adds the folder's to both, and a big blind ante adds it when the
    # folder is the big blind.
    assert edge(ante=1) == pytest.approx(125)
    assert edge(ante=1, big_blind_ante=True) == pytest.approx(100)
    with pytest.raises(ValueError, match="A big blind ante needs an ante"):
        Tuner(make_agent, [], deals=1, big_blind_ante=True)


def test_a_change_that_only_beats_itself_can_be_outweighed_by_the_pool():
    # Shoving beats folding heads-up, but a calling station takes the shover's whole stack
    # whenever it has the better hand, so shoving can lose overall once the pool is counted.
    tuner = Tuner(make_agent, [], deals=200, opponents={"calling": calling},
                  rng=random.Random(4))
    trial = tuner.compare(1, {"level": 1}, {"level": 0})
    assert trial.by_opponent["head-to-head"] > 0
    assert set(trial.by_opponent) == {"head-to-head", "calling"}
    assert trial.bb_per_100 == pytest.approx(sum(trial.by_opponent.values()) / 2)


# Workers. Spawned workers import what they run by name, so the agents and opponents here are
# top-level functions, not lambdas.

def folding_opponent(rng):
    return folder


def strength_tuner(seed, workers):
    parameters = [Parameter("preflop_raise", 2, 5, 20), Parameter("preflop_call", 3, -1, 20),
                  Parameter("call_margin", 0.1, -0.2, 0.5)]
    opponents = {"random": AGENTS["random"], "aggressive": AGENTS["aggressive"]}
    return Tuner(functools.partial(make_strength_agent, samples=3), parameters, 25, opponents,
                 rng=random.Random(seed), workers=workers)


STRENGTH_START = {"preflop_raise": 10, "preflop_call": 7, "call_margin": 0.0}


def strength_trials(workers):
    trials = []
    children = []

    def on_trial(trial):
        trials.append(trial)
        children.append(len(multiprocessing.active_children()))

    tuned = strength_tuner(7, workers).tune(STRENGTH_START, 3, on_trial)
    # With more than one worker, the trials really are played in that many other processes,
    # and they're all gone once tune returns.
    assert set(children) == ({0} if workers == 1 else {workers})
    assert multiprocessing.active_children() == []
    return tuned, trials


def test_seed_7_keeps_changes_part_way_through_rounds():
    # The premise of the next test: trials are kept with more of their round still to come,
    # so workers that started those later trials early have to throw them away.
    _, trials = strength_trials(1)
    kept = [index for index, trial in enumerate(trials) if trial.accepted]
    assert [trials[index].round for index in kept] == [1, 2]
    for index in kept:
        assert trials[index + 1].round == trials[index].round
    assert len(trials) == 17


@pytest.mark.parametrize("workers", [2, 3])
def test_workers_give_exactly_the_same_trials_as_one(workers):
    assert strength_trials(workers) == strength_trials(1)


def test_compare_with_workers_gives_the_same_trial():
    challenger = {**STRENGTH_START, "preflop_raise": 12}
    assert (strength_tuner(3, 3).compare(1, challenger, STRENGTH_START)
            == strength_tuner(3, 1).compare(1, challenger, STRENGTH_START))


def test_workers_with_the_toy_agent_skip_a_kept_change_s_down_step_too():
    # Raising the level to 1 is kept on its up step, so its down step is never tried.
    def run_with(workers):
        trials = []
        tuner = Tuner(make_agent, [Parameter("level", 1, 0, 1), Parameter("other", 1, 0, 2)],
                      deals=10, opponents={"folder": folding_opponent}, rng=random.Random(5),
                      workers=workers)
        return tuner.tune({"level": 0, "other": 1}, 3, trials.append), trials

    tuned, trials = run_with(1)
    assert tuned["level"] == 1
    assert [(t.round, t.settings["level"], t.settings["other"]) for t in trials][:3] == [
        (1, 1, 1), (1, 1, 2), (1, 1, 0)]
    assert run_with(2) == (tuned, trials)


def test_workers_must_be_at_least_one():
    with pytest.raises(ValueError, match="at least 1"):
        Tuner(make_agent, [], deals=1, workers=0)


def test_make_strength_agent_builds_with_the_settings_and_samples():
    agent = make_strength_agent({"preflop_raise": 12}, random.Random(1), samples=7)
    assert isinstance(agent, HandStrengthAgent)
    assert (agent._preflop_raise, agent._samples) == (12, 7)
    assert make_strength_agent({}, random.Random(1))._samples == 100


def test_what_tune_py_sends_to_workers_can_be_pickled():
    maker = functools.partial(make_strength_agent, samples=5)
    assert pickle.loads(pickle.dumps(maker))({}, random.Random(1))._samples == 5
    for name, build in AGENTS.items():
        assert type(pickle.loads(pickle.dumps(build))(random.Random(1))) is type(build(random.Random(1)))


class InlinePool:
    """Stands in for a process pool, running each run as it's submitted, and counts them."""

    def __init__(self):
        self.submitted = 0

    def submit(self, function, argument):
        self.submitted += 1
        future = Future()
        future.set_result(function(argument))
        return future


def test_workers_start_every_trial_left_in_the_round_before_reading_the_first():
    tuner = strength_tuner(7, 2)
    pool = tuner._pool = InlinePool()
    submitted_at_each_trial = []
    tuner._tune(STRENGTH_START, 1, lambda trial: submitted_at_each_trial.append(pool.submitted))
    # Three parameters, up and down, with 5 runs a trial: head-to-head and two opponents twice.
    # The first trial kept is the fourth, so the last two are started again from the new best.
    assert submitted_at_each_trial[:4] == [6 * 5] * 4
    assert submitted_at_each_trial[4:] == [8 * 5] * (len(submitted_at_each_trial) - 4)


def test_cancelling_drops_runs_that_have_not_started():
    class PendingPool:
        def submit(self, function, argument):
            return Future()

    results = _Results([None, None], PendingPool())
    results.cancel()
    assert all(future.cancelled() for future in results._futures)


class LazyFuture:
    """A run that's only played when its result is asked for, and remembers being cancelled."""

    def __init__(self, function, argument):
        self._function, self._argument = function, argument
        self.played = self.cancelled = False

    def result(self):
        self.played = True
        return self._function(self._argument)

    def cancel(self):
        self.cancelled = True
        return True


def test_a_kept_trial_cancels_the_runs_started_for_the_trials_it_replaces():
    futures = []

    class LazyPool:
        def submit(self, function, argument):
            futures.append(LazyFuture(function, argument))
            return futures[-1]

    tuner = strength_tuner(7, 2)
    tuner._pool = LazyPool()
    tuner._tune(STRENGTH_START, 1, None)
    # Round 1 keeps its fourth trial, so the two trials planned after it from the old best are
    # cancelled, 5 runs each, and never played. Every other run is played.
    assert [f.cancelled for f in futures] == [False] * 20 + [True] * 10 + [False] * 10
    assert [f.played for f in futures] == [True] * 20 + [False] * 10 + [True] * 10


def counting_strength_agent(settings, rng, path):
    """A strength agent that adds a line to path each time one is built, so a test can count
    the runs worker processes played: each trial here builds six."""
    with open(path, "a") as file:
        file.write("built\n")
    return make_strength_agent(settings, rng, samples=3)


@pytest.mark.parametrize("error", [KeyboardInterrupt, BrokenPipeError])
def test_an_error_mid_tune_cancels_the_queued_runs_and_stops_the_workers(error, tmp_path):
    # Ctrl-C reaches tune as a KeyboardInterrupt, and on_trial printing into a closed pipe
    # raises BrokenPipeError. Round 1 starts six trials, 36 agent builds in all.
    path = tmp_path / "builds.txt"
    tuner = strength_tuner(7, 2)
    tuner._make_agent = functools.partial(counting_strength_agent, path=str(path))

    def on_trial(trial):
        raise error

    with pytest.raises(error):
        tuner.tune(STRENGTH_START, 3, on_trial)
    # The first trial was played to raise the error, and the runs still queued weren't.
    assert 6 <= len(path.read_text().splitlines()) < 36
    assert multiprocessing.active_children() == []
