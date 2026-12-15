import functools
import inspect
import json
import math
import os
import random
import sys
import pytest
import benchmarking
from agents import AGENTS, BOTS, Bot
from benchmarking import (BIG_BLIND, BOT_SEAT, SMALL_BLIND, STARTING_CHIPS, SUITE, SUITE_VERSION,
                          BenchmarkResult, Matchup, MatchupResult, describe_bot,
                          json_path_problem, run_benchmark)
from game import Action
from hand_strength_agent import HandStrengthAgent
from simulation import CashSimulation


def test_the_suite_is_pinned():
    # Changing any of this changes every score, and so does changing how an opponent plays,
    # which the next two tests pin. Bump SUITE_VERSION and update these tests with it.
    assert SUITE_VERSION == 2
    assert (STARTING_CHIPS, SMALL_BLIND, BIG_BLIND, BOT_SEAT) == (100, 1, 2, "Bot")
    assert [(m.name, m.opponents, m.deals, m.seed) for m in SUITE] == [
        ("heads-up vs random", ("random",), 10_000, 501),
        ("heads-up vs calling", ("calling",), 10_000, 502),
        ("heads-up vs aggressive", ("aggressive",), 10_000, 503),
        ("heads-up vs strength", ("strength",), 10_000, 504),
        ("heads-up vs tight", ("tight",), 10_000, 505),
        ("heads-up vs tuned", ("tuned",), 10_000, 506),
        ("six-handed table", ("random", "calling", "aggressive", "tight", "tuned"), 5_000, 507),
    ]


STRENGTH_DEFAULTS = {"preflop_raise": 10, "preflop_call": 7, "postflop_raise": 0.75,
                     "call_margin": 0.0, "raise_size": 1.0, "raiser_floor": -1, "samples": 100}


def test_every_opponents_agent_and_settings_are_pinned():
    opponents = {opponent for m in SUITE for opponent in m.opponents}
    assert {name: describe_bot(name) for name in sorted(opponents)} == {
        "aggressive": {"agent": "AggressiveAgent", "settings": {}},
        "calling": {"agent": "CallingStationAgent", "settings": {}},
        "random": {"agent": "RandomAgent", "settings": {}},
        "strength": {"agent": "HandStrengthAgent", "settings": STRENGTH_DEFAULTS},
        "tight": {"agent": "HandStrengthAgent",
                  "settings": {**STRENGTH_DEFAULTS, "preflop_raise": 8, "preflop_call": 8}},
        "tuned": {"agent": "HandStrengthAgent",
                  "settings": {**STRENGTH_DEFAULTS, "preflop_call": 3, "postflop_raise": 0.65,
                               "call_margin": 0.05, "raise_size": 1.75}},
    }


class Sized:
    """An agent with settings, for the tests below to build in different ways."""

    def __init__(self, size, rng=None, style="plain"):
        self._size = size
        self._rng = rng
        self._style = style

    def __call__(self, view):
        return Action.FOLD, 0


def _sized_inside_a_function(rng):
    return Sized(4, rng, style="bold")


def _strength_inside_a_function(rng):
    return HandStrengthAgent(rng, preflop_call=3)


@pytest.mark.parametrize("build, described", [
    # Positional and keyword arguments to a partial.
    (functools.partial(Sized, 4, style="bold"), ("Sized", {"size": 4, "style": "bold"})),
    # Settings passed inside a function builder, which a partial's keywords don't show.
    (_sized_inside_a_function, ("Sized", {"size": 4, "style": "bold"})),
    (_strength_inside_a_function,
     ("HandStrengthAgent", {**STRENGTH_DEFAULTS, "preflop_call": 3})),
])
def test_settings_are_described_however_the_builder_passes_them(monkeypatch, build, described):
    monkeypatch.setitem(BOTS, "built", Bot("Built in some way.", build))
    agent, settings = described
    assert describe_bot("built") == {"agent": agent, "settings": settings}
    # In the order the class takes them, so the JSON's bytes don't depend on the builder.
    assert list(describe_bot("built")["settings"]) == list(settings)


