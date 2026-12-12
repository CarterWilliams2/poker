import dataclasses
import random
import pytest
from blinds import BlindLevel
from card import Card
from conftest import THREE_HANDED_DECK, cards, stack_deck
from game import (Action, ActionTaken, BlindsPosted, Game, HandStarted, PotAwarded, SeatStart,
                  Showdown, ShownHand, Street, StreetDealt)
from match import Match, MatchOver, PlayerBusted, Standing
from player import Player
from random_agent import RandomAgent

FOLD = (Action.FOLD, 0)
CHECK = (Action.CHECK, 0)
CALL = (Action.CALL, 0)
STREETS = [Street.FLOP, Street.TURN, Street.RIVER]
# The street dealt next, by how many cards are on the board.
NEXT_STREET = {0: Street.FLOP, 3: Street.TURN, 4: Street.RIVER}


def plain(value):
    """An event with its cards written like "AS", since Cards only equal themselves."""
    if isinstance(value, Card):
        return value.value + value.suit
    if dataclasses.is_dataclass(value):
        return (type(value).__name__,
                *(plain(getattr(value, field.name)) for field in dataclasses.fields(value)))
    if isinstance(value, (tuple, list)):
        return tuple(plain(item) for item in value)
    return value


def seat(name, chips, hole):
    return SeatStart(name, chips, tuple(cards(hole)))


def dealt(street, new, board):
    return StreetDealt(street, tuple(cards(new)), tuple(cards(board)))


def random_seats(count, seed=0):
    return [(f"Bot {i}", RandomAgent(random.Random(seed + i))) for i in range(count)]


def play(chips, actions, deck=None, blinds=(5, 10)):
    """Plays one hand with the actions given and returns its events, players and results."""
    queue = list(actions)
    events = []
    players = [Player(name, count) for name, count in zip("ABCDEF", chips)]
    game = Game(players, *blinds, lambda player, game: queue.pop(0), on_event=events.append)
    if deck:
        stack_deck(game, deck)
    results = game.play_hand()
    assert queue == []
    return events, players, results


def test_a_hand_checked_down_reports_everything_in_order():
    events, (a, _, _), results = play([100, 100, 100], [CALL, CALL, CHECK] + [CHECK] * 9,
                                      THREE_HANDED_DECK)
    checks = [ActionTaken(name, street, Action.CHECK, 0) for street in STREETS
              for name in "BCA"]
    assert plain(events) == plain([
        HandStarted(1, "A", "B", "C", (seat("A", 100, "AS AH"), seat("B", 100, "KS KH"),
                                       seat("C", 100, "2C 7D")), 1, BlindLevel(5, 10)),
        BlindsPosted("B", 5, "C", 10),
        ActionTaken("A", Street.PREFLOP, Action.CALL, 10),
        ActionTaken("B", Street.PREFLOP, Action.CALL, 10),
        ActionTaken("C", Street.PREFLOP, Action.CHECK, 0),
        dealt(Street.FLOP, "AD 9C 4S", "AD 9C 4S"), *checks[:3],
        dealt(Street.TURN, "JH", "AD 9C 4S JH"), *checks[3:6],
        dealt(Street.RIVER, "8C", "AD 9C 4S JH 8C"), *checks[6:],
        # From the button, like the seats.
        Showdown((ShownHand("A", tuple(cards("AS AH"))), ShownHand("B", tuple(cards("KS KH"))),
                  ShownHand("C", tuple(cards("2C 7D"))))),
        # From the first player left of the button, like Payout.
        PotAwarded(30, ("B", "C", "A"), ("A",), 0, (30,)),
    ])
    assert results == [(30, [a])]


def test_a_hand_everyone_folds_has_no_streets_or_showdown():
    events, _, _ = play([100, 100, 100], [FOLD, FOLD])
    assert [type(event) for event in events] == [HandStarted, BlindsPosted, ActionTaken,
                                                 ActionTaken, PotAwarded]
    # The big blind's own 5 above the small blind came back, and the other 10 were won.
    assert events[-1] == PotAwarded(15, ("C",), ("C",), 5, (15,))
    assert not events[-1].is_uncalled_bet


