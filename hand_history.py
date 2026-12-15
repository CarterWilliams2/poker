"""Hand histories: saving the events of a Game or Match as JSON lines, and reading them back.

Uses: replaying hands, such as in the UI, and training data. HandHistoryWriter is an on_event
callback, so it gets the events from game.py and match.py as they happen. read_records reads a
file back as plain dicts, and record_events turns a record back into the events it came from.

The format
----------
A file is JSON lines: one JSON object per line, UTF-8, written with no spaces. There's one line
per hand rather than per event, so every hand line stands on its own. A trainer can shuffle or
sample them, and a replay can load one hand, without rebuilding state from earlier lines. Match
level facts get lines of their own. Every line has:

- "type": "match", "hand", "busted" or "match_over".
- "format": the format version, 1 or 2 (FORMATS below). A reader should refuse a version it
  doesn't know. Adding keys keeps the version; changing or removing any bumps it. Format 2 adds
  antes and blind levels, and since antes change how a stack adds up, it's a new version: a
  match with a blind schedule that has more than one level or any ante is written in format 2,
  every line of it. A match with fixed blinds and no ante is written in format 1, byte for
  byte as before format 2 existed, so readers of format 1 can still read it.
- "match": which match the line belongs to, counting from 1 for each HandHistoryWriter. Use
  one writer per file: lines from two writers in one file would repeat match numbers, so a
  reader would merge unrelated games. The exception is a match restored by saved_match, whose
  new writer carries on its numbering with resume_match.

Cards are strings, rank then suit: "10H", "AS", "2C". Ranks are 2-10, J, Q, K and A, and suits
H, D, C and S. Streets are "preflop", "flop", "turn" and "river", and actions "fold", "check",
"call" and "raise", the values of game.Street and game.Action. Players are named, and every
name in a match is different.

A "match" line comes first, before any of its hands:
    players         names in seating order, the first one starting on the button
    starting_chips  every player's stack before hand 1
    small_blind, big_blind  the blind sizes, which a short stack may post less than. In
                    format 2, the first level's.
    max_hands       the most hands the match will play, or null for no limit
    info            anything else the caller recorded, such as {"deal": 3}, or {}
In format 2 it also has:
    levels          the blind schedule's levels in order, as {"small_blind", "big_blind",
                    "ante", "big_blind_ante"}, like blinds.BlindLevel
    hands_per_level how many hands each level lasts, the last one lasting the rest of the
                    match, or null when there's one level

A "hand" line is one whole hand, written once its last pot is paid:
    hand        the hand number in the match, from 1
    small_blind, big_blind  the blind sizes again, so the line stands alone. In format 2,
                the sizes at this hand's level.
    button      who has the button
    seats       everyone dealt in, from the button round the table, as
                {"name", "chips", "cards"}: chips is the stack before the antes and blinds,
                and cards the two hole cards, folded players' included
    blinds      {"small": {"name", "amount"}, "big": {"name", "amount"}}, the chips each blind
                actually put in. With two players the button posts the small blind.
    actions     every decision in order, as {"name", "street", "action", "amount"}: amount is
                the player's total bet this round after a call or raise, and 0 for a check or
                fold, like game.ActionTaken
    board       the community cards dealt, 0, 3, 4 or 5 of them. A street with no actions in
                it, after everyone but one is all-in, was still dealt.
    showdown    the hands shown, as {"name", "cards"} from the button, or null when everyone
                else folded
    pots        each pot paid, as {"amount", "eligible", "winners", "shares", "uncalled"}, like
                game.PotAwarded: eligible and winners run from the first player left of the
                button, shares are the chips each winner got in the same order, the first
                taking any odd chips, and uncalled is how much of the pot was its winner's own
                bet coming back unmatched. Only the last pot can have uncalled chips, except
                in format 2 (see game.Payout).
In format 2 it also has, after "hand":
    level       the hand's blind level, counting from 1
after "big_blind":
    ante        the ante at this level, 0 for none
    big_blind_ante  whether the big blind posts one ante for the table, rather than each
                player posting their own
and after "blinds":
    antes       the antes put in, as {"name", "amount"}: everyone dealt in from the button
                with each player posting, only the big blind with a big blind ante, and
                empty with no ante. A short stack puts in less (see blinds for the order).

A player's stack after the hand is their seat's chips, less their ante, less their bet on each
street, plus their shares. A bet on a street is the amount of the player's last call or raise
there, which includes any blind, or the blind alone for a blind who never called or raised.
Antes aren't part of any bet.

A "busted" line comes after the hand a player ran out of chips in, worst place first when
several do: "hand", "name" and "place", where 1 is the winner.

A "match_over" line ends a match that Match.run finished: "hands_played", and "standings",
everyone from first to last as {"name", "chips"}. A match played hand by hand with
Match.play_hand has no match_over line.

Every line holds every player's hole cards, so hide what a player shouldn't see before showing
them one.

An example hand, wrapped here but on one line in a file:
    {"type":"hand","format":1,"match":1,"hand":1,"small_blind":5,"big_blind":10,"button":"A",
     "seats":[{"name":"A","chips":100,"cards":["AS","AH"]},{"name":"B","chips":100,
     "cards":["KS","KH"]}],"blinds":{"small":{"name":"A","amount":5},"big":{"name":"B",
     "amount":10}},"actions":[{"name":"A","street":"preflop","action":"fold","amount":0}],
     "board":[],"showdown":null,"pots":[{"amount":15,"eligible":["B"],"winners":["B"],
     "shares":[15],"uncalled":5}]}
"""
import json
from typing import IO, Callable, Iterable, Iterator
from blinds import BlindLevel, BlindSchedule, blind_schedule
from card import Card
from hand_evaluator import CODE_SUITS, VALUE_RANKS
from game import (Action, ActionTaken, BlindsPosted, HandStarted, PostedAnte, PotAwarded,
                  SeatStart, Showdown, ShownHand, Street, StreetDealt)
