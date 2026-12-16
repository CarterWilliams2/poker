# Poker

A Texas Hold'em engine in Python, with bots, simulations and a tuner, and a UI being built on top of it.

## Start here, including after a usage reset

1. Check `git status -sb`, `git worktree list`, `python3 tools/team.py status --brief` and the open PRs.
   If installed, read the current queue in `~/.claude/poker/flow/README.md` and the relevant handoff. Verify the branch, dirty files and PR head.
   Older session plans may describe merged work. Preserve uncommitted changes and running jobs.
2. Claude coordinates, implements the UI and develops the solver and strategy. Codex handles
   general engine work, simulations, profiling and benchmark analysis. Solver changes are
   engine-side for the file rules below. Agree on one writer for shared files before editing.
3. Allow at most two active implementers **across both tools**. Leave a slot for Codex when
   engine work is active. Reuse a worktree only after the previous writer has stopped. Never
   resume a whole agent roster. Give each new task a fresh context and a brief handoff.
4. Default to Medium. Use High for difficult rules, solver math or independent review, Low
   for mechanical work and Extra High for a specific hard question. Use local profiles if
   available. Keep full test runs, save long logs and report failures and totals. For long
   experiments request completion notifications instead of repeatedly checking progress.

### Writer and review queue

From a feature worktree on this machine, use the following commands with the actual worker
ID and PR details. Linked worktrees share one queue through Git's common directory. Use `--brief` on any command to omit notes from output. Read full status for review details.
Older branches can run the script by absolute path from an updated checkout.

- Before editing, run `python3 tools/team.py claim WORKER`. Stop if the claim fails.
- On pause, record the branch, commit, dirty files, tests, open risks and next command.
  Run `python3 tools/team.py release WORKER` when the writer has stopped.
- From a clean branch ready for review, run `python3 tools/team.py request WORKER "PR number, base SHA, checks and risks"`.
  This releases the slot. Send the request to the other tool when authorized. The queue
  does not wake another session or post to GitHub.
- Codex reviews Claude changes. For Codex changes use an independent Claude reviewer.
  Avoid duplicate reviews. Before inspecting the diff and callers, capture the commit in
  the feature checkout with `reviewed=$(git rev-parse HEAD)` and check it against the PR.
  Record the result there with `python3 tools/team.py pass REVIEWER "checks and evidence" --reviewed-head "$reviewed"`
  or use `revise` with findings and the same saved ID. If HEAD changed, review the new
  commit before recording another verdict. Claiming again clears the old result.
- Before merging, verify the reviewed SHA still matches the PR head, the base is compatible,
  CI passes and the user has authorized the merge. Recheck changed commits. A queued request
  or a green CI run alone is not approval. Leave the PR pending if the reviewer is unavailable.

When the local usage tracker is installed, register the task and worker ID when assigning
work, checkpoint at PR creation, and finish with the review and test results. Change the
assignment before reusing an agent on a different task. Keep local logs out of Git.

## Two teams

The repo is split between two teams that work in parallel, often in separate Claude sessions. Every change belongs to exactly one of them.

| Team | Owns |
|---|---|
| **UI** | `ui/` and everything in it, plus `.github/workflows/ui.yml` |
| **Engine** | Everything else: the root-level modules and scripts, `tests/`, `pyproject.toml`, `requirements-dev.txt`, `.gitignore`, the other workflows, `.claude/` and this file |

UI work follows the rules in `ui/CLAUDE.md` as well as these, once that file exists.

## Rules

1. **One team per branch and per PR.** Never change files from both sides in the same PR. If a task needs both, split it into an engine PR and a UI PR, and merge the engine one first.
2. **The UI doesn't change the engine.** UI code only reads the engine through its public API (nothing whose name starts with `_`), and only from one module in `ui/`, so an engine reorganization means fixing one file.
3. **The UI keeps its own copies of shared config** instead of editing the engine's: `ui/.gitignore`, `ui/pyproject.toml`, `ui/requirements*.txt` and `.github/workflows/ui.yml`. UI tests run from inside `ui/`.
4. **Two layouts break the engine's coverage check, so never add them:**
   - `ui/__init__.py`
   - any new `.py` file at the repo root, such as a launcher script. Put it in `ui/` instead.

   Coverage searches from the repo root (`source = ["."]` in `pyproject.toml`) and goes into any folder with an `__init__.py`. Either layout adds untested files to the engine's report and drops it below the required 100%.
