import queue
import random
import threading
from typing import Callable, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from server.engine import MAX_PLAYERS, MIN_PLAYERS, Action, TableView
from server.watch import MatchReporter, TableSettings, bot_seats, known_bots, parse, pick_seed

# The person playing, in whichever seat they chose. The web app draws them at the bottom.
YOU = "You"

# Who you play against unless the start message says otherwise: the best bot, one that calls
# everything and so shows its cards often, and one whose moves are anyone's guess.
OPPONENTS = ["tuned", "calling", "random"]

class PlaySettings(TableSettings):
    """The start message for playing, which chooses your opponents and your seat."""
    opponents: list[str] = Field(default_factory=lambda: list(OPPONENTS),
                                 min_length=MIN_PLAYERS - 1, max_length=MAX_PLAYERS - 1)
    # Counting from 1, the seat with the button in the first hand. The bots sit in the others, in
    # the order of opponents.
    seat: int = Field(default=1, ge=1)

    @field_validator("opponents")
    @classmethod
    def opponents_exist(cls, opponents: list[str]):
        return known_bots(opponents)

    @model_validator(mode="after")
    def seat_at_the_table(self):
        seats = len(self.opponents) + 1
        if self.seat > seats:
            raise ValueError(f"seat: there are only {seats} seats")
        return self

class Move(BaseModel):
    """An act message, your move when it's your turn."""
    model_config = ConfigDict(strict=True, extra="forbid")

    type: Literal["act"]
    action: Literal["fold", "check", "call", "raise"]
    # For a raise, the total to bet this round, like the amount in an action message. Only a raise
    # has one. An amount of null counts as none, the same as leaving it out.
    amount: int | None = None

    @model_validator(mode="after")
    def amount_only_for_a_raise(self):
        if self.action == "raise" and self.amount is None:
            raise ValueError("amount: a raise needs the total to raise to")
        if self.action != "raise" and self.amount is not None:
            raise ValueError(f"amount: only a raise has one, not a {self.action}")
        return self

class PlayerLeft(Exception):
    """The browser went away, so there's nobody to play your seat."""

# Waiting for a move gets this instead once the browser has gone.
LEFT = object()

class HumanAgent:
    """Plays a seat for a person in a browser, following the engine's Agent protocol.

    The match calls it on its own thread when it's the person's turn. It tells the browser through
    on_turn and waits for a move, which the server's event loop hands over with receive. receive
    checks each move against the view's legal moves first, so the match only ever gets legal ones.
    """

    def __init__(self, on_turn: Callable):
        self._on_turn = on_turn
        self._moves = queue.Queue()
        # The legal moves while it's the person's turn, and None the rest of the time. receive
        # runs on another thread, so both read and change it under the lock.
        self._lock = threading.Lock()
        self._legal = None

    def __call__(self, view: TableView):
        # Ready for a move before the browser hears it's its turn, so even a quick one counts.
        with self._lock:
            self._legal = view.legal
        self._on_turn(view.legal)
        move = self._moves.get()
        if move is LEFT:
            raise PlayerLeft
        return move

    def receive(self, text: str):
        """Takes a message from the browser, and passes it to the match if it's a move it can make
        now. Otherwise it says what's wrong, for the browser to hear, and keeps waiting."""
        try:
            move = parse(Move, text)
        except ValueError as error:
            return str(error)
        with self._lock:
            problem = self._problem_with(move)
            if problem is None:
                self._legal = None
                self._moves.put((Action(move.action), move.amount or 0))
        return problem

    def _problem_with(self, move: Move):
        legal = self._legal
        if legal is None:
            return "it isn't your turn"
        if move.action == "check" and not legal.can_check:
            return f"you can't check when it's {legal.to_call} to call"
        if move.action == "call" and not legal.can_call:
            return "there's nothing to call, so check instead"
        if move.action == "raise":
            return self._problem_with_raise(legal, move.amount)
        return None

    @staticmethod
    def _problem_with_raise(legal, amount: int):
        # The engine says which totals it takes: every one from min_raise_to to max_raise_to, and
        # none at all when calling already puts you all-in, nobody could call a raise, or a short
        # all-in hasn't reopened the betting.
        if not legal.can_raise:
            return "you can't raise now"
        if legal.min_raise_to <= amount <= legal.max_raise_to:
            return None
        if legal.min_raise_to == legal.max_raise_to:
            return f"you can only raise all-in, to {legal.max_raise_to}"
        return f"you can raise to {legal.min_raise_to} to {legal.max_raise_to}, not {amount}"

    def leave(self):
        """Ends the game: the next time the match waits for a move, it raises PlayerLeft."""
        self._moves.put(LEFT)

class PlayGame:
    """You at a table with bots, reported as you see it: one JSON message per thing that happens,
    passed to send, with everyone else's cards face down until a showdown. The game ends when one
    player has all the chips or you have none.

    play runs the game, and waits on human whenever it's your turn. Without a seed, it picks one,
    which the first message reports, so any game can be replayed with the same moves.
    """

    def __init__(self, settings: PlaySettings, send: Callable[[str], None]):
        seed = pick_seed(settings)
        # Seeds the bots and then the deck, the way server/watch.py does.
        rng = random.Random(seed)
        self.human = HumanAgent(self._your_turn)
        # Each bot is numbered by its seat, skipping yours, and seeded in the order of opponents,
        # so the same seed shuffles the deck the same way whichever seat you take.
        seat = settings.seat
        numbers = [number for number in range(1, len(settings.opponents) + 2) if number != seat]
        bots = bot_seats(settings.opponents, rng, numbers)
        seats = [*bots[:seat - 1], (YOU, self.human), *bots[seat - 1:]]
        self._reporter = MatchReporter(settings, seats, seed, random.Random(rng.random()), send,
                                       viewer=YOU)

    def _your_turn(self, legal):
        self._reporter.report_turn(legal)

    def play(self):
        self._reporter.play()
