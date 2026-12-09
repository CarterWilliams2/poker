"""Records sample matches into ui/fixtures, for the server and web tests to check against. Run it
after changing a message, and update ui/PROTOCOL.md to match. From ui/:

    python -m server.fixtures
"""
import json
from pathlib import Path
from server.human import PlayGame, PlaySettings
from server.watch import WatchSettings, play_match

FOLDER = Path(__file__).resolve().parents[1] / "fixtures"

# Short matches that between them send every message. Only simple bots play, so that the engine
# team retuning the strength agent doesn't change them. tests/test_fixtures.py checks that each one
# still shows what its comment says.
SAMPLES = {
    # Every kind of message, at the smallest table, including a big blind getting back the chip
    # the small blind never called.
    "heads-up": {"bots": ["random", "calling"], "chips": 10, "seed": 576},
    # A pot split with an odd chip left over.
    "split-pot": {"bots": ["random", "random", "calling"], "chips": 10, "seed": 2826},
    # At the biggest table, a showdown between six players, five of them busting at once, a bet
    # nobody called going back before the rest of the board is dealt, and a side pot won by a
    # different player from the main pot.
    "full-table": {"bots": ["random"] * 6 + ["calling"] * 2, "chips": 40, "seed": 1264},
    # Blinds of 5 and 10. The first hand, which goes to a showdown on the river, leaves the button
    # with 3 chips. In the second they're the big blind, all-in for 3, and everyone folds to them,
    # so the small blind gets back the 2 the big blind can't match.
    "short-big-blind": {"bots": ["random"] * 3, "chips": 25, "small_blind": 5, "big_blind": 10,
                        "seed": 573, "max_hands": 2},
    # One hand at each of the other table sizes, so the review page draws all of them. Each has a
    # moment with every seat betting and goes on to a showdown on the river.
    "four-seats": {"bots": ["aggressive", "random", "random", "calling"],
                   "chips": 20, "seed": 939, "max_hands": 1},
    "five-seats": {"bots": ["aggressive", "random", "random", "random", "calling"],
                   "chips": 20, "seed": 1263, "max_hands": 1},
    "six-seats": {"bots": ["aggressive", "random", "random", "random", "random", "calling"],
                  "chips": 20, "seed": 438, "max_hands": 1},
    "seven-seats": {"bots": ["aggressive", "random", "random", "random", "random", "calling",
                             "calling"],
                    "chips": 20, "seed": 295, "max_hands": 1},
}

# Games played from your seat, by scripted_move. They play the same way for the same seed.
PLAY_SAMPLES = {
    # Your turns with and without a bet to call, and with and without a raise open to you. You
    # fold, check, call, bet, raise, and raise all-in when that's all you can do. A showdown turns
    # over the bots' cards, a hand won without one keeps them face down, and you go out.
    "playing": {"opponents": ["random", "calling"], "chips": 20, "seed": 104},
}

def scripted_move(legal: dict, hand: int):
    """The act message the script answers a your_turn message's legal moves with, in that hand. It
    makes the smallest raise it can in hands 1, 4, 7 and so on, folds to a bet in hands 3, 6, 9 and
    so on, and otherwise checks or calls."""
    if hand % 3 == 1 and legal["min_raise_to"] is not None:
        return {"type": "act", "action": "raise", "amount": legal["min_raise_to"]}
    if legal["can_check"]:
        return {"type": "act", "action": "check"}
    return {"type": "act", "action": "fold" if hand % 3 == 0 else "call"}

def record(settings: dict):
    """A match's messages, exactly as the server sends them."""
    messages = []
    play_match(WatchSettings(type="start", **settings), messages.append)
    return messages

def record_play(settings: dict):
    """A game's messages, exactly as the server sends them, with the script making your moves."""
    messages = []

    def send(text: str):
        messages.append(text)
        message = json.loads(text)
        if message["type"] == "your_turn":
            move = scripted_move(message["legal"], message["table"]["hand"])
            problem = game.human.receive(json.dumps(move))
            # A move the server turns down would leave the game waiting for another forever.
            if problem is not None:
                raise ValueError(f"the script's move was turned down: {problem}")
    game = PlayGame(PlaySettings(type="start", **settings), send)
    game.play()
    return messages

def write(folder: Path = FOLDER):
    """Writes each sample as a JSON array with one message per line, for readable diffs."""
    samples = {**{name: record(settings) for name, settings in SAMPLES.items()},
               **{name: record_play(settings) for name, settings in PLAY_SAMPLES.items()}}
    for name, messages in samples.items():
        (folder / f"{name}.json").write_text("[\n" + ",\n".join(messages) + "\n]\n")

if __name__ == "__main__":
    write()