from match import MatchEvent, MatchOver, PlayerBusted, Standing

# The newest format, and every format this module reads.
FORMAT = 2
FORMATS = (1, 2)

# The streets after preflop, with how many cards are on the board once each is dealt.
_BOARD_SIZES = [(Street.FLOP, 3), (Street.TURN, 4), (Street.RIVER, 5)]


def card_text(card: Card):
    """A card as a string, rank then suit, like "10H"."""
    return card.value + card.suit


def parse_card(text: str):
    """The Card a string like "10H" stands for."""
    if not isinstance(text, str) or text[:-1] not in VALUE_RANKS or text[-1] not in CODE_SUITS:
        raise ValueError(f"Invalid card: {text!r}")
    return Card(text[:-1], text[-1])


def _texts(cards):
    return [card_text(card) for card in cards]


def _cards(texts):
    return tuple(parse_card(text) for text in texts)


class HandHistoryWriter:
    """Writes events to a text file as hand history lines, in the format described above.

    Pass it as a Game or Match's on_event. Call start_match before each match's first hand,
    which writes the match line, and raises ValueError if a match's hands arrive without
    one. Each hand line is written as soon as the hand's last pot is paid. Match numbers count
    from 1 for each writer, so use one writer per file, except to carry on a restored match
    with resume_match. If on_event is given, every event is passed on to it after being
    recorded, so the writer can sit in front of another callback. The caller opens and closes
    the file.
    """

    def __init__(self, file: IO[str], on_event: Callable[[MatchEvent], None] | None = None):
        self._file = file
        self._on_event = on_event
        self._match = 0
        self._format = 1
        self._schedule: BlindSchedule | None = None
        self._blind_sizes = (0, 0)
        # The hand number the next HandStarted should have, or None before any start_match.
        self._next_hand: int | None = None
        self._hand: dict = {}
        # Chips put in this hand that no pot has paid out yet, and each player's bet this round.
        self._unpaid = 0
        self._round: dict[str, int] = {}

    def start_match(self, players: list[str], starting_chips: int,
                    small_blind: int | None = None, big_blind: int | None = None,
                    max_hands: int | None = None, info: dict | None = None,
                    schedule: BlindSchedule | None = None):
        """Writes a match line. The hands after it belong to this match until the next one.
        players are the names in seating order, as the Match was given them. info is anything
        else worth keeping, as long as json can write it. The blinds and schedule are the
        Match's: with a schedule, small_blind and big_blind can be None, and the match is
        written in format 2 unless the schedule is fixed blinds with no ante. Each hand must be
        at the level and blinds they give it, so a match with antes given only its blinds is
        refused at its first hand rather than written in format 1 without them."""
        schedule = blind_schedule(small_blind, big_blind, schedule)
        first = schedule.levels[0]
        self._match += 1
        self._schedule = schedule
        self._format = 1 if schedule.is_fixed_blinds else 2
        self._blind_sizes = (first.small_blind, first.big_blind)
        self._next_hand = 1
        record = {"type": "match", "format": self._format, "match": self._match,
                  "players": list(players), "starting_chips": starting_chips,
                  "small_blind": first.small_blind, "big_blind": first.big_blind,
                  "max_hands": max_hands, "info": dict(info or {})}
        if self._format == 2:
            record["levels"] = [{"small_blind": level.small_blind, "big_blind": level.big_blind,
                                 "ante": level.ante, "big_blind_ante": level.big_blind_ante}
                                for level in schedule.levels]
            record["hands_per_level"] = schedule.hands_per_level
        self._write(record)

    def resume_match(self, number: int, hands_played: int, schedule: BlindSchedule):
        """Carries on writing match number, whose match line and first hands_played hands are
        already in the file, so a match restored by saved_match can keep adding to the same
        file, opened for appending. No line is written, and the next hand must be
        hands_played + 1. schedule is the match's, as match.game.schedule has it. A later
        start_match numbers its match after this one."""
        if number < 1 or hands_played < 0:
            raise ValueError(f"Can't resume match {number} after {hands_played} hands: matches "
                             f"count from 1, and hands from 0.")
        self._match = number
        self._schedule = schedule
        self._format = 1 if schedule.is_fixed_blinds else 2
        first = schedule.levels[0]
        self._blind_sizes = (first.small_blind, first.big_blind)
        self._next_hand = hands_played + 1

    def __call__(self, event: MatchEvent):
        self._record(event)
        if self._on_event is not None:
            self._on_event(event)

    def _write(self, record: dict):
        self._file.write(json.dumps(record, separators=(",", ":")) + "\n")

    def _line(self, kind: str, **fields):
        return {"type": kind, "format": self._format, "match": self._match, **fields}

    def _record(self, event: MatchEvent):
        if isinstance(event, HandStarted):
            # A hand that doesn't follow on from the last one is from a match nobody started.
            if event.hand != self._next_hand:
                raise ValueError(f"Hand {event.hand} doesn't follow on from match {self._match}. "
                                 "Call start_match before each match's first hand.")
            # Otherwise the lines would have the wrong blinds, or leave out antes and levels,
            # which format 1 has nowhere to put.
            level, stakes = self._schedule.level(event.hand), self._schedule.stakes(event.hand)
            if (event.level, event.stakes) != (level, stakes):
                raise ValueError(f"Hand {event.hand} is at level {event.level}, {event.stakes}, "
                                 f"but match {self._match} was started with level {level}, "
                                 f"{stakes} for it. Give start_match the blinds or schedule the "
                                 f"match plays.")
            self._next_hand = event.hand + 1
            seats = [{"name": s.name, "chips": s.chips, "cards": _texts(s.cards)}
                     for s in event.seats]
            if self._format == 1:
                small, big = self._blind_sizes
                self._hand = self._line(
                    "hand", hand=event.hand, small_blind=small, big_blind=big,
                    button=event.button, seats=seats, blinds=None, actions=[], board=[],
                    showdown=None, pots=[])
            else:
                stakes = event.stakes
                self._hand = self._line(
                    "hand", hand=event.hand, level=event.level,
                    small_blind=stakes.small_blind, big_blind=stakes.big_blind,
                    ante=stakes.ante, big_blind_ante=stakes.big_blind_ante, button=event.button,
                    seats=seats, blinds=None, antes=[], actions=[], board=[], showdown=None,
                    pots=[])
        elif isinstance(event, BlindsPosted):
            self._hand["blinds"] = {"small": {"name": event.small_blind, "amount": event.small_amount},
                                    "big": {"name": event.big_blind, "amount": event.big_amount}}
            if self._format == 2:
                self._hand["antes"] = [{"name": ante.name, "amount": ante.amount}
                                       for ante in event.antes]
            self._round = {event.small_blind: event.small_amount, event.big_blind: event.big_amount}
            self._unpaid = (event.small_amount + event.big_amount
                            + sum(ante.amount for ante in event.antes))
        elif isinstance(event, ActionTaken):
            self._hand["actions"].append({"name": event.name, "street": event.street.value,
                                          "action": event.action.value, "amount": event.amount})
            if event.action in (Action.CALL, Action.RAISE):
                self._unpaid += event.amount - self._round.get(event.name, 0)
                self._round[event.name] = event.amount
        elif isinstance(event, StreetDealt):
            self._hand["board"] = _texts(event.board)
            self._round = {}
        elif isinstance(event, Showdown):
            self._hand["showdown"] = [{"name": h.name, "cards": _texts(h.cards)}
                                      for h in event.hands]
        elif isinstance(event, PotAwarded):
            self._hand["pots"].append({"amount": event.amount, "eligible": list(event.eligible),
                                       "winners": list(event.winners),
                                       "shares": list(event.shares), "uncalled": event.uncalled})
            # The pots add up to every chip put in, so the hand is over once they're all paid.
            self._unpaid -= event.amount
            if self._unpaid == 0:
                self._write(self._hand)
        elif isinstance(event, PlayerBusted):
            self._write(self._line("busted", hand=self._hand["hand"], name=event.name,
                                   place=event.place))
        else:
            self._write(self._line("match_over", hands_played=event.hands_played,
                                   standings=[{"name": s.name, "chips": s.chips}
                                              for s in event.standings]))