class Forgetful:
    """Keeps its setting under another name, so describe_bot can't find it."""

    def __init__(self, rng=None, size=3):
        self.size = size

    def __call__(self, view):
        return Action.FOLD, 0


def test_an_agent_that_doesnt_keep_its_settings_cant_be_described(monkeypatch):
    monkeypatch.setitem(BOTS, "forgetful", Bot("Forgets.", Forgetful))
    with pytest.raises(TypeError, match="Can't describe forgetful: its Forgetful takes size but "
                                        "doesn't keep it as _size"):
        describe_bot("forgetful")


class Picky:
    """Keeps a setting JSON can't save."""

    def __init__(self, rng=None, hands=frozenset({"AA"})):
        self._hands = hands

    def __call__(self, view):
        return Action.FOLD, 0


@pytest.mark.parametrize("build, message", [
    (Picky, r"Can't describe picky: its hands, frozenset\(\{'AA'\}\), isn't something JSON "
            r"can save"),
    (functools.partial(Picky, hands=math.nan), "Can't describe picky: its hands, nan, isn't"),
])
def test_an_agent_with_a_setting_json_cant_save_cant_be_described(monkeypatch, build, message):
    monkeypatch.setitem(BOTS, "picky", Bot("Picky.", build))
    with pytest.raises(TypeError, match=message):
        describe_bot("picky")


@pytest.mark.parametrize("name", list(BOTS))
def test_each_bot_lists_every_setting_it_is_built_with(name):
    # Bot.settings are what a bot passes beyond its class's defaults, so with the defaults
    # they're everything describe_bot finds in the built agent, and nothing is set elsewhere.
    kind = type(BOTS[name].build(random.Random(0)))
    defaults = {parameter.name: parameter.default
                for parameter in inspect.signature(kind).parameters.values()
                if parameter.name != "rng"}
    assert describe_bot(name)["settings"] == {**defaults, **BOTS[name].settings}


@pytest.mark.parametrize("kind, bb_per_100", [
    ("random", -570.625), ("calling", -360.0), ("aggressive", 593.125), ("strength", 186.875),
    ("tight", 126.25), ("tuned", 741.875),
])
def test_every_opponent_plays_as_pinned(kind, bb_per_100):
    # A short seeded game against the random bot, to catch a change in how an opponent plays
    # that its settings don't show, such as a change to its code.
    results = CashSimulation([("A", AGENTS[kind]), ("B", AGENTS["random"])], 100, 1, 2,
                             rng=random.Random(77), workers=1).run(40)
    assert round(results.records["A"].bb_per_100, 6) == bb_per_100


def test_the_suite_only_uses_registered_opponents_and_different_seeds():
    assert all(opponent in AGENTS for m in SUITE for opponent in m.opponents)
    assert len({m.seed for m in SUITE}) == len(SUITE)
    assert len({m.name for m in SUITE}) == len(SUITE)


# A small suite, so the tests run in a moment. It has a heads-up matchup and a table, like the
# real one.
SMALL = (Matchup("heads-up vs tight", ("tight",), 60, 11),
         Matchup("three-handed table", ("random", "calling"), 30, 12))


def test_a_benchmark_plays_each_matchup_like_a_seeded_cash_simulation():
    result = run_benchmark(AGENTS["tuned"], "tuned", suite=SMALL)
    assert result.bot == "tuned"
    assert [r.matchup for r in result.results] == list(SMALL)
    for r in result.results:
        seats = ([(BOT_SEAT, AGENTS["tuned"])]
                 + [(opponent, AGENTS[opponent]) for opponent in r.matchup.opponents])
        played = CashSimulation(seats, 100, 1, 2, rng=random.Random(r.matchup.seed),
                                workers=1).run(r.matchup.deals)
        assert r.hands == played.hands == r.matchup.deals * len(seats)
        assert (r.bb_per_100, r.margin) == (played.records[BOT_SEAT].bb_per_100,
                                            played.records[BOT_SEAT].margin)
        assert r.others == {name: played.records[name].bb_per_100 for name in r.matchup.opponents}


