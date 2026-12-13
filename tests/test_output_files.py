import os
import pytest
from output_files import output_path_problem, replacing


def test_a_file_is_only_replaced_once_its_all_written(tmp_path):
    path = tmp_path / "out.txt"
    path.write_text("the old run")
    with replacing(str(path)) as file:
        file.write("the new run\n")
        # Nothing has changed yet, and the new file is hidden beside the old one.
        assert path.read_text() == "the old run"
        [hidden] = [name for name in os.listdir(tmp_path) if name != "out.txt"]
        assert hidden.startswith(".output-") and hidden.endswith(".tmp")
    assert path.read_bytes() == b"the new run\n"
    assert os.listdir(tmp_path) == ["out.txt"]


def test_a_run_that_fails_part_way_leaves_the_old_file(tmp_path):
    path = tmp_path / "out.txt"
    path.write_text("the old run")
    with pytest.raises(KeyboardInterrupt):
        with replacing(str(path)) as file:
            file.write("half a run")
            raise KeyboardInterrupt
    assert path.read_text() == "the old run"
    assert os.listdir(tmp_path) == ["out.txt"]


def test_an_empty_path_is_refused(tmp_path):
    # Which would otherwise name the current folder, and fail only once the run was over.
    assert output_path_problem("") == "no file was named"
    assert output_path_problem(str(tmp_path / "out.txt")) is None


def test_the_message_says_what_writes_first(tmp_path, monkeypatch):
    # A file that could be written over, in a folder that can't take a new one. Faked, so it
    # runs as root too.
    (tmp_path / "out.txt").write_text("the old run")
    monkeypatch.setattr(os, "access", lambda where, mode: where != str(tmp_path))
    assert output_path_problem(str(tmp_path / "out.txt"), "saving") == \
        f"{tmp_path} can't take a new file, which saving writes first"
    assert output_path_problem(str(tmp_path / "out.txt")) == \
        f"{tmp_path} can't take a new file, which writing writes first"


def test_everything_written_is_on_disk_before_the_file_takes_its_place(tmp_path, monkeypatch):
    sizes = []
    real_fsync = os.fsync

    def fsync(handle):
        sizes.append(os.fstat(handle).st_size)
        real_fsync(handle)

    monkeypatch.setattr(os, "fsync", fsync)
    # Small enough to sit in the file's buffer until it's flushed.
    with replacing(str(tmp_path / "out.txt")) as file:
        file.write("the new run\n")
    assert sizes == [len("the new run\n")]