def test_blinds_that_put_everyone_all_in_deal_the_board_with_no_actions():
    # Heads-up the button posts the small blind. Both are short, so both are all-in at once.
    deck = "AS KS AH KH 3D AD 9C 4S 5D JH 6D 8C"
    events, _, _ = play([3, 8], [], deck)
    assert plain(events) == plain([
        HandStarted(1, "A", "A", "B", (seat("A", 3, "AS AH"), seat("B", 8, "KS KH")), 1,
                    BlindLevel(5, 10)),
        BlindsPosted("A", 3, "B", 8),
        dealt(Street.FLOP, "AD 9C 4S", "AD 9C 4S"),
        dealt(Street.TURN, "JH", "AD 9C 4S JH"),
        dealt(Street.RIVER, "8C", "AD 9C 4S JH 8C"),
        Showdown((ShownHand("A", tuple(cards("AS AH"))), ShownHand("B", tuple(cards("KS KH"))))),
        PotAwarded(6, ("B", "A"), ("A",), 0, (6,)),
        # B's 5 that A couldn't match come straight back.
        PotAwarded(5, ("B",), ("B",), 5, (5,)),
    ])
    assert events[-1].is_uncalled_bet and not events[-2].is_uncalled_bet


def test_a_split_pot_gives_its_odd_chip_to_the_first_winner():
    # A limps, B folds the small blind, and C and A check down a royal flush on the board.
    deck = "2C 4C 6C 3D 5D 7D 8H AS KS QS 9H JS 8D 10S"
    events, players, _ = play([100, 100, 100], [CALL, FOLD, CHECK] + [CHECK] * 6, deck, (1, 2))
    assert plain(events[-2]) == plain(Showdown((ShownHand("A", tuple(cards("2C 3D"))),
                                                ShownHand("C", tuple(cards("6C 7D"))))))
    assert events[-1] == PotAwarded(5, ("C", "A"), ("C", "A"), 0, (3, 2))
    assert [p.chips for p in players] == [100, 99, 101]


def test_each_hand_is_numbered_and_seats_only_players_with_chips_before_the_blinds():
    events = []
    players = [Player("A", 100), Player("B", 0), Player("C", 100)]
    game = Game(players, 5, 10, lambda player, game: FOLD, on_event=events.append)
    game.play_hand()
    game.play_hand()
    starts = [event for event in events if isinstance(event, HandStarted)]
    assert [(s.hand, s.button, s.small_blind, s.big_blind) for s in starts] == [
        (1, "A", "A", "C"), (2, "C", "C", "A")]
    # A lost the small blind in hand 1. Stacks are as each hand started, before its blinds.
    assert [[(s.name, s.chips) for s in start.seats] for start in starts] == [
        [("A", 100), ("C", 100)], [("C", 105), ("A", 95)]]


def test_short_blinds_report_what_they_actually_put_in():
    events, _, _ = play([100, 2, 7], [CALL], THREE_HANDED_DECK)
    assert events[1] == BlindsPosted("B", 2, "C", 7)


def test_busted_players_and_match_over_come_after_the_last_pot():
    # A and B both shove and C calls with the best hand. B started bigger, so places higher.
    events = []
    always = lambda action: lambda view: action
    match = Match([("A", always((Action.RAISE, 10))), ("B", always((Action.RAISE, 20))),
                   ("C", always(CALL))], 20, 1, 2, on_event=events.append)
    match.players[0]._chips = 10
    stack_deck(match.game, "2C 3D AS 7H 8S AH 4D KC KD QS 5S JC 6S 9H")
    match.run()
    assert type(events[-4]) is PotAwarded
    assert events[-3:] == [PlayerBusted("A", 3), PlayerBusted("B", 2),
                           MatchOver(1, (Standing("C", 50), Standing("B", 0), Standing("A", 0)))]


def test_match_over_comes_when_max_hands_runs_out_too():
    events = []
    match = Match(random_seats(8), 1000, 1, 2, rng=random.Random(1), on_event=events.append)
    standings = match.run(max_hands=3)
    assert events[-1] == MatchOver(3, tuple(Standing(p.name, p.chips) for p in standings))
    assert sum(isinstance(event, MatchOver) for event in events) == 1
    assert sum(isinstance(event, HandStarted) for event in events) == 3