def test_every_worker_count_gives_the_same_score_and_the_same_json():
    one = run_benchmark(AGENTS["tuned"], "tuned", 1, SMALL)
    assert run_benchmark(AGENTS["tuned"], "tuned", 2, SMALL) == one
    assert run_benchmark(AGENTS["tuned"], "tuned", 3, SMALL).to_json() == one.to_json()


def test_the_small_suite_score_is_pinned():
    # Recorded when the benchmark was added, so a change to how it plays or scores shows up,
    # and again when ties were split between every hand in them, which changed the
    # three-handed table.
    result = run_benchmark(AGENTS["tuned"], "tuned", suite=SMALL)
    assert [round(r.bb_per_100, 6) for r in result.results] == [60.833333, 223.333333]
    assert round(result.score, 6) == 142.083333


def test_a_bot_passed_in_is_scored_too():
    looser = functools.partial(HandStrengthAgent, preflop_call=3)
    loose = run_benchmark(looser, "looser strength", 2, SMALL)
    assert loose.bot == "looser strength"
    assert loose.score != run_benchmark(AGENTS["strength"], "strength", 1, SMALL).score


def test_the_score_is_the_mean_and_the_margins_add_in_quadrature():
    def matchup_result(bb, margin):
        return MatchupResult(SMALL[0], 10, bb, margin)

    result = BenchmarkResult("x", (matchup_result(30.0, 3.0), matchup_result(-10.0, 4.0)), 1)
    assert result.score == 10.0
    assert result.margin == 2.5
    assert BenchmarkResult("x", (matchup_result(5.0, 2.0),)).margin == 2.0


def test_the_json_holds_everything_needed_to_compare_runs():
    result = run_benchmark(AGENTS["tuned"], "tuned", suite=SMALL)
    data = json.loads(result.to_json())
    assert result.to_json().endswith("}\n")
    # A suite other than SUITE has no version, so its scores aren't taken for official ones.
    assert data["suite"] is None and result.suite_version is None
    assert data["bot"] == "tuned"
    assert (data["score"], data["margin"]) == (result.score, result.margin)
    assert data["stakes"] == {"starting_chips": 100, "small_blind": 1, "big_blind": 2}
    assert data["matchups"] == [
        {"name": r.matchup.name, "opponents": list(r.matchup.opponents), "deals": r.matchup.deals,
         "opponent_bots": {name: describe_bot(name) for name in r.matchup.opponents},
         "seed": r.matchup.seed, "hands": r.hands, "bb_per_100": r.bb_per_100,
         "margin": r.margin, "others": r.others}
        for r in result.results]


def test_the_report_lists_every_matchup_and_the_overall_score():
    results = (MatchupResult(Matchup("heads-up vs random", ("random",), 100, 1), 200, 12.345, 4.0),
               MatchupResult(Matchup("six-handed table", ("random",) * 5, 50, 2), 300, -2.0, 1.5))
    lines = BenchmarkResult("tuned", results, 1).report().splitlines()
    assert lines[0] == "Benchmark suite 1: tuned"
    assert BenchmarkResult("tuned", results).report().splitlines()[0] == \
        "Benchmark custom suite: tuned"
    assert lines[2].split() == ["Matchup", "Deals", "Hands", "bb/100", "95%", "interval"]
    assert lines[3].split() == ["heads-up", "vs", "random", "100", "200", "+12.3", "+8.3", "to",
                                "+16.3"]
    assert lines[4].split() == ["six-handed", "table", "50", "300", "-2.0", "-3.5", "to", "-0.5"]
    score, margin = (12.345 - 2.0) / 2, math.sqrt(4.0 ** 2 + 1.5 ** 2) / 2
    assert lines[5].split() == ["Overall", "score", "500", f"{score:+.1f}",
                                f"{score - margin:+.1f}", "to", f"{score + margin:+.1f}"]
    # The columns line up.
    assert len({len(line) for line in lines[2:]}) == 1


