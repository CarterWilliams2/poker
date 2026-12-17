import sys
from collections import Counter
import pytest
import stress


def test_adjacent_stress_runs_cover_the_same_chunks_as_one_long_run(monkeypatch):
    played = []

    def record(chunks, workers, on_chunk):
        played.append(list(chunks))
        return Counter(hands=1)

    monkeypatch.setattr(stress, "run_stress", record)
    pair = 2 * stress.HANDS_A_CHUNK
    for hands, extra in [(2 * pair + 1, []), (pair, []), (pair + 1, ["--start-chunk", "3"])]:
        monkeypatch.setattr(sys, "argv", ["stress.py", "--seed", "85", "--hands", str(hands), *extra])
        stress.main()
    whole, first, rest = played
    assert len(whole) == 5
    assert first + rest == whole


@pytest.mark.parametrize("number", [-1, 0, sys.maxsize])
def test_invalid_chunk_range_is_rejected(monkeypatch, number, capsys):
    monkeypatch.setattr(sys, "argv", ["stress.py", "--start-chunk", str(number)])
    with pytest.raises(SystemExit) as error:
        stress.main()
    assert error.value.code == 2
    assert "chunk numbers" in capsys.readouterr().err