def read_records(lines: Iterable[str]) -> Iterator[dict]:
    """Reads hand history lines, from an open file or any strings, as plain dicts in file
    order. Blank lines are skipped. Raises ValueError for a line that isn't a JSON object, or
    is in a format version this module doesn't know."""
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, RecursionError) as error:
            raise ValueError(f"Line {number} cannot be read as JSON: {error}") from error
        if not isinstance(record, dict):
            raise ValueError(f"Line {number} isn't a JSON object.")
        version = record.get("format")
        # True equals 1 in Python, so check the type as well as the value.
        if type(version) is not int or version not in FORMATS:
            raise ValueError(f"Line {number} is in format {version!r}, but only formats "
                             f"{' and '.join(map(str, FORMATS))} can be read.")
        yield record


def record_events(record: dict) -> list[MatchEvent]:
    """The events a record was written from, in the order they happened. Cards come back as
    new Card objects equal by rank and suit to the originals. A match line has no event
    of its own. Reject records whose cards or actions would be lost or reordered."""
    kind = record["type"]
    if kind == "busted":
        return [PlayerBusted(record["name"], record["place"])]
    if kind == "match_over":
        return [MatchOver(record["hands_played"],
                          tuple(Standing(s["name"], s["chips"]) for s in record["standings"]))]
    if kind == "match":
        return []
    if kind != "hand":
        raise ValueError(f"Unknown history record type: {kind!r}")
    blinds = record["blinds"]
    # Format 1 has no levels or antes: every hand is at level 1 with no ante.
    stakes = BlindLevel(record["small_blind"], record["big_blind"], record.get("ante", 0),
                        record.get("big_blind_ante", False))
    events: list[MatchEvent] = [
        HandStarted(record["hand"], record["button"], blinds["small"]["name"],
                    blinds["big"]["name"],
                    tuple(SeatStart(s["name"], s["chips"], _cards(s["cards"]))
                          for s in record["seats"]),
                    record.get("level", 1), stakes),
        BlindsPosted(blinds["small"]["name"], blinds["small"]["amount"],
                     blinds["big"]["name"], blinds["big"]["amount"],
                     tuple(PostedAnte(a["name"], a["amount"]) for a in record.get("antes", [])))]
    board = record["board"]
    streets = [(Street.PREFLOP, 0)] + [(s, size) for s, size in _BOARD_SIZES if len(board) >= size]
    if len(board) != streets[-1][1]:
        raise ValueError(f"Invalid board size: {len(board)}")
    actions = record["actions"]
    index = 0
    dealt = 0
    for street, size in streets:
        if size:
            events.append(StreetDealt(street, _cards(board[dealt:size]), _cards(board[:size])))
            dealt = size
        while index < len(actions) and actions[index]["street"] == street.value:
            action = actions[index]
            events.append(ActionTaken(action["name"], street, Action(action["action"]),
                                      action["amount"]))
            index += 1
    if index < len(actions):
        raise ValueError(f"Action {index + 1} has an invalid or out-of-order street: "
                         f"{actions[index]['street']!r}")
    if record["showdown"] is not None:
        events.append(Showdown(tuple(ShownHand(h["name"], _cards(h["cards"]))
                                     for h in record["showdown"])))
    events.extend(PotAwarded(p["amount"], tuple(p["eligible"]), tuple(p["winners"]),
                             p["uncalled"], tuple(p["shares"])) for p in record["pots"])
    return events