def test_progress_is_reported_after_each_matchup_in_order():
    seen = []
    result = run_benchmark(AGENTS["random"], "random", suite=SMALL, on_matchup=seen.append)
    assert seen == list(result.results)


def test_an_unknown_opponent_is_refused_before_anything_is_played():
    seen = []
    suite = SMALL + (Matchup("heads-up vs nobody", ("nobody",), 10, 1),)
    with pytest.raises(ValueError, match="nobody"):
        run_benchmark(AGENTS["random"], "random", suite=suite, on_matchup=seen.append)
    assert seen == []


def test_more_than_one_worker_needs_a_picklable_bot():
    with pytest.raises(TypeError, match="picklable"):
        run_benchmark(lambda rng: HandStrengthAgent(rng), "lambda", 2, SMALL)


def test_only_the_official_suite_gets_its_version(monkeypatch):
    # Playing the real suite takes too long here, so the small one stands in for it.
    monkeypatch.setattr(benchmarking, "SUITE", SMALL)
    result = run_benchmark(AGENTS["random"], "random", suite=tuple(SMALL))
    assert result.suite_version == SUITE_VERSION
    assert json.loads(result.to_json())["suite"] == SUITE_VERSION
    assert run_benchmark(AGENTS["random"], "random", suite=SMALL[:1]).suite_version is None


@pytest.mark.parametrize("suite, message", [
    ((), "at least one matchup"),
    (SMALL + (Matchup("one deal", ("random",), 1, 1),), "one deal needs at least 2 deals, got 1"),
    (SMALL + (Matchup("nobody to play", (), 10, 1),), "nobody to play needs 1 to 7 opponents, got 0"),
    (SMALL + (Matchup("crowded", ("random",) * 8, 10, 1),), "crowded needs 1 to 7 opponents, got 8"),
    # Match would refuse these too, but only once the matchups before them had been played.
    (SMALL + (Matchup("pair", ("random", "random"), 10, 1),),
     "pair seats random more than once, but every seat needs a different name"),
    (SMALL + (Matchup("pairs", ("tight", "random", "tight", "calling", "random"), 10, 1),),
     "pairs seats random, tight more than once"),
])
def test_a_suite_that_cant_be_scored_is_refused_before_anything_is_played(suite, message):
    seen = []
    with pytest.raises(ValueError, match=message):
        run_benchmark(AGENTS["random"], "random", suite=suite, on_matchup=seen.append)
    assert seen == []


def test_the_bot_seat_name_cant_be_taken_by_an_opponent(monkeypatch):
    monkeypatch.setitem(AGENTS, BOT_SEAT, AGENTS["random"])
    seen = []
    with pytest.raises(ValueError, match=f"mirror seats {BOT_SEAT} more than once"):
        run_benchmark(AGENTS["random"], "random", suite=SMALL + (
            Matchup("mirror", (BOT_SEAT,), 10, 1),), on_matchup=seen.append)
    assert seen == []


@pytest.mark.parametrize("opponents", [("odd", "calling"), ("calling", "odd")])
@pytest.mark.parametrize("odd", [Forgetful, Picky])
def test_an_opponent_that_cant_be_described_is_refused_before_anything_is_played(monkeypatch,
                                                                                   opponents,
                                                                                   odd):
    # Its result couldn't be saved, so finding out at the end would throw the whole run away.
    monkeypatch.setitem(BOTS, "odd", Bot("Odd.", odd))
    monkeypatch.setitem(AGENTS, "odd", odd)
    seen = []
    with pytest.raises(TypeError, match="Can't describe odd"):
        run_benchmark(AGENTS["random"], "random", suite=SMALL + (
            Matchup("table with odd", opponents, 10, 1),), on_matchup=seen.append)
    assert seen == []


