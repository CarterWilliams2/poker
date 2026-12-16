"""Local coordination shared by this repository's linked worktrees. Python 3.11+, POSIX."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def update(state, command, owner, branch, head, note):
    writers = state["writers"]
    reviews = state["reviews"]
    if command == "claim":
        if branch in writers and writers[branch] != owner:
            raise ValueError(f"{branch} is assigned to {writers[branch]}")
        if branch not in writers and len(writers) >= 2:
            raise ValueError("Both writer slots are taken. Wait for a handoff.")
        if owner in writers.values() and writers.get(branch) != owner:
            raise ValueError("This worker already owns another branch.")
        writers[branch] = owner
        reviews.pop(branch, None)
    elif command == "release":
        if writers.get(branch) != owner:
            raise ValueError("Only the recorded writer can release this branch.")
        del writers[branch]
    elif command == "request":
        if branch in writers and writers[branch] != owner:
            raise ValueError("Another worker owns this branch.")
        writers.pop(branch, None)
        reviews[branch] = {"head": head, "author": owner, "request": note}
    else:
        item = reviews.get(branch)
        if not item or item["head"] != head:
            raise ValueError("No review request for this exact commit.")
        if item["author"] == owner:
            raise ValueError("The author cannot review their own work.")
        if "result" in item:
            raise ValueError("Result already recorded. Request a new review first.")
        item.update(reviewer=owner, result=command, evidence=note)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["status", "claim", "release", "request", "pass", "revise"])
    parser.add_argument("owner", nargs="?", help="Unique worker ID, stable until release")
    parser.add_argument("note", nargs="?", help="PR and base, or review evidence")
    parser.add_argument("--reviewed-head", help="full commit ID inspected before pass or revise")
    parser.add_argument("--brief", action="store_true", help="omit request and evidence text from output")
    args = parser.parse_args()
    verdict = args.command in ("pass", "revise")
    if verdict and not args.reviewed_head:
        parser.error("Pass --reviewed-head with the full commit ID you reviewed.")
    if not verdict and args.reviewed_head is not None:
        parser.error("--reviewed-head applies only to pass and revise.")
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir"))
    path = common / "poker-team.json"
    with (common / "poker-team.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(path.read_text()) if path.exists() else {"writers": {}, "reviews": {}}
        if args.command != "status":
            if not args.owner or not args.owner.strip():
                parser.error("Provide a worker ID.")
            branch = git("branch", "--show-current")
            if not branch or branch == "main":
                parser.error("Run this command in a feature worktree.")
            if args.command in ("request", "pass", "revise"):
                if not args.note or not args.note.strip():
                    parser.error("Include the PR and base or review evidence.")
                if git("status", "--porcelain"):
                    parser.error("Review requires a clean worktree.")
            head = git("rev-parse", "HEAD")
            if verdict and args.reviewed_head != head:
                parser.error("The reviewed commit differs from HEAD. Review the new commit.")
            try:
                update(state, args.command, args.owner, branch, head, args.note)
            except ValueError as error:
                parser.error(str(error))
            with tempfile.NamedTemporaryFile("w", dir=common, delete=False) as temp:
                json.dump(state, temp, indent=2)
            os.replace(temp.name, path)
        if args.brief:
            # Keep the full queue on disk, even for commands that just changed it.
            reviews = {branch: {key: value for key, value in item.items()
                                if key not in ("request", "evidence")}
                       for branch, item in state["reviews"].items()}
            print(json.dumps({"writers": state["writers"], "reviews": reviews}))
        else:
            print(json.dumps(state, indent=2))


if __name__ == "__main__":
    main()
