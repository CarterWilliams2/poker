import sys
import pytest
import benchmark
from benchmarking import Matchup, run_benchmark

SUITE = (Matchup("first table", ("random",), 3, 1),
         Matchup("second", ("calling",), 4, 2),
         Matchup("third", ("tight", "random"), 5, 3))


def test_selected_matchups_keep_suite_order_and_do_not_double_count(monkeypatch, tmp_path, capsys):
    output = tmp_path / "result.json"
    monkeypatch.setattr(benchmark, "SUITE", SUITE)
    monkeypatch.setattr(sys, "argv", ["benchmark.py", "--matchup", "third", "--matchup",
                                    "first table", "--matchup", "third", "--baseline", "random",
                                    "--json", str(output)])
    benchmark.main()
    expected = run_benchmark(benchmark.AGENTS["tuned"], "tuned", suite=SUITE[::2], baseline="random")
    report = capsys.readouterr()
    assert output.read_text() == expected.to_json()
    assert report.out == expected.report()
    assert "Custom benchmark: tuned minus random, 2 matchups, 42 hands" in report.err


def test_unknown_matchup_preserves_previous_output(monkeypatch, tmp_path):
    output = tmp_path / "result.json"
    output.write_text("previous")
    monkeypatch.setattr(sys, "argv", ["benchmark.py", "--matchup", "unknown", "--json", str(output)])
    with pytest.raises(SystemExit) as error:
        benchmark.main()
    assert error.value.code == 2
    assert output.read_text() == "previous"