def test_opponents_can_be_given_as_a_list():
    listed = (Matchup("heads-up vs tight", ["tight"], 60, 11),
              Matchup("three-handed table", ["random", "calling"], 30, 12))
    # Kept as a tuple, so the matchup is the same one, and can still be hashed.
    assert listed == SMALL and listed[1].opponents == ("random", "calling")
    assert hash(listed) == hash(SMALL)
    assert run_benchmark(AGENTS["tuned"], "tuned", suite=listed) == \
        run_benchmark(AGENTS["tuned"], "tuned", suite=SMALL)


def test_a_json_path_is_checked_before_a_run(tmp_path):
    assert json_path_problem(str(tmp_path / "result.json")) is None
    assert json_path_problem("result.json") is None
    assert "no folder" in json_path_problem(str(tmp_path / "missing" / "result.json"))
    assert "is a folder" in json_path_problem(str(tmp_path))


@pytest.mark.parametrize("denied, refused", [
    # Making a file needs both write and search (execute) permission on its folder.
    ("folder", os.W_OK), ("folder", os.X_OK),
    # Writing over a file only needs write permission on the file.
    ("file", os.W_OK),
])
def test_permissions_are_checked_before_a_run(tmp_path, monkeypatch, denied, refused):
    # Faked, so this runs anywhere: root and Windows ignore the permission bits the tests
    # below set. Each case takes away one permission from one path.
    path = tmp_path / "result.json"
    if denied == "file":
        path.write_text("{}")
    locked = str(tmp_path if denied == "folder" else path)
    real_access = os.access
    monkeypatch.setattr(os, "access", lambda where, mode: (
        not mode & refused if where == locked else real_access(where, mode)))
    assert json_path_problem(str(path)) == f"{locked} can't be written to"


def test_a_file_can_be_written_over_in_a_folder_that_cant_take_a_new_one(tmp_path, monkeypatch):
    # Faked like the test above. Writing over a file doesn't change its folder, so it only
    # needs write permission on the file.
    path = tmp_path / "result.json"
    path.write_text("{}")
    real_access = os.access
    monkeypatch.setattr(os, "access", lambda where, mode: (
        not mode & os.W_OK if where == str(tmp_path) else real_access(where, mode)))
    assert json_path_problem(str(path)) is None
    assert json_path_problem(str(tmp_path / "new.json")) == f"{tmp_path} can't be written to"


# The tests below set real permission bits, which mean nothing in two cases. The faked test
# above checks the same code there.
not_on_windows = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows has no permission bits for chmod to take away, only a read-only flag that "
           "folders ignore")
not_as_root = pytest.mark.skipif(
    sys.platform != "win32" and os.geteuid() == 0,
    reason="os.access says root can write anywhere, whatever the permission bits say")


@not_on_windows
def test_a_link_is_checked_where_it_leads(tmp_path):
    # Writing through a link makes the file it links to, if it's not there yet, so that's the
    # file and folder that count. Windows needs special permission to make links.
    missing = tmp_path / "missing" / "result.json"
    os.symlink(missing, tmp_path / "lost.json")
    assert json_path_problem(str(tmp_path / "lost.json")) == f"there's no folder {missing.parent}"
    # The premise: writing through it fails.
    with pytest.raises(FileNotFoundError):
        (tmp_path / "lost.json").write_text("{}")
    os.symlink(tmp_path / "new.json", tmp_path / "ahead.json")
    assert json_path_problem(str(tmp_path / "ahead.json")) is None
    (tmp_path / "ahead.json").write_text("{}")
    assert (tmp_path / "new.json").read_text() == "{}"
    assert json_path_problem(str(tmp_path / "ahead.json")) is None
    os.symlink(tmp_path, tmp_path / "folder")
    assert json_path_problem(str(tmp_path / "folder")) == f"{tmp_path / 'folder'} is a folder"


