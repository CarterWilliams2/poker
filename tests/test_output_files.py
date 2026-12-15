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


@pytest.mark.skipif(os.name == "nt", reason="Windows needs special permission to make links")
@pytest.mark.parametrize("links", [
    {"out": "out"},
    {"out": "there", "there": "out"},
    {"out": "loop", "loop": "loop"},
], ids=["to itself", "round two links", "into another link's loop"])
def test_a_loop_of_links_is_refused_before_the_run(tmp_path, links):
    # Nothing can be written through one, which would otherwise come out only once the run
    # was over.
    for name, leads_to in links.items():
        (tmp_path / name).symlink_to(tmp_path / leads_to)
    assert output_path_problem(str(tmp_path / "out")) == \
        f"{tmp_path / 'out'} leads round a loop of links, not to a file"
    with pytest.raises(OSError):
        with replacing(str(tmp_path / "out")) as file:
            file.write("the new run")
    assert {path.name: os.readlink(path) for path in tmp_path.iterdir()} == \
        {name: str(tmp_path / leads_to) for name, leads_to in links.items()}


@pytest.mark.skipif(os.name == "nt", reason="Windows needs special permission to make links")
@pytest.mark.parametrize("there_already", [False, True])
@pytest.mark.parametrize("relative", [False, True])
def test_links_that_lead_to_a_file_are_written_through(tmp_path, there_already, relative):
    # One link to another to the file, which needn't be there yet.
    beside = (lambda name: name) if relative else (lambda name: tmp_path / name)
    (tmp_path / "out").symlink_to(beside("between"))
    (tmp_path / "between").symlink_to(beside("file"))
    if there_already:
        (tmp_path / "file").write_text("the old run")
    for name in ["out", "between"]:
        assert output_path_problem(str(tmp_path / name)) is None
    with replacing(str(tmp_path / "out")) as file:
        file.write("the new run")
    assert (tmp_path / "out").is_symlink() and (tmp_path / "between").is_symlink()
    assert not (tmp_path / "file").is_symlink()
    assert (tmp_path / "file").read_text() == "the new run"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
@pytest.mark.parametrize("through_link", [False, True])
def test_an_output_cannot_replace_a_pipe(tmp_path, through_link):
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    target = pipe
    if through_link:
        target = tmp_path / "link"
        target.symlink_to(pipe)
    assert "regular file" in output_path_problem(str(target))
    with pytest.raises(OSError, match="regular file"):
        with replacing(str(target)) as file:
            file.write("new data")
    assert pipe.is_fifo()
    assert target.is_symlink() == through_link
    assert not list(tmp_path.glob(".output-*"))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_pipe_created_during_a_run_is_preserved(tmp_path):
    target = tmp_path / "destination"
    with pytest.raises(OSError, match="regular file"):
        with replacing(str(target)) as file:
            file.write("new data")
            os.mkfifo(target)
    assert target.is_fifo()
    assert list(tmp_path.iterdir()) == [target]
