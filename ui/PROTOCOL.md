# Protocol

How the web app and the server talk: JSON over a WebSocket, where every message is one object with a `type`. Change this file whenever a message changes, and re-record the samples (see [Samples](#samples)).

Cards are strings, rank then suit: `"10H"`, `"AS"`.

## Watching bots play: `/ws/watch`

1. The browser opens the socket and sends `start`.
2. The server sends one message for each thing that happens, from `match_start` to `match_over`.
3. The server closes the socket with code 1000. If the browser closes it first, the match stops there.

The server sends each message as soon as it happens, so a whole match can arrive in under a second. Playing them back at a readable pace is the web app's job.

### `start`

```json
{"type": "start", "bots": ["tuned", "random"], "chips": 100, "small_blind": 1, "big_blind": 2, "seed": 7, "max_hands": 1000}
```

| Field | Default | Meaning |
|---|---|---|
| `bots` | One of each, up to 8 | The bot in each seat, 2 to 8 of them, by their names in the engine's `simulate.AGENTS`. |
| `chips` | 100 | Each player's starting stack, at most 1,000,000,000, so that every chip at a full table adds up exactly in JavaScript. |
| `small_blind`, `big_blind` | 1, 2 | The blinds, from 1 to 1,000,000,000 each, and the small blind can't be more than the big blind. |
| `seed` | Picked by the server | The same `start` with the same `seed` gets exactly the same messages. |
| `max_hands` | 1000 | Ends the match after this many hands, in case nobody has all the chips by then. |

Only `type` is required. Anything else gets an `error` and the server keeps waiting for a good `start`:

```json
{"type": "error", "message": "chips: Input should be greater than or equal to 1"}
```

### `table`

Every message from `match_start` on carries the whole table as it stands right after that message's event, so the web app can draw any message without remembering the ones before it.

```json
{"hand": 2, "street": "river", "button": "Random 2", "small_blind": "Calling 3", "big_blind": "Random 1",
 "board": ["9S", "6H", "3D", "10C", "2S"], "pot": 28,
 "seats": [{"name": "Random 1", "chips": 0, "bet": 1, "cards": ["7C", "QC"], "folded": false, "place": null},
           {"name": "Random 2", "chips": 0, "bet": 0, "cards": ["6D", "5S"], "folded": false, "place": null},
           {"name": "Calling 3", "chips": 2, "bet": 0, "cards": ["5H", "4S"], "folded": false, "place": null}]}
```

| Field | Meaning |
|---|---|
| `hand` | The hand number, from 1. 0 before the first hand. |
| `street` | `preflop`, `flop`, `turn`, `river` or `showdown`, and `null` before the first hand. A hand that ends with everyone else folding stays on the street it ended on. |
| `button`, `small_blind`, `big_blind` | The names of the players in those positions this hand, and `null` before the first hand. With two players left, the button is also the small blind. When play goes down to two, last hand's big blind takes the button if they're still in, so nobody posts the big blind twice in a row. |
| `board` | The cards dealt so far. |
| `pot` | Every chip bet this hand, including the `bet`s still in front of the players. The chips to draw in the middle are `pot` minus every seat's `bet`. |
| `seats` | Every player, busted ones too, in the same order for the whole match. |

And in each seat:

| Field | Meaning |
|---|---|
| `name` | The bot and the seat number, like `Tuned 1`. |
| `chips` | The player's stack, not counting their `bet`. |
| `bet` | The chips in front of them this betting round. |
| `cards` | Their two cards, which watching shows for every player. Empty once they fold or while they're busted. When [playing](#playing-against-bots-wsplay), `null` for anyone else's cards while they're face down, and yours stay after you fold. |
| `folded` | Whether they've folded this hand. |
| `place` | Where they finished, once they've busted, and `null` until then. |

A player is all-in when `chips` is 0, `folded` is false and `place` is `null`.

Two things hold at every message, and the tests check them: every seat's `chips` plus the `pot` always add up to the chips the match started with, and nobody's `chips` go below 0.

### Messages from the server

Each of these also has a `table`.

| `type` | Other fields | What happened |
|---|---|---|
| `match_start` | `seed` | The match is set up, and hasn't dealt yet. `seed` replays it, whether it was chosen or picked by the server. |
| `hand_start` | `chen_score`, only when [playing](#what-you-can-see) | The cards are dealt and the blinds are in. |
| `action` | `name`, `action`, `amount` | A player decided. `action` is `fold`, `check`, `call` or `raise`. `amount` is their total bet this round after a call or raise, and 0 for a check or fold. |
| `street` | `street`, `cards` | A betting round ended and a new `street` was dealt, `flop`, `turn` or `river`. `cards` are the new ones. Bets in `table` are cleared into the pot. |
| `returned` | `name`, `amount` | The betting is over, and the player named put in chips that nobody else could win, so nobody called them. Usually that's the top of the biggest bet, past everything anyone else put in this hand. But the player can have folded: when the big blind is all-in for less than the small blind and everyone folds to them, the big blind can only win as much from the small blind as the big blind put in, so the rest goes back to the small blind. When somebody else stays in, they can win the small blind's chips up to as many as they put in themselves, so the small blind usually gets none back. Those chips go back to the player named: `table` shows them move from their `bet` and the `pot` to their `chips`. They weren't won, so they're never part of a `pot`. |
| `showdown` | `hands` | Two or more players are left after the river. `hands` lists each one, from the button, as `{"name": "Tuned 1", "cards": ["10H", "QD"], "hand": "Two Pair", "best": ["10H", "QD", "QS", "10C", "9D"]}`. `hand` names their hand, and `best` is the five cards that make it, from their own `cards` and the `board`, their own first. When one of their cards plays as well as one on the board, `best` has theirs. |
| `pot` | `amount`, `winners`, `shares` | A pot was won by the players named in `winners`, and each got the chips at the same place in `shares`, which add up to `amount`. `table` shows them move from `pot` to their `chips`. |
| `busted` | `name`, `place` | A player ran out of chips and finished in `place`. |
| `match_over` | `hands_played`, `standings` | One player has all the chips, or `max_hands` ran out. `standings` lists everyone from first to last as `{"name": "Tuned 1", "chips": 200, "place": 1}`. |

Each hand goes in this order:

1. `hand_start`.
2. `action`s and `street`s as they happen. Once all but one of the players are all-in, nobody is asked anything, so the remaining `street`s follow with no `action`s between them. If the blinds put everyone all-in, the hand has no `action`s at all.
3. A `returned`, if somebody put in chips nobody called, as soon as the betting is over: right after the last `action`, before any `street`s dealt with nobody left to bet. It often comes when everyone else folds: even when everyone folds to the big blind, it gets back the chips the small blind didn't call. The other way round, when the big blind is all-in for less than the small blind and everyone folds to them, the small blind gets back what the big blind couldn't match, after folding.
4. `showdown`, unless everyone else folded. Then there's no showdown and the board stays as it was.
5. One or more `pot`s, in the order the engine pays them. The first is the main pot, which anyone still in could win. Any after it are side pots, which only the players who put in more than an all-in player can win, so a side pot can go to a different player. Each one is chips somebody won: chips that went back in a `returned` aren't in any of them.
6. A `busted` for each player who ran out, worst place first.

The engine decides all of this: who shows down, the hands, the pots, who wins each one, the shares, and how much nobody called. A pot that doesn't split evenly gives its odd chips to the first player in `winners`.

## Playing against bots: `/ws/play`

You sit at a table with bots, in the seat you choose, called `You`, and the server asks for your move whenever it's your turn.

1. The browser opens the socket and sends `start`.
2. The server sends the same messages as watching, from `match_start` to `match_over`, and a `your_turn` whenever it needs your move. It waits for an `act` before going on, and for nothing else. In particular it deals the next hand as soon as one ends: there's no message asking for it. When the web app stops after a hand to show how it went, until you choose the next one, it's only holding back messages that have already arrived.
3. The game ends when you run out of chips or have all of them. The server sends `match_over` and closes the socket with code 1000. If the browser closes it first, the game stops there.

### `start`

```json
{"type": "start", "opponents": ["tuned", "calling", "random"], "seat": 2, "chips": 100, "small_blind": 1, "big_blind": 2, "seed": 7}
```

| Field | Default | Meaning |
|---|---|---|
| `opponents` | `["tuned", "calling", "random"]` | The bots, 1 to 7 of them, by their names in the engine's `simulate.AGENTS`, which `GET /api/bots` lists with what each one does. They sit in the seats other than yours, in this order. They're named after the bot and their seat, so the defaults are `Tuned 2`, `Calling 3` and `Random 4`, and with `"seat": 2` they're `Tuned 1`, `Calling 3` and `Random 4`. |
| `seat` | 1 | Your seat, counting round the table from seat 1, which has the button in the first hand. It can be any seat from 1 to one more than the number of `opponents`. The `table`'s `seats` are in this order, so you're at that place in them. Whichever seat you take, the same `seed` shuffles the deck the same way. |
| `chips`, `small_blind`, `big_blind`, `seed` | 100, 1, 2, picked by the server | The same as for watching. The same `seed` and the same moves get exactly the same messages. |

Only `type` is required, and anything else gets an `error`, the same as for watching.

### What you can see

The `table` in every message is the table as you see it. Your `cards` are face up until the next `hand_start`, even after you fold, when `folded` is what says you're out of the hand. Everyone else's are `null` from `hand_start` on: face down. They turn over in the `showdown`'s `table`, which also lists them in `hands`, and stay face up until the next `hand_start`. Any other player who folds has no cards, and nobody shows their cards when everyone else folds, so no other player's cards are ever sent before a showdown. Each player's `best` five come from their own `cards` and the `board`, so they never show anything the showdown doesn't, and `returned` and `pot` only name players.

When playing, `hand_start` also has a `chen_score`, the engine's score for your two cards by the Chen formula, a whole number from -1 for the worst hands to 20 for a pair of aces:

```json
{"type": "hand_start", "chen_score": 6, "table": {...}}
```

It's a rule of thumb for your starting hand alone, and takes no account of your position, the other players or the betting. It's worked out from your cards and nobody else's, and watching never has one.

### `your_turn`

It's your move. Its `table` is the same as the message before it.

```json
{"type": "your_turn", "legal": {"can_check": false, "to_call": 4, "min_raise_to": 8, "max_raise_to": 96}, "table": {...}}
```

`legal` says what you can do. You can always fold, and:

| Field | Meaning |
|---|---|
| `can_check` | Whether you can check, which you can when there's no bet to call. |
| `to_call` | What it costs to call, and 0 when there's nothing to call. It's never more than your `chips`, and calling it all puts you all-in. |
| `min_raise_to`, `max_raise_to` | The smallest and largest totals you can bet or raise to this betting round, counting your `bet` already in. Every total between them is open too. `max_raise_to` is always all-in. When you're too short for a full raise, both are your all-in total. Both are `null` when you can't raise: calling already puts you all-in, nobody else could call a raise, or the bet has gone up by less than a full raise since you last acted, so the betting hasn't reopened for you. |

The engine works these out, so its rules are the ones that count: a raise must go up by at least the big blind and at least the biggest raise so far this round, unless it's all-in.

### `act`

Your move, sent after a `your_turn`:

```json
{"type": "act", "action": "raise", "amount": 40}
```

`action` is `fold`, `check`, `call` or `raise`. A raise has an `amount`, the total you're raising to, from `min_raise_to` to `max_raise_to`. When nobody has bet this betting round, that's a bet. The other moves have no `amount`, since it follows from the table. `"amount": null` counts as no amount, the same as leaving it out. The `action` message that comes back reports your move with your total bet, the same as any player's.

A move that isn't open to you gets an `error`, and the server goes on waiting for one that is. That covers a check when there's a bet to call, a call when there's nothing to call, a raise when you can't raise or to a total outside the range, a raise without an `amount` or another move with one, any move before your turn or after the one you've already made, and anything that isn't an `act`, binary frames included:

```json
{"type": "error", "message": "you can raise to 8 to 96, not 6"}
```

## Samples

`fixtures/` has real matches recorded from the server, for the server and web tests to check against, and the web app's `/dev/fixtures` page draws them. Each file is a JSON array of the messages from `match_start` to `match_over`, with one message per line. `server/fixtures.py` lists what each one shows. `playing.json` is a game played from your seat, by a script that makes your moves, so it has `your_turn`s and face-down cards.

A server test fails when the samples no longer match what the server sends. After changing a message on purpose, re-record them from `ui/`:

```sh
../.venv/bin/python -m server.fixtures
```