@pytest.mark.parametrize("mode, existing, refused", [
    (0o500, False, True),  # can't be written to, so no file can be made in it
    (0o600, False, True),  # can be written to, but not searched, which making a file also needs
    (0o600, True, True),  # nor can a file already in it be reached to write over
    (0o500, True, False),  # but a file already in it can be written over
])
@not_on_windows
@not_as_root
def test_real_folder_permissions_are_checked_before_a_run(tmp_path, mode, existing, refused):
    locked = tmp_path / "locked"
    locked.mkdir()
    path = locked / "result.json"
    if existing:
        path.write_text("{}")
    os.chmod(locked, mode)
    try:
        # The premise: the file really can or can't be written.
        if refused:
            with pytest.raises(PermissionError):
                path.write_text("{}")
            assert json_path_problem(str(path)) == f"{locked} can't be written to"
        else:
            path.write_text("{}")
            assert json_path_problem(str(path)) is None
    finally:
        os.chmod(locked, 0o700)


@not_on_windows
@not_as_root
def test_a_read_only_file_is_refused(tmp_path):
    read_only = tmp_path / "read-only.json"
    read_only.write_text("{}")
    os.chmod(read_only, 0o400)
    try:
        with pytest.raises(PermissionError):
            read_only.write_text("{}")
        assert json_path_problem(str(read_only)) == f"{read_only} can't be written to"
    finally:
        os.chmod(read_only, 0o600)


def test_paired_benchmark_measures_uncertainty_across_deal_differences():
    import statistics

    result = run_benchmark(AGENTS["random"], "random", suite=SMALL, baseline="calling")
    for row in result.results:
        m = row.matchup
        deals = []
        for bot in ("random", "calling"):
            seats = [(BOT_SEAT, AGENTS[bot])] + [(n, AGENTS[n]) for n in m.opponents]
            run = CashSimulation(seats, 100, 1, 2, workers=1, rng=random.Random(m.seed)).run(m.deals)
            deals.append(run.records[BOT_SEAT].deals)
        changes = [a - b for a, b in zip(*deals)]
        assert row.bb_per_100 == pytest.approx(100 * statistics.mean(changes))
        assert row.margin == pytest.approx(196 * statistics.stdev(changes) / math.sqrt(m.deals))
        assert sum(row.others.values()) == pytest.approx(-row.bb_per_100)
    reverse = run_benchmark(AGENTS["calling"], "calling", 2, SMALL, baseline="random")
    assert reverse.score == -result.score
    assert reverse.margin == result.margin


def test_comparing_a_bot_with_itself_has_zero_margin():
    result = run_benchmark(AGENTS["random"], "random", suite=SMALL, baseline="random")
    assert result.score == result.margin == 0
    assert all(r.margin == r.bb_per_100 == 0 for r in result.results)
    with pytest.raises(ValueError, match="Unknown baseline"):
        run_benchmark(AGENTS["random"], "random", suite=SMALL, baseline="missing")


def test_paired_cli_labels_the_difference(monkeypatch, tmp_path, capsys):
    import benchmark

    path = tmp_path / "comparison.json"
    monkeypatch.setattr(benchmark, "SUITE", SMALL)
    monkeypatch.setattr(sys, "argv", ["benchmark.py", "--bot", "random", "--baseline", "calling",
                                     "--json", str(path)])
    benchmark.main()
    output = capsys.readouterr()
    assert "random minus calling (paired differences)" in output.out
    assert "420 hands" in output.err
    data = json.loads(path.read_text())
    assert data["metric"] == "paired_difference_bb_per_100"
    assert data["baseline"] == "calling" and data["bot"] == "random"
    assert "baseline" not in json.loads(run_benchmark(AGENTS["random"], "random", suite=SMALL).to_json())
