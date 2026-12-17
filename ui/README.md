# Poker UI

A browser UI for the poker engine at the repo root. So far it deals two hands and a board from the engine's deck, names each hand with the engine's hand evaluator and shows which one wins. It can also play a match between the engine's bots and redraw the poker table with everything that happens, and seat you at a table with them to play.

## Setup

From the repo root, with Python 3.11 and Node 22:

```sh
python3.11 -m venv .venv
.venv/bin/pip install -r ui/requirements-dev.txt
npm --prefix ui/web ci
npm --prefix ui/web run build
```

`npm ci` installs exactly the versions in `ui/web/package-lock.json` and never changes that file. `.venv`, `ui/web/node_modules` and the build in `ui/web/dist` are ignored by git. To run the engine's tests from the same environment, also install `requirements-dev.txt`; its test tools are pinned to the same versions.

## Run

```sh
.venv/bin/python ui/play.py
```

Then open http://127.0.0.1:8000 to see a deal: your two cards at the bottom, your opponent's at the top and a five-card board between them. Each hand is named, like "Two Pair", and the winning hand is marked **Wins**. When neither hand is better, both are marked **Tie**. **Deal again** deals a new one.

After changing the web app, run `npm --prefix ui/web run build` and reload the page. If the server started before the first build, restart it. To skip those steps while you work, see [Develop](#develop).

The API is at http://127.0.0.1:8000/api/deal. Add `?seed=7` to get the same deal every time. http://127.0.0.1:8000/docs lists the endpoints.

Use `--port` to pick another port. The server only accepts connections from this computer.

## Watch a match

http://127.0.0.1:8000/watch plays a match between one of each of the engine's bots, and redraws the poker table with everything that happens. Reload the page for a new match.

The match plays at a pace you can follow, about a second for each move. A bubble by each player says what they last did this betting round, like **Raises to 40**, with the newest one in gold. When a betting round ends, the bets slide into the pot. The line above the table says which hand it's on, and `Match over after 34 hands` at the end.

At a showdown, a bubble by each player still in names their hand, like **Two Pair**. Then the pots are paid one at a time, the main pot first and then any side pots, each with a line under the board saying who won what, like **Calling 3 wins 27 from the main pot**. The winners' bubbles and nameplates turn gold, the five cards that make their hand are ringed in gold while every other card dims, and the chips slide from the pot to them. A side pot can go to a different player from the main pot, when the best hand was all-in for less.

When the biggest bet goes past everything anyone else put in, nobody called the rest, so it goes back to the player who bet it as soon as the betting is over, like **Calling 2 gets back 1 that nobody called**. That isn't a win, so nothing turns gold, and the chips go straight back to their stack rather than through the pot. It happens most often when everyone else folds to a bet, the big blind included.

The panel beside the table logs the hand so far, by street: the blinds, every move, the cards each street deals, any bet going back, the cards and hands shown at the showdown, and who won each pot. The number on the right of each line is the pot straight after it, counting the bets still in front of the players. The newest line is highlighted, and a new hand starts a new log.

The buttons at the top right control the pace:

- **Pause** stops it, and **Play** carries on.
- **Step** pauses and moves on by one thing at a time.
- **½×**, **1×**, **2×** and **4×** change the speed.

If the server can't be reached, the page says so. If it goes away during a match, the page plays what had already arrived, then says so and keeps the last table on screen.

When the match ends, the standings come up over the table: everyone's place, from the winner down, with the chips they finished with, or **Out** for anyone who ran out. The order is the engine's own, so players who ran out in the same hand are in the order it gives them. When the hand limit ends a match, players still in with the same chips share a place, shown like **=2nd**, which a screen reader reads as "Tied for 2nd". Below the standings:

- **Rematch** starts another match between the same bots, with new cards.
- **Replay seed 1234** plays exactly the same match again, from the seed it was played with.

From the keyboard, you're taken to the standings when they come up, so a screen reader reads them out, and Tab goes on to the two buttons. Either one starts the page over with the new match and puts you on the page's heading.

The page gets the match from `ws://127.0.0.1:8000/ws/watch`. The server sends everything as soon as it happens, so a whole match arrives in under a second and the page plays it back from there. [`PROTOCOL.md`](PROTOCOL.md) describes the messages. With the server running, try it yourself from the repo root:

```sh
.venv/bin/python -m websockets ws://127.0.0.1:8000/ws/watch
```

Then type a start message and press Enter. Each line back is one thing that happened, ending with `match_over`:

```json
{"type": "start", "bots": ["tuned", "random"], "chips": 30, "seed": 7}
```

The same `seed` always gives exactly the same match. When the match is over the server closes the socket and the command ends by itself. To leave sooner, press Ctrl-D, which ends the match too.

## Play

http://127.0.0.1:8000/play first asks what game you want. It starts out as you in seat 1 against three of the engine's bots: Tuned, the strongest, Calling, which calls every bet, and Random, which does anything. Everyone has 100 chips, and the blinds are 1 and 2. Before you start, you can:

- Change the bot in any seat, from all the engine's bots. A line beside each says what it does.
- Add opponents, up to 7, or remove them, down to 1. A new one goes in the last seat.
- Choose your seat. Seat 1 has the button in the first hand, and play goes round in seat order. The bots keep their order around you as you move.
- Set the chips everyone starts with, and the blinds.
- Give a seed. The same seed, settings and moves play the same game again. Leave it empty for a different game each time.

Chips and blinds go up to 1,000,000,000. A number that won't work, like a small blind bigger than the big blind, is listed under the boxes, and its box gets a red ring. Pressing **Start the game** then takes you to the first box to put right instead of starting. Once the game starts you sit at the bottom of the table as **You**, whichever seat you chose, with the others round from you in seat order. The game's seed shows above the table, to play it again. Reload the page to set up a different game.

The bots' moves play back at the same pace as watching, and the same playback buttons work here. The bots' cards are face down, and only turn over if they're still in at the showdown. A bot that folds, or wins when everyone else folds, never shows its cards. When it's your turn, the line above the table says so and buttons below it offer your moves:

- **Fold**, any time.
- **Check**, when there's nothing to call.
- **Call** and the amount, when there's a bet to call. It says **all in** when calling takes every chip you have.
- A bet or raise, when one is open to you. Pick the total with the slider or type it in the box, then press the button beside them. It says **Bet** when nobody has bet yet this betting round, and **Raise to** otherwise, counting the blinds as bets. Both are limited to the totals the engine allows: at least a full raise, and at most all-in, when the button says **All in**. An amount outside that range can't be sent, and leaving the box brings it back in range. When you're too short for a full raise, the only raise is all-in, so there's just an **All in** button.

On your turn there are keys too: **F** folds, **X** checks, **C** calls, and **R** takes you to the raise. There the arrow keys change the total and **Enter** makes the raise. **Enter** also makes it from the box you type in, where the letters do nothing. A key for a move that isn't open does nothing.

Before the flop, a line under the table rates your two cards, like **Your starting hand: Strong, Chen score 12**. The score is the engine's, by the Chen formula, from -1 to 20: 8 or more is strong, about 1 hand in 9, 5 to 7 is playable, about 1 in 3, and anything lower is weak. It's a rule of thumb for your cards alone, which ignores your position, the other players and the bets. It goes when the flop comes, and the next hand gets its own. It only ever rates your cards, and watching doesn't have it.

After each hand, a box over the middle of the table says how it went: who won each pot and with what hand, like **Calling 3 wins 21 with a Full House**, any bet that went back, anyone who ran out of chips, and what the hand did to yours, like **Down 10 this hand: you have 10 chips.** The game waits there until you press **Next hand** below the table. Tick **Auto-continue**, by the playback buttons, for the next hand to come by itself once there's been time to read the box, a few seconds at 1×. Pausing keeps the box up even then, and **Step** goes straight on to the next hand without it.

From the keyboard, when the box comes up, you're taken to **Next hand**, and a screen reader reads out the box with it. If you're using something else on the page, you're left there, and a screen reader announces the box instead, adding where **Next hand** is when Auto-continue is off. When a button you're on goes away, after you move or choose the next hand, you're put on the row below the table, so the next Tab reaches the buttons for your next turn.

The game ends when you run out of chips or have all of them, straight after the last hand, with no box for it. The line above the table then says where you finished, and the standings come up over the table, as when watching. If you ran out, the bots still in are placed by the chips they have then. Above the places, three figures sum up your game:

- **Your place**, the same as in the standings.
- **Hands played**, counting the last one.
- **Biggest pot**: the most chips won in one hand, adding up the main pot and any side pots, with the hand's number and who won some of it (past two winners, the first and how many others). Chips that went back to the player who bet them don't count, since nobody won them. If two hands paid out the same, it's the first.

Below the standings:

- **Rematch** plays the game you chose again, with new cards. A seed you gave isn't kept, since it would deal the same cards.
- **Replay seed 1234** plays it with the seed it was played with, so the same cards come again, to try playing them differently. The same moves would play the same game.

You're taken to the standings when they come up, and Tab goes on to the two buttons. Once the new game starts, you're put on the row below the table, ready for your first turn.

The page plays over `ws://127.0.0.1:8000/ws/play`. You can play from the terminal too, from the repo root:

```sh
.venv/bin/python -m websockets ws://127.0.0.1:8000/ws/play
```

Type `{"type": "start", "seed": 7}` and press Enter. To choose the game, add the same settings as the page, like `{"type": "start", "opponents": ["tuned", "random"], "seat": 2, "chips": 50, "seed": 7}`. http://127.0.0.1:8000/api/bots lists the bots to choose from. After each `your_turn` line, type a move such as `{"type": "act", "action": "call"}` or `{"type": "act", "action": "raise", "amount": 8}`. A move you can't make, like checking when there's a bet, gets an `error` line, and the game waits for another. [`PROTOCOL.md`](PROTOCOL.md) describes the messages. Pressing Ctrl-D leaves, which ends the game.

## Review the table

http://127.0.0.1:8000/dev/fixtures draws the poker table at every moment of the matches recorded in `fixtures/`, with every table size from 2 to 8 seats, and of a game played from your seat, with the bots' cards face down. `short-big-blind` has a small blind who folds getting back what a big blind all-in for less can't win. Above each table is the message it was drawn from. It's there to check how the table looks after changing it. With [`npm run dev`](#develop) running, http://127.0.0.1:5173/dev/fixtures updates as you save.

The pot in the middle only counts chips already collected. A bet stays in front of its player until the betting round ends, so every number on the table adds up to the chips the match started with.

## Develop

To see your edits as soon as you save them, run the server and the web app's dev server together, each in its own terminal, from the repo root:

```sh
.venv/bin/python ui/play.py --reload
npm --prefix ui/web run dev
```

Then open http://127.0.0.1:5173, the address the second command prints. If that port is busy, it uses the next free one. Nothing needs building first, and http://127.0.0.1:8000 keeps showing the last build.

- **The web app:** saving a file in `ui/web/src` updates the open page without reloading it. If your edit breaks the web app, the error shows over the page until you save a fix.
- **The server:** saving a Python file in `ui/server` restarts the server. A request made during the restart usually just waits for it. One caught at the instant the old server stops can fail, and then the page says it can't reach the server until you press **Deal again**. If your edit stops the server from starting, the first terminal shows the error and requests wait until you save a fix.
- **The engine:** the server doesn't watch the engine's files, so restart it yourself after changing them. Watching them would mean checking all of `.venv` and `ui/web/node_modules` several times a second, because they all sit under the repo root.

The dev server passes requests for `/api` and `/ws` to the Python server, so the web app calls the same addresses here as when the Python server serves it. If the Python server is on another port, tell the dev server where to find it:

```sh
.venv/bin/python ui/play.py --reload --port 9000
POKER_SERVER_PORT=9000 npm --prefix ui/web run dev
```

## Test

```sh
cd ui && ../.venv/bin/pytest
cd ui/web && npm run typecheck && npm test
```

The server tests fail if coverage of `server/` or `checks/` drops below 100%.

`tests/test_engine_contract.py` pins the parts of the engine the UI uses. CI also runs it on its own as the `engine-contract` job, including on engine changes, so a failure there tells the engine team what their change would break in the UI.

Before opening a pull request, check that your branch only changes UI files:

```sh
cd ui && ../.venv/bin/python -m checks.team_boundary origin/main
```

It lists the files the branch changes since it left `origin/main`, and fails if they include engine files too. CI runs the same check on pull requests as the `team-boundary` job.
