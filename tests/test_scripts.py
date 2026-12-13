"""The hand-run scripts that write files: every setting is checked before an output file is
touched, and a run that fails part way leaves the old file as it was. The scripts themselves
are left out of coverage, but these run them."""
import os
import sys
import pytest
import benchmark
import benchmarking
import simulate
from benchmarking import Matchup

OLD = b"the last run's history\n"


def run(script, monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", [script.__name__, *args])
    script.main()


@pytest.fixture
def old_file(tmp_path):
    path = tmp_path / "out.jsonl"
    path.write_bytes(OLD)
    return path


def unchanged(path):
    """The old file is there as it was, with nothing left beside it."""
    return path.read_bytes() == OLD and os.listdir(path.parent) == [path.name]


@pytest.mark.parametrize("args, message", [
    # Codex's case: no chips used to empty the file, then crash.
    (["--chips", "0"], "--chips must be at least 1"),
    (["--chips", "-5"], "--chips must be at least 1"),
    (["--max-hands", "0"], "--max-hands must be at least 1"),
    (["-g", "0"], "--games must be at least 1"),
    (["--hands", "0"], "--hands must be at least 1"),
    (["--workers", "0"], "--workers must be at least 1"),
    (["--agents", "random"], "need 2 to 8 agents"),
    (["--levels", "1/2,2/4", "--hands-per-level", "0"], "hands_per_level must be at least 1"),
    (["--levels", "2/1"], "The small blind must be at least 1 and no more than the big blind"),
    (["--big-blind-ante"], "--big-blind-ante needs a level with an ante"),
    (["--hands", "5", "--levels", "1/2,2/4"], "--levels can only have one"),
])
def test_simulate_checks_every_setting_before_touching_the_history(args, message, old_file,
                                                                   monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run(simulate, monkeypatch, *args, "--history", str(old_file))
    assert message in capsys.readouterr().err
    assert unchanged(old_file)


def test_simulate_refuses_a_history_it_couldnt_write(tmp_path, monkeypatch, capsys):
    for path, message in [("", "no file was named"), (str(tmp_path), "is a folder")]:
        with pytest.raises(SystemExit):
            run(simulate, monkeypatch, "--history", path, "-g", "1")
        error = capsys.readouterr().err
        assert "can't save --history: " in error and message in error
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("hands", [False, True], ids=["games", "deals"])
def test_simulate_leaves_the_old_history_if_a_run_fails_part_way(hands, old_file, monkeypatch):
    kind = simulate.CashSimulation if hands else simulate.Simulation
    real_run = kind.run

    def fail(self, count, on_each=None):
        real_run(self, 1)
        raise KeyboardInterrupt

    monkeypatch.setattr(kind, "run", fail)
    with pytest.raises(KeyboardInterrupt):
        run(simulate, monkeypatch, *(["--hands", "3"] if hands else ["-g", "3"]), "--history",
            str(old_file), "--seed", "1")
    assert unchanged(old_file)


def test_simulate_replaces_the_history_once_the_run_is_over(old_file, monkeypatch):
    run(simulate, monkeypatch, "-g", "2", "--seed", "1", "--history", str(old_file))
    text = old_file.read_text()
    assert text.startswith('{"type":"match"') and text.count('"type":"match"') == 2
    assert os.listdir(old_file.parent) == [old_file.name]


TINY = (Matchup("heads-up vs random", ("random",), 4, 1),)


def tiny_benchmark(bot, name, workers=1, suite=None, on_matchup=None):
    return benchmarking.run_benchmark(bot, name, workers, TINY, on_matchup)


def test_benchmark_checks_its_settings_before_touching_the_json(old_file, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run(benchmark, monkeypatch, "--workers", "0", "--json", str(old_file))
    assert "--workers must be at least 1" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run(benchmark, monkeypatch, "--json", "")
    assert "can't save --json: no file was named" in capsys.readouterr().err
    assert unchanged(old_file)


def test_benchmark_leaves_the_old_json_if_the_run_fails(old_file, monkeypatch):
    def fail(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(benchmark, "run_benchmark", fail)
    with pytest.raises(KeyboardInterrupt):
        run(benchmark, monkeypatch, "--json", str(old_file))
    assert unchanged(old_file)


def test_benchmark_leaves_the_old_json_if_writing_fails_part_way(old_file, monkeypatch):
    # Text UTF-8 can't encode fails once writing has begun, as a full disk would.
    class Unwritable:
        def report(self):
            return ""

        def to_json(self):
            return '{"bot": "tuned", "note": "\ud800"}'

    monkeypatch.setattr(benchmark, "run_benchmark", lambda *args, **kwargs: Unwritable())
    with pytest.raises(UnicodeEncodeError):
        run(benchmark, monkeypatch, "--json", str(old_file))
    assert unchanged(old_file)


def test_benchmark_replaces_the_json_once_the_run_is_over(old_file, monkeypatch):
    monkeypatch.setattr(benchmark, "run_benchmark", tiny_benchmark)
    run(benchmark, monkeypatch, "--json", str(old_file))
    expected = tiny_benchmark(benchmark.AGENTS["tuned"], "tuned").to_json()
    assert old_file.read_text() == expected
    assert os.listdir(old_file.parent) == [old_file.name]