class Replay:
    """Follows a match from its events alone, checking each one against the rules and against
    the game after each hand."""

    SEEN = ["showdown", "uncalled", "side pot", "split", "streets without actions",
            "no actions", "short blind"]

    def __init__(self, count: int, starting_chips: int, seed: int):
        self.match = Match(random_seats(count, seed=10 * seed + count), starting_chips, 2, 4,
                           rng=random.Random(seed), on_event=self)
        self.stacks = {p.name: starting_chips for p in self.match.players}
        self.total = sum(self.stacks.values())
        self.out = 0
        self.hand_events = []
        # How many times the match did each of these, to show what it covered.
        self.seen = {kind: 0 for kind in self.SEEN}
        self.events = []

    def __call__(self, event):
        self.events.append(event)
        getattr(self, type(event).__name__)(event)
        assert sum(self.stacks.values()) + self.pot_total() == self.total
        assert all(chips >= 0 for chips in self.stacks.values())

    def pot_total(self):
        return sum(self.put_in.values()) - self.paid if self.hand_events else 0

    def HandStarted(self, event):
        assert self.hand_events == []
        assert event.hand == self.match.hands_played + 1
        assert [s.chips for s in event.seats] == [self.stacks[s.name] for s in event.seats]
        assert {s.name for s in event.seats} == {n for n, c in self.stacks.items() if c > 0}
        assert event.button == event.seats[0].name
        expected_blinds = event.seats[:2] if len(event.seats) == 2 else event.seats[1:3]
        assert (event.small_blind, event.big_blind) == tuple(s.name for s in expected_blinds)
        assert all(len(s.cards) == 2 for s in event.seats)
        self.hand_events = [event]
        self.out_before = len(self.match.eliminated)
        self.street = Street.PREFLOP
        self.board = ()
        self.round = {}
        self.put_in = {s.name: 0 for s in event.seats}
        self.paid = 0

    def bet(self, name, total):
        chips = total - self.round.get(name, 0)
        self.stacks[name] -= chips
        self.put_in[name] += chips
        self.round[name] = total

    def BlindsPosted(self, event):
        assert type(self.hand_events[-1]) is HandStarted
        self.hand_events.append(event)
        self.bet(event.small_blind, event.small_amount)
        self.bet(event.big_blind, event.big_amount)
        game = self.match.game
        self.seen["short blind"] += (event.small_amount < game.small_blind
                                     or event.big_amount < game.big_blind)

    def ActionTaken(self, event):
        assert type(self.hand_events[-1]) in (BlindsPosted, ActionTaken, StreetDealt)
        assert event.street == self.street
        self.hand_events.append(event)
        if event.action in (Action.CALL, Action.RAISE):
            self.bet(event.name, event.amount)
        else:
            assert event.amount == 0

    def StreetDealt(self, event):
        assert type(self.hand_events[-1]) in (BlindsPosted, ActionTaken, StreetDealt)
        assert event.street == NEXT_STREET[len(self.board)]
        assert plain(event.board) == plain(self.board + event.cards)
        if type(self.hand_events[-1]) is StreetDealt:
            self.seen["streets without actions"] += 1
        self.hand_events.append(event)
        self.street = event.street
        self.board = event.board
        self.round = {}

    def Showdown(self, event):
        assert len(self.board) == 5
        self.hand_events.append(event)
        self.seen["showdown"] += 1

    def PotAwarded(self, event):
        assert type(self.hand_events[-1]) in (BlindsPosted, ActionTaken, StreetDealt, Showdown,
                                              PotAwarded)
        self.hand_events.append(event)
        assert sum(event.shares) == event.amount
        # Even shares, and the first winner's odd chips are fewer than the winners.
        assert len(set(event.shares[1:])) <= 1
        assert 0 <= event.shares[0] - event.shares[-1] < len(event.winners)
        for name, share in zip(event.winners, event.shares):
            self.stacks[name] += share
        self.paid += event.amount
        self.seen["uncalled"] += event.uncalled > 0
        self.seen["split"] += len(event.winners) > 1

    def PlayerBusted(self, event):
        assert type(self.hand_events[-1]) in (PotAwarded, PlayerBusted)
        self.hand_events.append(event)
        assert self.stacks[event.name] == 0
        assert event.place == len(self.stacks) - self.out
        self.out += 1

    def MatchOver(self, event):
        assert self.hand_events == []
        assert event.hands_played == self.match.hands_played
        assert [(s.name, s.chips) for s in event.standings] == \
            [(p.name, p.chips) for p in self.match.standings()]

    def hand_over(self, number, pots):
        """Checks this hand's events against what the game says happened, from Match.run's
        on_hand."""
        game = self.match.game
        events = self.hand_events
        assert events[0].hand == number
        assert sum(self.put_in.values()) == self.paid
        assert self.stacks == {p.name: p.chips for p in self.match.players}
        # Actions match the game's history.
        assert [(e.name, e.street, e.action, e.amount) for e in events
                if isinstance(e, ActionTaken)] == \
            [(p.name, street, action, amount) for p, street, action, amount in game.history]
        # Pots match what play_hand returned, and the payouts' details.
        awarded = [e for e in events if isinstance(e, PotAwarded)]
        assert [(e.amount, list(e.winners)) for e in awarded] == \
            [(amount, [p.name for p in winners]) for amount, winners in pots]
        assert [(e.eligible, e.uncalled, e.is_uncalled_bet) for e in awarded] == \
            [(tuple(p.name for p in pay.eligible), pay.uncalled, pay.is_uncalled_bet)
             for pay in game.payouts]
        self.seen["side pot"] += len(awarded) > 1
        # The board and the shown hands match the game's.
        assert plain(self.board) == plain(tuple(game.community_cards))
        in_hand = [p for p in game.seated if not p.folded]
        shown = [e for e in events if isinstance(e, Showdown)]
        if len(in_hand) > 1:
            (showdown,) = shown
            assert plain(showdown.hands) == plain(tuple(ShownHand(p.name, tuple(p.hand))
                                                        for p in in_hand))
        else:
            assert shown == []
        # The hole cards dealt are the game's, for everyone still holding them.
        start = events[0]
        for player in in_hand:
            (seat_start,) = [s for s in start.seats if s.name == player.name]
            assert plain(seat_start.cards) == plain(tuple(player.hand))
        busted = [e.name for e in events if isinstance(e, PlayerBusted)]
        assert busted == [p.name for p in self.match.eliminated[self.out_before:]]
        if not any(isinstance(e, ActionTaken) for e in events):
            self.seen["no actions"] += 1
        self.hand_events = []


