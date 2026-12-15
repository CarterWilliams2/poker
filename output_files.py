"""Writing a script's output files, such as a hand history or a benchmark result, without
losing what was there before.

A script checks its paths with output_path_problem before it plays, so a bad one fails at
once rather than at the end. Then it writes through replacing, which writes to a new file in
the same folder and puts it in the path's place only once it's all written. Whatever goes
wrong part way, such as an error or the run being stopped, the file at the path is left as it
was.
"""
import contextlib
import os
import secrets
import shutil


def json_path_problem(path: str):
    """Why a file couldn't be written at path, or None if it can. benchmark.py asks before
    playing, so a bad --json path doesn't throw a whole run away at the end."""
    # A link is written through, to the file it links to, which needn't exist yet but needs a
    # folder that does.
    target = os.path.realpath(path) if os.path.islink(path) else path
    folder = os.path.dirname(os.path.abspath(target))
    if os.path.isdir(target):
        return f"{path} is a folder"
    if not os.path.isdir(folder):
        return f"there's no folder {folder}"
    # realpath follows every link it can, so one is only left over if it's part of a loop.
    # exists is False for that, the same as for a file that's not there yet.
    if os.path.islink(target):
        return f"{path} leads round a loop of links, not to a file"
    if os.path.exists(target):
        if not os.path.isfile(target):
            return f"{path} is not a regular file"
        # Writing over a file only needs write permission on the file, whatever its folder's.
        return None if os.access(path, os.W_OK) else f"{path} can't be written to"
    # Making a file needs write permission on its folder, and search (execute) permission too.
    if not os.access(folder, os.W_OK | os.X_OK):
        return f"{folder} can't be written to"
    return None


def output_path_problem(path: str, writing: str = "writing"):
    """Why replacing couldn't write to path, or None if it can: any reason json_path_problem
    gives, or a folder that can't take a new file, which replacing writes first. writing names
    what's being done, for the message."""
    if not path:
        return "no file was named"
    problem = json_path_problem(path)
    if problem:
        return problem
    folder = os.path.dirname(_target(path))
    if not os.access(folder, os.W_OK | os.X_OK):
        return f"{folder} can't take a new file, which {writing} writes first"
    return None


@contextlib.contextmanager
def replacing(path: str, prefix: str = ".output-"):
    """Opens a new text file for writing in UTF-8 with "\\n" line endings, in the folder of
    the file at path, under a hidden name starting with prefix. Once the with block ends it's
    flushed to disk and takes path's place. If the block raises, or anything after it does,
    the new file is deleted and whatever was at path is left as it was.

    A file already at path keeps its permissions, a new one gets the usual ones for a new
    file (0o666 less the umask), and a link is written through, to the file it leads to."""
    target = _target(path)
    handle, temporary = _new_file(os.path.dirname(target), prefix)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
            yield file
            file.flush()
            os.fsync(file.fileno())
        # Recheck after the run. Replacing a pipe or device would destroy its directory
        # entry instead of writing to it. A caller may also use replacing without preflight.
        if os.path.lexists(target):
            if not os.path.isfile(target):
                raise OSError(f"{path} is not a regular file")
            shutil.copymode(target, temporary)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.remove(temporary)
        raise


def _new_file(folder: str, prefix: str):
    """Makes a new, empty file in folder with a name no other file has, and returns it open
    for writing and its path. Like a file open makes, and unlike one from tempfile.mkstemp,
    which only its owner can read, it has 0o666 less the umask. The umask is applied as the
    file is made, rather than read, which would mean changing it for every thread."""
    while True:
        path = os.path.join(folder, f"{prefix}{secrets.token_hex(8)}.tmp")
        try:
            return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666), path
        except FileExistsError:
            continue


def _target(path: str):
    """The file writing to path writes to, through a link, as an absolute path."""
    return os.path.abspath(os.path.realpath(path) if os.path.islink(path) else path)
