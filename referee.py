"""A referee for matches of no-limit Texas hold'em: it follows a Match's events as they happen
and checks each one against the rules and the chip counts.

It keeps its own count of every stack, bet and pot from the events alone, so it checks the
engine rather than trusting it. stress_testing.py plays thousands of seeded hands past it.
"""
import dataclasses
import json
from collections import Counter
from enum import Enum
from blinds import BlindSchedule, blind_schedule
from card import Card
from game import (Action, ActionTaken, BlindsPosted, HandStarted, PotAwarded, Showdown, Street,
                  StreetDealt)
from hand_evaluator import evaluate
from hand_history import card_text, read_records, record_events
from match import MatchEvent, MatchOver, PlayerBusted
from table_view import ActionRecord, HandResult, LegalActions, PotResult, SeatView, TableView

# The odd spots a Referee counts in seen, which stress tests check they reached.
SPOTS = ("hands", "showdowns", "side pots", "split pots", "odd chips", "uncalled bets",
         "short blinds", "calls all-in for less", "short all-in raises",
         "raises closed by a short all-in", "boards run out with no betting left",
         "everyone all-in", "folded chips returned", "buttons moved for heads-up", "busted",
         "matches over", "antes", "big blind antes", "all-in for the ante",
         "chips returned to several folded players", "levels went up")

_NEXT_STREET = {Street.PREFLOP: Street.FLOP, Street.FLOP: Street.TURN, Street.TURN: Street.RIVER}
_NEW_CARDS = {Street.FLOP: 3, Street.TURN: 1, Street.RIVER: 1}


class RuleBroken(Exception):
    """An event broke the rules, or lost or made chips. The message says where."""


def plain(value):
    """An event with its cards written like "AS", so events can be compared, since Cards only
    equal themselves."""
    if isinstance(value, (str, int, Enum)) or value is None:
        return value
    if isinstance(value, Card):
        return card_text(value)
    if isinstance(value, (tuple, list)):
        return tuple(plain(item) for item in value)
    return (type(value).__name__,
            *(plain(getattr(value, field.name)) for field in dataclasses.fields(value)))


class HistoryCheck:
    """A file for a HandHistoryWriter to write to, which keeps each line only until a Referee
    has checked it. Give the same one to both, and the referee checks that every line reads
    back as the events it was written from."""

    def __init__(self):
        self.lines: list[str] = []

    def write(self, text: str):
        self.lines.append(text)


