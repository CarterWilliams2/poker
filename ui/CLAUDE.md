# UI

The browser UI for the poker engine. This folder and `.github/workflows/ui.yml` belong to the UI team. The rules in the root `CLAUDE.md` apply here too; these are the UI's own.

## Layout

- `PROTOCOL.md` describes the WebSocket messages between the server and the web app.
- `play.py` starts the server: `python ui/play.py`.
- `server/` is the server, a FastAPI app.
  - `engine.py` is the only module that imports engine code. The rest of the UI gets engine classes from it.
  - `app.py` holds the endpoints, and serves the built web app at `/`.
  - `watch.py` plays a match between bots and reports it as messages. `/ws/watch` runs that on its own thread and sends what it reports. Its `MatchReporter` also reports a game from one player's seat, with everyone else's cards face down. It wraps each bot to look at the game before every move, and passes on the engine's `hand_over` to any bot that has one.
  - `human.py` seats you with bots: `HumanAgent` plays your seat by waiting for the browser's moves, and `PlayGame` reports the game as you see it. `/ws/play` runs that on its own thread, and hands it each move from the browser.
  - `fixtures.py` records the sample matches in `fixtures/`, and a game played by a script from your seat.
- `checks/` has checks CI runs on the repo itself. `team_boundary.py` fails a pull request that changes both UI and engine files.
- `tests/` has the tests for `server/` and `checks/`. `test_engine_contract.py` pins the parts of the engine the UI uses. `test_play.py` runs `play.py` for real, reloading and WebSockets included. `test_human.py` tests playing, and imports `serving` and other helpers from `test_watch.py`.
- `fixtures/` has real matches recorded from the server, one message per line, for the server and web tests to check against. The review page at `/dev/fixtures` draws them all.
- `web/` is the web app, React and TypeScript built with Vite. `npm run build` puts it in `web/dist`, which the server serves. Until it's built, its pages show how to build it.
  - `src/` has the components, with their tests next to them (`*.test.ts` and `*.test.tsx`, run by Vitest). `Pages.tsx` picks the page for the address, `Watch.tsx` is the page that shows a live match, `Play.tsx` is the page where you play, asking for your game with `PlaySetup.tsx` first, with your moves' buttons, their keyboard shortcuts and the raise slider in `Moves.tsx`, both pages following the server through `useMatch.tsx`, `StartingHand.tsx` rates your two cards before the flop on the play page, from the `chen_score` in `hand_start`, `Table.tsx` draws the poker table and `Fixtures.tsx` is the review page. `Playback.tsx` plays messages back at a readable pace with pause, step and speed controls, and can stop before chosen messages, which the play page does between hands to show each hand's result, and `events.ts` works out what to show for each message: the action bubbles, the bets sliding into the pot, the hands shown at a showdown, each pot paid out or bet going back, and how long it stays on screen. `HandLog.tsx` is the panel beside the table that logs the hand so far, from `handLog` in `log.ts`, which also sums up a hand once it's over with `handResult`. At the end of a match, both pages lay `Standings.tsx` over the table, with the places from `match_over` and buttons for a rematch. The play page adds your place, the hands played and the biggest pot above the places, the last from `biggestPot` in `log.ts`. `api.ts` talks to the server, and `protocol.ts` has the types for the messages in `PROTOCOL.md`. Tests stand in for the server's sockets with `fakeSocket.ts`.
  - `vite.config.ts` sets up `npm run dev`, which serves the web app with hot reload and passes `/api` and `/ws` to the Python server. `vite.config.test.ts` checks that against real servers.

## Rules

- **Reach the engine only through `server/engine.py`,** and only through its public API: nothing whose name starts with `_`. When you need something new from the engine, add it to the imports and `__all__` there, then pin the parts you use with tests in `tests/test_engine_contract.py` marked `@pins`. A test there fails until every exported name is pinned.
- **A failing contract test means the engine changed under the UI.** Fix the UI code that relies on the changed part first, then update the test to match the engine.
- **Never add `ui/__init__.py`.** The engine's coverage check would then count every UI file and fail. Packages inside `ui/`, like `server/`, are fine.
- **Run the tests from inside `ui/`,** so pytest uses `ui/pyproject.toml`. It measures only `server/` and `checks/`, and fails below 100% coverage. From the repo root, pytest would use the engine's settings instead.
- **Keep `play.py` thin.** Code outside `server/` and `checks/` isn't measured, so anything worth testing goes in one of those.
- **Add API routes before the web app in `create_app`.** It's mounted at `/`, so it hides any route added after it.
- **Cards are strings,** rank then suit: `"10H"`, `"AS"`. `server/cards.py` writes them and `web/src/cards.ts` reads them.
- **`PROTOCOL.md` is the contract for WebSocket messages.** When you change a message, update it and re-record the samples with `python -m server.fixtures`. A test fails until the samples match what the server sends.
- **Test WebSocket routes on real uvicorn, not with `TestClient`,** which skips uvicorn, can't show a browser leaving, and waits forever if the server goes quiet. `serving` in `tests/test_watch.py` does that, for any socket's path.
- **Keep every address the web app calls under `/api` or `/ws`.** `npm run dev` only passes those to the Python server, so anything else would work in the built app but fail while developing.
- **A new page goes in `web/src/Pages.tsx` and in `PAGES` in `server/app.py`.** The dev server answers any address, so a page missing from `PAGES` would work in `npm run dev` and get a 404 from `python ui/play.py`.
- **Size everything on the poker table in `em`.** An em there is a share of the table's width, so a table that fits together at one size does at all of them.
- **The server and the dev server only listen on 127.0.0.1.**
- **Pin new Python packages** in `requirements.txt` if the app needs them, or `requirements-dev.txt` if only the tests do. pytest and pytest-cov match the engine's versions, so one virtual environment can run both test suites.
- **Install the web app's packages with `npm ci`** in `web/`. It installs exactly what `package-lock.json` lists and never changes it, the same as CI. Use `npm install` only to add or update a package, then commit `package-lock.json` with `package.json`. Never ignore the lock file: `npm ci` can't run without it.

## Commands

From the repo root, after setting up as in `README.md`:

- Run the server: `.venv/bin/python ui/play.py`
- Rebuild the web app after changing it: `npm --prefix ui/web run build`, then reload the page
- See edits as you save them, with each command in its own terminal: `.venv/bin/python ui/play.py --reload` and `npm --prefix ui/web run dev`, then open the address the second one prints
- Watch a match in the terminal: `.venv/bin/python -m websockets ws://127.0.0.1:8000/ws/watch`, then type `{"type": "start", "seed": 7}`
- Play in the terminal: the same with `/ws/play`, then answer each `your_turn` with a move like `{"type": "act", "action": "call"}`
- Re-record the samples after changing a message: `cd ui && ../.venv/bin/python -m server.fixtures`
- Run the server tests: `cd ui && ../.venv/bin/pytest`
- Check the web app: `cd ui/web && npm run typecheck && npm test`
- Check that your branch only changes UI files: `cd ui && ../.venv/bin/python -m checks.team_boundary origin/main`
