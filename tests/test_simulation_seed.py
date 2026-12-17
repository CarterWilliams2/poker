import sys
import pytest
import simulate


@pytest.mark.parametrize("options", [
    ["--games", "3", "--max-hands", "4"],
    ["--hands", "5", "--workers", "1", "--seating", "mixed"],
])
def test_an_unseeded_run_can_be_replayed(options, monkeypatch, tmp_path, capsys):
    history = tmp_path / "history.jsonl"
    args = ["simulate.py", *options, "--history", str(history)]
    monkeypatch.setattr(sys, "argv", args)
    simulate.main()
    first = capsys.readouterr()
    tape = history.read_bytes()
    assert tape
    flag, seed = first.err.strip().split()[-2:]
    assert flag == "--seed"
    monkeypatch.setattr(sys, "argv", [*args, flag, seed])
    simulate.main()
    second = capsys.readouterr()
    assert second.err == ""
    assert first.out == second.out
    assert tape == history.read_bytes()