class Referee:
    """Checks the events of one match after another, as a Match's on_event, and raises
    RuleBroken at the first that breaks the rules of no-limit Texas hold'em:

    - Each hand: the button moves on to the next player with chips, except that heads-up the
      last hand's big blind takes it if still in, so nobody posts the big blind twice in a row.
      Everyone with chips is dealt in with the stack the last hand left them, the blinds sit in
      the right seats and post what they owe or all they have, and no card is dealt twice.
    - Blind levels and antes: each hand is at the level the schedule says for its number, which
      only goes up between hands, one level every hands_per_level hands until the last. Each
      player's ante is posted by everyone before the blinds, and a big blind ante by the big
      blind after the blind, each of what's owed or all that's left. A big blind ante is dead
      money: it goes in the main pot and nobody has to match it.
    - Each action: it's the turn of the player making it, and the move is one LegalActions
      would offer: a check only with nothing to call, and a call only with something to call,
      of all it costs or all the player has. A raise is only allowed when someone else could
      still call it, to at least a full raise or all in, and, for a player who has already
      acted this round, only once the bet has gone up by a full raise since. So a short
      all-in raise doesn't reopen the betting.
    - Each street is dealt only once the betting is over and two or more players are left,
      and there's a showdown only after the river, of the two or more hands still in.
    - Each pot holds what everyone put in between one level and the next of what the players
      still in put in. Only players who put in at least its level can win it, and it goes to
      the best of their hands, split evenly with any odd chips to the first. The top bettor's
      chips nobody matched come back as the last pot's uncalled chips. A folded player's chips
      over the top level come back to them in a pot of their own after the others, since an
      all-in player only wins what they put in from each other player. Either way, only the
      last pot ever has chips coming back, except that with each player posting an ante,
      several folded players can each get some back, in pots of their own at the end. Chips
      coming back to a folded player are also checked against why they can, from the betting
      rather than the pots (see _check_folded_chips_returned).
    - What a player is shown before they act is the table as it is, and what they could win
      by calling is what the pots would be if they did (see check_view).
    - Chips: no stack is ever negative, and the stacks plus the chips put in this hand always
      add up to what the match started with. Everyone who runs out is reported busted after
      the hand, worst place first (with a big blind ante, by their stacks after the ante, as
      Poker TDA Rule 22 has it), and MatchOver's standings are the real stacks.

    A HandStarted with hand 1 starts a new match, so one Referee can follow a Simulation or a
    CashSimulation. small_blind and big_blind are the match's blind sizes, or schedule its
    blind schedule, as Match takes them. history, if given, is the HistoryCheck a
    HandHistoryWriter in front of this referee writes to, and each line is checked once its
    hand, busted player or match is over.

    seen counts the odd spots in SPOTS the events went through, so a run can show what it
    covered. check_view, check_hand_over and check_payouts check what the engine shows
    players before they act and after each hand, and the Payouts it keeps, against the same
    count.
    """

    def __init__(self, small_blind: int | None, big_blind: int | None,
                 history: HistoryCheck | None = None, schedule: BlindSchedule | None = None):
        schedule = blind_schedule(small_blind, big_blind, schedule)
        # Only the schedule's data is used: the level of each hand is worked out here.
        self._levels = schedule.levels
        self._hands_per_level = schedule.hands_per_level
        self._fixed_blinds = len(self._levels) == 1 and self._levels[0].ante == 0
        self._level = 1
        self._stakes = self._levels[0]
        self._dead = 0
        self._dead_from = None
        self._history = history
        self.seen: Counter = Counter()
        self._match = 0
        self._number = 0
        # The match's players in seat order, and their chips not in the pot.
        self._table: list[str] = []
        # The players dealt into the current or last hand, from the button.
        self._seats: list[str] = []
        self._stacks: dict[str, int] = {}
        self._button = ""
        self._out: list[str] = []
        # Players who ran out in the last hand and aren't reported busted yet, in the order
        # they should be.
        self._to_bust: list[str] = []
        self._over = True
        # Events not yet checked against the history.
        self._unwritten: list[MatchEvent] = []
        # The hand being played: None between hands, else "blinds", "betting" or "pots".
        self._phase: str | None = None
        self.last_pots: list[PotAwarded] = []
        # What check_hand_over expects everyone dealt into the last hand to be told, once it's
        # worked out.
        self._result: dict | None = None
        self._handlers = {HandStarted: self._hand_started, BlindsPosted: self._blinds_posted,
                          ActionTaken: self._action_taken, StreetDealt: self._street_dealt,
                          Showdown: self._showdown, PotAwarded: self._pot_awarded,
                          PlayerBusted: self._player_busted, MatchOver: self._match_over}

    # Following the events

    def __call__(self, event: MatchEvent):
        self._unwritten.append(event)
        handler = self._handlers.get(type(event))
        if handler is None:
            self._fail(f"got {event!r}, which isn't a match event")
        handler(event)

    def finish(self):
        """Checks the last match isn't left half done: its last hand paid and everyone who ran
        out reported busted. Returns seen."""
        if self._phase is not None:
            self._fail("the events stopped part way through a hand")
        if self._to_bust:
            self._fail(f"{', '.join(self._to_bust)} ran out of chips but weren't reported busted")
        if self._history is not None and self._history.lines:
            self._fail("the hand history has lines no event finished")
        return self.seen

    def _fail(self, message: str):
        raise RuleBroken(f"Match {self._match}, hand {self._number}: {message}.")

    def _check(self, condition: bool, message: str):
        if not condition:
            self._fail(message)

    def _hand_started(self, event: HandStarted):
        self._check(self._phase is None, "a hand started before the last one was paid")
        self._check(not self._to_bust, f"a hand started before {', '.join(self._to_bust)} "
                                       f"were reported busted")
        names = [seat.name for seat in event.seats]
        self._check(len(set(names)) == len(names) >= 2,
                    f"a hand needs two or more different players, got {names}")
        if event.hand == 1:
            self._start_match(event)
        else:
            self._check(not self._over and event.hand == self._number + 1,
                        f"hand {event.hand} doesn't follow on from hand {self._number} of a "
                        f"match still being played")
            self._number = event.hand
            with_chips = [name for name in self._table if self._stacks[name] > 0]
            after = self._table.index(self._button) + 1
            button = next(name for name in self._table[after:] + self._table[:after]
                          if self._stacks[name] > 0)
            # Heads-up, the last hand's big blind takes the button if still in, so nobody posts
            # the big blind twice in a row, as the Poker TDA rule "Button in Heads-up" has it.
            last_big_blind = self._blinds[1]
            if len(with_chips) == 2 and last_big_blind in with_chips:
                self.seen["buttons moved for heads-up"] += button != last_big_blind
                button = last_big_blind
            at = with_chips.index(button)
            self._check(names == with_chips[at:] + with_chips[:at],
                        f"dealt in {names}, but everyone with chips from the next button, "
                        f"{button}, is {with_chips[at:] + with_chips[:at]}")
            self._check(all(seat.chips == self._stacks[seat.name] for seat in event.seats),
                        "a stack isn't what the last hand left it")
            # A new level starts every hands_per_level hands, until the last.
            if (self._hands_per_level is not None and self._level < len(self._levels)
                    and (event.hand - 1) % self._hands_per_level == 0):
                self._level += 1
                self.seen["levels went up"] += 1
        self._stakes = self._levels[self._level - 1]
        self._check((event.level, event.stakes) == (self._level, self._stakes),
                    f"hand {event.hand} is at level {event.level}, {event.stakes}, not level "
                    f"{self._level}, {self._stakes}")
        # Seats run from the button.
        self._check(event.button == names[0], f"the button is {event.button}, not {names[0]}")
        self._button = names[0]
        # Heads-up the button posts the small blind.
        self._blinds = tuple(names[:2] if len(names) == 2 else names[1:3])
        self._check((event.small_blind, event.big_blind) == self._blinds,
                    f"the blinds are {event.small_blind} and {event.big_blind}, not "
                    f"{' and '.join(self._blinds)}")
        dealt = [card_text(card) for seat in event.seats for card in seat.cards]
        self._check(all(len(seat.cards) == 2 for seat in event.seats),
                    "everyone is dealt two cards")
        self._check(len(set(dealt)) == len(dealt), "a card was dealt twice")
        self._seats = names
        self._cards = {seat.name: tuple(seat.cards) for seat in event.seats}
        self._dealt = set(dealt)
        self._board: list[Card] = []
        self._street = Street.PREFLOP
        self._folded: set[str] = set()
        # Every chip each player put in this hand, antes included.
        self._put_in = {name: 0 for name in names}
        # A big blind ante, which nobody has to match, and who put it in.
        self._dead = 0
        self._dead_from = None
        self._start_chips = {seat.name: seat.chips for seat in event.seats}
        # Every action this hand, as the history a TableView shows.
        self._records: list[ActionRecord] = []
        self._ran_out = False
        self.last_pots = []
        self._phase = "blinds"
        self._start_round()

    def _start_match(self, event: HandStarted):
        self._match += 1
        self._number = 1
        self._level = 1
        self._table = [seat.name for seat in event.seats]
        self._stacks = {seat.name: seat.chips for seat in event.seats}
        self._check(all(chips > 0 for chips in self._stacks.values()),
                    "a match started with a player who has no chips")
        self._out = []
        self._over = False

    def _start_round(self):
        self._round = {name: 0 for name in self._seats}
        self._bet = 0
        self._full_raise = self._stakes.big_blind
        # The bet each player faced after their last action this round.
        self._faced: dict[str, int] = {}
        self._queue_round()

    def _queue_round(self):
        """Queues everyone who can act, from the first to act in this round."""
        count = len(self._seats)
        if self._street == Street.PREFLOP:
            # Left of the big blind, which heads-up is the button.
            first = 0 if count == 2 else 3 % count
        else:
            # Left of the button, which heads-up is the big blind.
            first = 1 % count
        order = self._seats[first:] + self._seats[:first]
        self._to_act = [name for name in order if self._can_act(name)]

    def _can_act(self, name: str):
        return name not in self._folded and self._stacks[name] > 0

    def _in_hand(self):
        return [name for name in self._seats if name not in self._folded]

    def _bet_chips(self, name: str, total: int):
        """Moves name's bet this round up to total."""
        chips = total - self._round[name]
        self._stacks[name] -= chips
        self._put_in[name] += chips
        self._round[name] = total

    def _matched(self, name: str):
        """What name put in that the others have to match to win it: all of it, but a big
        blind ante."""
        return self._put_in[name] - (self._dead if name == self._dead_from else 0)

    def _post_antes(self, names: list[str]):
        """Has each of names put in the ante, or all they have left, before or after the
        blinds as the kind of ante has it. Returns the antes, as (name, amount) pairs."""
        posted = []
        for name in names:
            amount = min(self._stacks[name], self._stakes.ante)
            self._stacks[name] -= amount
            self._put_in[name] += amount
            self.seen["all-in for the ante"] += amount > 0 and self._stacks[name] == 0
            posted.append((name, amount))
        return posted

    def _blinds_posted(self, event: BlindsPosted):
        self._check(self._phase == "blinds", "blinds were posted outside the start of a hand")
        self._check((event.small_blind, event.big_blind) == self._blinds,
                    f"{event.small_blind} and {event.big_blind} posted the blinds, not "
                    f"{' and '.join(self._blinds)}")
        stakes = self._stakes
        each_antes = stakes.ante > 0 and not stakes.big_blind_ante
        # Each player's ante goes in before the blinds, so a short stack pays it first.
        antes = self._post_antes(self._seats) if each_antes else []
        self.seen["antes"] += each_antes
        for name, amount, size in [(event.small_blind, event.small_amount, stakes.small_blind),
                                   (event.big_blind, event.big_amount, stakes.big_blind)]:
            owed = min(size, self._stacks[name])
            self._check(amount == owed, f"{name} posted {amount} for a blind of {size}, not {owed}")
            self.seen["short blinds"] += amount < size
            self._bet_chips(name, amount)
        if stakes.ante > 0 and stakes.big_blind_ante:
            # A big blind ante goes in after the big blind's blind, and is dead money.
            antes = self._post_antes([event.big_blind])
            self._dead, self._dead_from = antes[0][1], event.big_blind
            self.seen["big blind antes"] += 1
        posted = [(ante.name, ante.amount) for ante in event.antes]
        self._check(posted == antes, f"the antes were {posted}, not {antes}")
        # The bet to call is the big blind even when it's posted short.
        self._bet = stakes.big_blind
        self._phase = "betting"
        # Posting can put a blind all in, so who can act is worked out again.
        self._queue_round()

    def next_to_act(self):
        """Whose turn it is, or None when the betting round is over."""
        if self._phase != "betting" or len(self._in_hand()) < 2 or not self._to_act:
            return None
        name = self._to_act[0]
        others_can_act = any(self._can_act(other) for other in self._seats if other != name)
        # The last player who can act has nothing to decide once they've matched the bet.
        if not others_can_act and self._round[name] >= self._bet:
            return None
        return name

    def legal_actions(self, name: str):
        """The moves the rules allow name now, as LegalActions."""
        stack = self._stacks[name]
        all_in = self._round[name] + stack
        to_call = min(self._bet - self._round[name], stack)
        faced = self._faced.get(name)
        can_raise = (all_in > self._bet
                     and any(self._can_act(other) for other in self._seats if other != name)
                     and (faced is None or self._bet - faced >= self._full_raise))
        return LegalActions(self._round[name] == self._bet, to_call,
                            min(self._bet + self._full_raise, all_in) if can_raise else None,
                            all_in if can_raise else None)

    def _action_taken(self, event: ActionTaken):
        self._check(self._phase == "betting" and event.street == self._street,
                    f"{event.name} acted on the {event.street.value} outside its betting")
        turn = self.next_to_act()
        self._check(turn is not None, f"{event.name} acted after the betting round was over")
        self._check(event.name == turn, f"{event.name} acted out of turn, before {turn}")
        legal = self.legal_actions(turn)
        action, amount = event.action, event.amount
        self._check(type(amount) is int, f"{turn} bet {amount!r}, which isn't a whole number")
        move = f"{turn} can't {action.value} {amount}"
        if action in (Action.FOLD, Action.CHECK):
            self._check(amount == 0, move)
            self._check(action == Action.FOLD or legal.can_check, f"{move} facing a bet")
        elif action == Action.CALL:
            self._check(legal.can_call, f"{move} with nothing to call")
            self._check(amount == self._round[turn] + legal.to_call,
                        f"{move}: calling makes {self._round[turn] + legal.to_call}")
            self.seen["calls all-in for less"] += legal.to_call < self._bet - self._round[turn]
        else:
            self._check(legal.can_raise, f"{move}: raising isn't open")
            self._check(legal.min_raise_to <= amount <= legal.max_raise_to,
                        f"{move}: raises run from {legal.min_raise_to} to {legal.max_raise_to}")
        # Raising was only closed because the bet went up by less than a full raise since
        # this player last acted.
        faced = self._faced.get(turn)
        self.seen["raises closed by a short all-in"] += (
            faced is not None and self._bet > faced and not legal.can_raise
            and self._round[turn] + self._stacks[turn] > self._bet
            and any(self._can_act(other) for other in self._seats if other != turn))

        if action == Action.FOLD:
            self._folded.add(turn)
        elif action in (Action.CALL, Action.RAISE):
            self._bet_chips(turn, amount)
        self._to_act.pop(0)
        if action == Action.RAISE:
            raised_by = amount - self._bet
            self.seen["short all-in raises"] += raised_by < self._full_raise
            self._full_raise = max(self._full_raise, raised_by)
            self._bet = amount
            # Everyone else who can act gets to answer it, in turn from the raiser.
            at = self._seats.index(turn) + 1
            self._to_act = [name for name in self._seats[at:] + self._seats[:at - 1]
                            if self._can_act(name)]
        self._faced[turn] = self._bet
        self._records.append(ActionRecord(event.name, event.street, event.action, event.amount))

    def _betting_over(self, what: str):
        self._check(self._phase == "betting", f"{what} outside the betting")
        turn = self.next_to_act()
        self._check(turn is None, f"{what} while it was still {turn}'s turn")

    def _street_dealt(self, event: StreetDealt):
        self._betting_over(f"the {event.street.value} was dealt")
        self._check(len(self._in_hand()) >= 2,
                    f"the {event.street.value} was dealt after everyone else folded")
        expected = _NEXT_STREET.get(self._street)
        self._check(event.street == expected,
                    f"the {event.street.value} was dealt after the {self._street.value}")
        new = [card_text(card) for card in event.cards]
        self._check(len(new) == _NEW_CARDS[event.street],
                    f"the {event.street.value} has {len(new)} cards")
        self._check(not self._dealt & set(new) and len(set(new)) == len(new),
                    "a card was dealt twice")
        self._dealt |= set(new)
        self._board += event.cards
        self._check(plain(event.board) == plain(tuple(self._board)), "the board doesn't add up")
        can_act = sum(self._can_act(name) for name in self._seats)
        if can_act < 2 and not self._ran_out:
            self._ran_out = True
            self.seen["boards run out with no betting left"] += 1
            self.seen["everyone all-in"] += can_act == 0
        self._street = event.street
        self._start_round()

    def _showdown(self, event: Showdown):
        self._betting_over("there was a showdown")
        self._check(self._street == Street.RIVER, "a showdown came before the river")
        in_hand = self._in_hand()
        self._check(len(in_hand) >= 2, f"there was a showdown with only {in_hand} left in")
        self._check([hand.name for hand in event.hands] == in_hand,
                    f"the showdown showed {[hand.name for hand in event.hands]}, not {in_hand}")
        self._check(all(plain(hand.cards) == plain(self._cards[hand.name])
                        for hand in event.hands), "a hand shown isn't the one dealt")
        self.seen["showdowns"] += 1
        self._expect_pots(showdown=True)

    def _expect_pots(self, showdown: bool):
        """Works out the pots the hand should pay, once the betting is over."""
        in_hand = self._in_hand()
        self._check(showdown or len(in_hand) == 1, "pots were paid without a showdown")
        left_of_button = self._seats[1:] + self._seats[:1]
        players = [name for name in left_of_button if name not in self._folded]
        # The stacks once the betting is over, before any pot is paid.
        self._stacks_at_the_end = dict(self._stacks)
        put_in = {name: self._matched(name) for name in self._seats}
        pots = self._pots_from(put_in, players)
        top = max(players, key=lambda name: put_in[name])
        others = max(chips for name, chips in put_in.items() if name != top)
        pots[-1][2] = max(0, put_in[top] - others)
        # A folded player's chips over everyone still in come back to them, as nobody left can
        # win them. Without each player's ante, only a small blind folding to a big blind all
        # in for less has any. With them, everyone who folds to players all in for less than
        # their ante can.
        refunds = [[put_in[name] - put_in[top], (name,), put_in[name] - put_in[top]]
                   for name in left_of_button if put_in[name] > put_in[top]]
        self.seen["folded chips returned"] += bool(refunds)
        self.seen["chips returned to several folded players"] += len(refunds) > 1
        pots += refunds
        # Chips only come back from the end, from the top of the biggest bet or the refunds
        # after it, which is how the pots are built. Without each player's ante, only one can.
        returned = [number for number, pot in enumerate(pots, start=1) if pot[2] > 0]
        self._check(self._each_antes() or len(returned) <= 1,
                    f"chips came back from pots {returned} of {len(pots)}, but only the last "
                    f"pot can have any")
        self._pots = [tuple(pot) for pot in pots]
        self._phase = "pots"

    def _pots_from(self, put_in: dict[str, int], players: list[str]):
        """The pots, as [amount, eligible, 0], that what each player put in makes between one
        level and the next of what players, those still in, put in, with a big blind ante in
        the first. Without the chips coming back."""
        pots = []
        previous = 0
        for level in sorted({put_in[name] for name in players}):
            amount = sum(min(chips, level) - min(chips, previous) for chips in put_in.values())
            pots.append([amount, tuple(name for name in players if put_in[name] >= level), 0])
            previous = level
        # A big blind ante is in the main pot, whoever wins it.
        pots[0][0] += self._dead
        return pots

    def _call_odds(self, name: str):
        """What name could win if they called now, and how much of the call is at risk, as
        TableView's winnable and to_call_matched: the pots they'd then be in, less the chips
        nobody else has put in or could still put in, which only ever come back."""
        to_call = self.legal_actions(name).to_call
        put_in = {other: self._matched(other) for other in self._seats}
        put_in[name] += to_call
        pots = self._pots_from(put_in, self._in_hand())
        # Chips past everyone else's make a last pot with name alone in it, and come back,
        # but for what players still in with chips left could yet match.
        can_match = max(chips + (self._stacks[other] if other not in self._folded else 0)
                        for other, chips in put_in.items() if other != name)
        back = max(0, put_in[name] - can_match)
        return {"winnable": sum(amount for amount, eligible, _ in pots if name in eligible)
                - back, "to_call_matched": max(0, to_call - back)}

    def _pot_awarded(self, event: PotAwarded):
        if self._phase == "betting":
            self._betting_over("a pot was paid")
            self._expect_pots(showdown=False)
        self._check(self._phase == "pots", "a pot was paid outside a hand")
        if event.uncalled and event.winners and event.winners[0] in self._folded:
            self._check_folded_chips_returned(event)
        index = len(self.last_pots)
        amount, eligible, uncalled = self._pots[index]
        self._check((event.amount, event.eligible, event.uncalled) == (amount, eligible, uncalled),
                    f"paid a pot of {event.amount} that {event.eligible} could win, "
                    f"{event.uncalled} of it uncalled, but the pot is {amount}, {eligible} "
                    f"could win it and {uncalled} is uncalled")
        winners = eligible
        if len(eligible) > 1:
            scores = {name: evaluate(list(self._cards[name]) + self._board) for name in eligible}
            best = max(scores.values())
            winners = tuple(name for name in eligible if scores[name] == best)
        self._check(event.winners == winners, f"{event.winners} won a pot that {winners} should")
        share, odd = divmod(amount, len(winners))
        shares = (share + odd,) + (share,) * (len(winners) - 1)
        self._check(event.shares == shares, f"the pot was shared {event.shares}, not {shares}")
        for name, chips in zip(winners, shares):
            self._stacks[name] += chips
        self.last_pots.append(event)
        self.seen["split pots"] += len(winners) > 1
        self.seen["odd chips"] += odd > 0
        self.seen["uncalled bets"] += uncalled > 0
        if index == len(self._pots) - 1:
            self._hand_over()

    def _each_antes(self):
        return self._stakes.ante > 0 and not self._stakes.big_blind_ante

    def _check_folded_chips_returned(self, event: PotAwarded):
        """Checks a pot paying chips back to a player who folded against why that can happen,
        from the betting rather than from the pots. Folding means facing a bigger bet than your
        own, and whoever made it put in more. So folding with more in than everyone still in
        takes a bet nobody made: the full big blind over a big blind all in for less, before
        anyone has put in that much, so the hand had no raise. The only chips put in without
        choosing to are the blinds and antes, and a big blind ante is dead money that's never
        matched. So without each player's ante, it's the small blind, and nobody else put in as
        much: what comes back is the most anyone put in less the next most, folded players
        included. With each player's ante, anyone who never called or raised can fold with more
        in than players all in for less than their ante, and each gets back what they put in
        less the most anyone still in put in."""
        name = event.winners[0]
        no_raise = all(record.action != Action.RAISE for record in self._records)
        raised = (f"{event.amount} came back to {name}, who folded, but there was a raise, so "
                  f"someone still in put in more")
        if not self._each_antes():
            small_blind = self._blinds[0]
            self._check(name == small_blind,
                        f"{event.amount} came back to {name}, who folded, but only the small "
                        f"blind, {small_blind}, can fold with more in than everyone still in")
            self._check(no_raise, raised)
            most, next_most = sorted(map(self._matched, self._seats), reverse=True)[:2]
            self._check(event.amount == event.uncalled == most - next_most,
                        f"{event.amount} came back to {name}, who folded, {event.uncalled} of "
                        f"it uncalled, but the most anyone put in was {most} and the next most "
                        f"{next_most}")
            return
        self._check(no_raise, raised)
        self._check(all(record.name != name or record.action == Action.FOLD
                        for record in self._records),
                    f"{event.amount} came back to {name}, who folded, but they had called or "
                    f"raised, so someone still in put in more")
        in_hand = self._in_hand()
        self._check(all(self._stacks_at_the_end[other] == 0 for other in in_hand),
                    f"{event.amount} came back to {name}, who folded, but someone still in "
                    f"wasn't all in, so had matched them")
        most_in = max(self._put_in[other] for other in in_hand)
        self._check(event.amount == event.uncalled == self._put_in[name] - most_in,
                    f"{event.amount} came back to {name}, who folded, {event.uncalled} of it "
                    f"uncalled, but they put in {self._put_in[name]} and the most anyone still "
                    f"in put in was {most_in}")

    def _hand_over(self):
        # Every bet was checked to be no more than the player had, and the pots paid were
        # checked to hold every chip put in, so these stacks are never negative and always add
        # up to what the match started with. The engine's own stacks are checked against them
        # in what each player is told now the hand is over (check_hand_over), at the next
        # HandStarted, at every view and at MatchOver.
        self.seen["hands"] += 1
        self.seen["side pots"] += sum(not pot.is_uncalled_bet for pot in self.last_pots) > 1
        ran_out = [name for name in self._table if name in self._start_chips
                   and self._stacks[name] == 0]
        # Whoever started the hand with fewer chips goes out first, in a worse place. With a
        # big blind ante, it's whoever had fewer once the ante was in, as Poker TDA Rule 22 has
        # it.
        self._to_bust = sorted(ran_out, key=lambda name: self._start_chips[name]
                               - (self._dead if name == self._dead_from else 0))
        self._phase = None
        self._result = None
        self._check_history()

    def _player_busted(self, event: PlayerBusted):
        self._check(self._phase is None and self._to_bust and event.name == self._to_bust[0],
                    f"{event.name} was reported busted, not {self._to_bust or 'nobody'}")
        place = len(self._table) - len(self._out)
        self._check(event.place == place, f"{event.name} went out in place {event.place}, "
                                          f"not {place}")
        self._out.append(self._to_bust.pop(0))
        self.seen["busted"] += 1
        self._check_history()

    def _match_over(self, event: MatchOver):
        self._check(self._phase is None and not self._to_bust and not self._over,
                    "the match was over part way through a hand, or over twice")
        alive = sorted((name for name in self._table if self._stacks[name] > 0),
                       key=lambda name: -self._stacks[name])
        standings = [(name, self._stacks[name]) for name in alive + self._out[::-1]]
        self._check(event.hands_played == self._number,
                    f"the match was over after {event.hands_played} hands, not {self._number}")
        self._check([(s.name, s.chips) for s in event.standings] == standings,
                    f"the standings are {event.standings}, not {standings}")
        self._over = True
        self.seen["matches over"] += 1
        self._check_history()

    def _check_history(self):
        events, self._unwritten = self._unwritten, []
        if self._history is None:
            return
        lines, self._history.lines = self._history.lines, []
        try:
            rebuilt = self._replay_history(lines)
        except (ValueError, KeyError, TypeError) as error:
            self._fail(f"the hand history doesn't read back: {type(error).__name__}: {error}")
        self._check(plain(rebuilt) == plain(events),
                    "the hand history reads back as different events from the ones played")

    def _replay_history(self, lines: list[str]) -> list[MatchEvent]:
        """Check the written fields and reconstruct the events in the same error context."""
        rebuilt = []
        for line, record in zip(lines, read_records(lines), strict=True):
            self._check(json.dumps(record, separators=(",", ":")) + "\n" == line,
                        "a hand history line doesn't read back to the same text")
            self._check(record["match"] == self._match,
                        f"a hand history line is for match {record['match']}")
            if record["type"] == "match":
                first = self._levels[0]
                levels = [{"small_blind": level.small_blind, "big_blind": level.big_blind,
                           "ante": level.ante, "big_blind_ante": level.big_blind_ante}
                          for level in self._levels]
                self._check((record["players"], record["small_blind"], record["big_blind"]) ==
                            (self._table, first.small_blind, first.big_blind)
                            and {record["starting_chips"]} == set(self._start_chips.values())
                            and (record["format"] == 1) == self._fixed_blinds
                            and (record["format"] == 1 or (
                                record["levels"], record["hands_per_level"]) ==
                                (levels, self._hands_per_level)),
                            "the hand history's match line isn't the match played")
            if record["type"] == "hand":
                self._check((record["small_blind"], record["big_blind"]) ==
                            (self._stakes.small_blind, self._stakes.big_blind),
                            "the hand history has the wrong blinds")
            rebuilt += record_events(record)
        return rebuilt

    # Checking what the engine shows

    def check_view(self, view: TableView, seat: str | None = None):
        """Checks the view an agent is about to decide from: it's their turn, they see the
        table as it is, and view.legal offers exactly the moves the rules allow. Given the seat
        the agent plays, it checks the view is that seat's too."""
        self._check(seat is None or view.name == seat,
                    f"{seat}'s agent was asked to act for {view.name}")
        turn = self.next_to_act()
        self._check(view.name == turn, f"{view.name} was asked to act, but it's {turn}'s turn")
        # Field by field rather than with plain, which would be slow for every decision.
        stakes = self._stakes
        expected = {
            "hand": plain(self._cards[turn]), "chips": self._stacks[turn],
            "committed_this_round": self._round[turn], "committed_this_hand": self._put_in[turn],
            "community_cards": plain(self._board), "street": self._street,
            "pot": sum(self._put_in.values()), "current_bet": self._bet,
            "min_raise": self._full_raise, "small_blind": stakes.small_blind,
            "big_blind": stakes.big_blind, "seats": self._seat_views(),
            "history": tuple(self._records), "legal": self.legal_actions(turn),
            "ante": stakes.ante, "big_blind_ante": stakes.big_blind_ante, "level": self._level,
            **self._call_odds(turn)}
        shown = {name: getattr(view, name) for name in expected}
        shown["hand"], shown["community_cards"] = plain(view.hand), plain(view.community_cards)
        self._check_fields(f"{turn} was shown", shown, expected)

    def check_hand_over(self, result: HandResult, seat: str | None = None):
        """Checks what a player is told once a hand is over: the board, every stack and what
        each player won, the actions, the pots, and the hands shown if there was a showdown.
        Given the seat the agent plays, it checks the result is for that seat."""
        self._check(seat is None or result.name == seat,
                    f"{seat}'s agent was told how the hand went for {result.name}")
        self._check(self._phase is None and result.name in self._seats,
                    f"{result.name} was told about a hand that isn't over or they weren't in")
        if self._result is None:
            # The same for everyone dealt in, so worked out once a hand.
            in_hand = self._in_hand()
            self._result = {
                "community_cards": plain(self._board), "seats": self._seat_views(),
                "history": tuple(self._records),
                "pots": tuple(PotResult(pot.amount, pot.winners) for pot in self.last_pots),
                "shown": {name: plain(self._cards[name]) for name in in_hand}
                if len(in_hand) > 1 else {},
                "won": {name: self._stacks[name] - self._start_chips[name]
                        for name in self._seats}}
        expected = self._result
        told = {name: getattr(result, name) for name in expected}
        told["community_cards"] = plain(result.community_cards)
        told["shown"] = {name: plain(cards) for name, cards in result.shown.items()}
        self._check_fields(f"{result.name} was told", told, expected)

    def _seat_views(self):
        return tuple(SeatView(name, self._stacks[name], self._round[name], self._put_in[name],
                              name in self._folded) for name in self._seats)

    def _check_fields(self, who: str, shown: dict, expected: dict):
        different = [name for name in expected if shown[name] != expected[name]]
        self._check(not different, f"{who} the wrong {', '.join(different)}: "
                                   f"{[shown[name] for name in different]}, not "
                                   f"{[expected[name] for name in different]}")

    def check_payouts(self, payouts: list):
        """Checks a game's payouts, after a hand, are the pots this referee saw paid."""
        self._check([(p.amount, tuple(q.name for q in p.eligible),
                      tuple(q.name for q in p.winners), p.uncalled, p.is_uncalled_bet)
                     for p in payouts] ==
                    [(e.amount, e.eligible, e.winners, e.uncalled, e.is_uncalled_bet)
                     for e in self.last_pots],
                    "the game's payouts aren't the pots it paid")


class Audited:
    """An agent, playing seat, that has a Referee check every view of the table it's given
    before deciding, and what it's told after every hand before passing that on to the agent's
    own hand_over, if it has one. Both must be for seat. Only for a Match playing in this
    process with the referee as its on_event, so the referee has seen every event up to the
    decision or the end of the hand."""

    def __init__(self, agent, referee: Referee, seat: str):
        self._agent = agent
        self._referee = referee
        self._seat = seat
        self._hand_over = getattr(agent, "hand_over", None)

    def __call__(self, view: TableView):
        self._referee.check_view(view, self._seat)
        return self._agent(view)

    def hand_over(self, result: HandResult):
        self._referee.check_hand_over(result, self._seat)
        if self._hand_over:
            self._hand_over(result)