@pytest.mark.parametrize("count", [2, 3, 8])
def test_whole_random_bot_matches_can_be_replayed_from_their_events(count):
    totals = {kind: 0 for kind in Replay.SEEN}
    # Small stacks bust quickly, so 20 matches go through every kind of hand.
    for seed in range(20):
        replay = Replay(count, 20, seed)
        replay.match.run(on_hand=replay.hand_over)
        assert type(replay.events[-1]) is MatchOver
        assert replay.out == count - 1
        for key, value in replay.seen.items():
            totals[key] += value
    # The matches went through every kind of hand the checks above cover.
    assert all(totals.values()), totals


def chips_after_each_hand(seed, on_event=None):
    match = Match(random_seats(4, seed=seed), 50, 1, 2, rng=random.Random(seed),
                  on_event=on_event)
    chips = []
    match.run(on_hand=lambda number, pots: chips.append(
        ([p.chips for p in match.players], [(a, [w.name for w in ws]) for a, ws in pots])))
    return chips


def test_the_same_seed_gives_the_same_events():
    def events_for(seed):
        events = []
        chips_after_each_hand(seed, events.append)
        return [plain(event) for event in events]

    assert events_for(3) == events_for(3)
    assert events_for(3) != events_for(4)


def test_a_callback_cant_change_how_the_match_goes():
    def meddle(event):
        # Draw from the global random source, and try to change the event.
        random.random()
        with pytest.raises(dataclasses.FrozenInstanceError):
            event.name = "someone else"

    for seed in range(3):
        assert chips_after_each_hand(seed, meddle) == chips_after_each_hand(seed)