5. **The UI asks for engine changes; it doesn't make them.** Open a GitHub issue labeled `engine-request` describing what the UI needs. The engine team adds it to the engine with defaults that keep today's behaviour (like `raiser_floor=-1` in #16), and the UI uses it once that merges.
6. **UI contract tests warn the engine team, they don't block it.** The UI workflow also runs when root `*.py` files change. If it fails on an engine PR, the engine change breaks something the UI relies on. The engine team decides whether to merge, and tells the UI team if it does.

## Working in parallel

- Give each Claude implementation session its own git worktree and branch, made from `main`, inside this repo's `.claude/worktrees/` folder, e.g. `git worktree add .claude/worktrees/<task> -b <task> origin/main`. Codex uses its managed worktree directory. Each writer stays in its own checkout.
- Run the `git worktree add` and `git worktree remove` commands from the root of the main checkout, never from inside another worktree. From inside a worktree they nest the new one inside it, and removing the outer worktree later deletes the inner one with it.
- Never put worktrees next to the repo (`../poker-<task>`); they fill up the parent folder. `.gitignore` leaves `.claude/worktrees/` out, and the engine's `testpaths` and coverage don't look inside it.
- Remove a clean, released Claude worktree with `git worktree remove .claude/worktrees/<task>` once its PR merges.
- Keep the main checkout on an up-to-date `main` with no local edits, and `git pull` there after each merge. Sessions in `.claude/worktrees/` also load the main checkout's `CLAUDE.md`, so a stale copy there gives them out-of-date rules.
- Check `git status` and the current branch before committing; another session may have changed them.

## Engine conventions

- Run the tests with `pytest` from the repo root. It fails if any test fails or coverage drops below 100%.
- Bots are registered by name in `agents.py`. A bot added there shows up in `simulate.py`, `tune.py`, `benchmark.py --bot` and the UI. The benchmark suite in `benchmarking.py` plays against several of them, so changing how one of those plays means bumping `SUITE_VERSION` there.
- Scripts that are run by hand (`play_vs_random.py`, `play_bots.py`, `simulate.py`, `tune.py`, `benchmark.py`, `stress.py`, `solver_check.py`) are left out of coverage in `pyproject.toml`.
- `solver_game.py` is a compact model of heads-up betting for solvers, with no cards. It must play by the same rules as `game.py`. `pytest` checks a few thousand random hands against `Game`; after changing the betting rules in either one, run `python solver_check.py --workers 4` too, which checks a million hands in under a minute.
- `cfr.py` solves two-player zero-sum games with CFR+, DCFR and external-sampling MCCFR, and measures exploitability exactly; `cfr_games.py` has Kuhn poker and Leduc hold'em to test it on. Its inner loops are compiled with numba, which coverage can't see into, so `tests/conftest.py` sets `NUMBA_DISABLE_JIT=1` and they run as plain Python under `pytest`. One test runs them compiled in a separate process, checks they agree, and solves Leduc. Keep numba kernels to code that runs the same both ways.
- The legality stress test has two parts. `pytest` runs the fast one, `tests/test_stress_testing.py`: every bot in `agents.py` and `fuzz_agent.FuzzAgent`, alone and mixed at 2 to 8 seats, as tournaments and duplicate cash, with fixed blinds, rising blinds and both kinds of ante, with `referee.Referee` checking every move, chip and hand history. The long one is run by hand: `python stress.py --hands 2000000 --workers 8` plays random tables for about 15 minutes and stops at the first problem, naming the seeded chunk that replays it. Run it after changing the rules in `game.py`, `match.py`, `blinds.py` or `table_view.py`, or how a bot plays.
- Blind levels and antes are in `blinds.py`. Everything that takes `small_blind` and `big_blind` (`Game`, `Match`, the simulations, `Referee`, `HandHistoryWriter.start_match`) also takes a `schedule`, and without one plays fixed blinds with no ante, exactly as before. A rule a game with antes or levels needs goes in the engine and the referee separately, so each checks the other.
- Hand histories are written in format 1 for fixed blinds with no ante, byte for byte as before format 2, and in format 2 otherwise. `hand_history.read_records` reads both. A change to an existing key needs a new format, and the reader must keep reading the old ones.
- `saved_match.py` saves a tournament `Match` between hands and restores it to play on exactly as it would have. Anything new that `Match` or `Game` carries from one hand to the next must be saved there too: `tests/test_saved_match.py` checks matches restored after every hand play the same as ones that never stopped. A bot can be saved by name only if it keeps its random source as `_rng` and nothing else that changes as it plays; `save_match` checks this. A match is saved stopped between `play_hand` calls or by `run`'s `stop_after`, since `run` otherwise reports a `MatchOver` and `save_match` refuses the finished match. Any change to the save's keys bumps `SAVE_FORMAT`.
