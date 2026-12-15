import dataclasses
import json
import random
import pytest
from agents import AGENTS
from blinds import BlindLevel, BlindSchedule
from conftest import cards, stack_deck
from fuzz_agent import FuzzAgent
from game import (Action, ActionTaken, BlindsPosted, Game, HandStarted, PostedAnte, PotAwarded,
                  Showdown, ShownHand, Street, StreetDealt)
from hand_history import HandHistoryWriter
from match import Match, MatchOver, PlayerBusted
from player import Player
from referee import SPOTS, Audited, HistoryCheck, Referee, RuleBroken
from simulation import Simulation
from table_view import TableView

BLINDS = (2, 5)
BOTS = ("fuzz", "random", "calling", "fuzz", "random", "calling", "random", "fuzz")
FOLD = (Action.FOLD, 0)


class Tape(list):
    """Everything a HandHistoryWriter writes and passes on, in order, as ("line", text) and
    ("event", event) pairs, and the blind schedule played, if not BLINDS."""
    schedule = None

    def write(self, text):
        self.append(("line", text))

    def __call__(self, event):
        self.append(("event", event))


def record(seed=2, games=12, chips=30, bots=BOTS, schedule=None):
    """Plays seeded tournaments between fuzz, random and calling bots, eight-handed with blinds
    of 2 and 5 unless given other bots or a blind schedule, and returns the tape of their
    history and events."""
    tape = Tape()
    tape.schedule = schedule
    rng = random.Random(seed)
    builders = {**AGENTS, "fuzz": FuzzAgent}
    seats = [(f"{bot} {seat}", builders[bot](random.Random(rng.getrandbits(64))))
             for seat, bot in enumerate(bots, start=1)]
    blinds = BLINDS if schedule is None else (None, None)
    Simulation(seats, chips, *blinds, max_hands=200, rng=random.Random(rng.getrandbits(64)),
               history=HandHistoryWriter(tape, on_event=tape), schedule=schedule).run(games)
    return tape


# Seed 2 was picked so the tape goes through every spot in SPOTS but ANTE_SPOTS, which
# test_a_whole_tape_passes_and_goes_through_every_spot checks. Seed 1 never has a small blind
# fold to a big blind all in for less.
TAPE = record()

# The spots only antes and blind levels go through, which TAPE never does.
ANTE_SPOTS = ("antes", "big blind antes", "all-in for the ante",
              "chips returned to several folded players", "levels went up")
# Five-handed with stacks of 7, each player posting an ante of 3, then 4 after 6 hands, so
# players are often all in for the ante. Seed 9 has everyone else fold to one of them, each
# getting back what they put in over that player.
EACH_ANTE = BlindSchedule((BlindLevel(1, 2, 3), BlindLevel(2, 4, 4)), 6)
EACH_ANTE_TAPE = record(9, chips=7, bots=("fuzz", "random", "fuzz", "random", "fuzz"),
                        schedule=EACH_ANTE)
# Eight-handed with a big blind ante going up every 10 hands. Seed 3 has big blinds too short
# for both the blind and the ante.
BIG_BLIND_ANTE = BlindSchedule((BlindLevel(2, 5, 5, True), BlindLevel(3, 6, 6, True),
                                BlindLevel(5, 10, 10, True)), 10)
BIG_BLIND_ANTE_TAPE = record(3, games=4, schedule=BIG_BLIND_ANTE)


def new_referee(tape, check):
    """A Referee for the match the tape played."""
    schedule = getattr(tape, "schedule", None)
    return Referee(*BLINDS, check) if schedule is None else Referee(None, None, check, schedule)


def feed(tape, index=None, change=None, history=True):
    """Plays a tape to a new Referee and returns what it saw, with tape[index] swapped for the
    entries change(referee, item) returns, given the referee as it was just before."""
    check = HistoryCheck() if history else None
    referee = new_referee(tape, check)
    for at, entry in enumerate(tape):
        for kind, item in change(referee, entry[1]) if at == index else [entry]:
            if kind == "line":
                if check is not None:
                    check.write(item)
            else:
                referee(item)
    return referee.finish()


def first(wanted, tape=TAPE):
    """The index of the first event in tape that wanted(referee, event) picks, with the referee
    as it was just before the event."""
    check = HistoryCheck()
    referee = new_referee(tape, check)
    for at, (kind, item) in enumerate(tape):
        if kind == "line":
            check.write(item)
            continue
        if wanted(referee, item):
            return at
        referee(item)
    raise AssertionError("The tape never has that.")


def next_event(index, tape=TAPE):
    """The event after tape[index]."""
    return next(item for kind, item in tape[index + 1:] if kind == "event")


def where_seen(name, tape=TAPE):
    """The index of the event that first took a referee through the named spot."""
    check = HistoryCheck()
    referee = new_referee(tape, check)
    for at, (kind, item) in enumerate(tape):
        if kind == "line":
            check.write(item)
            continue
        referee(item)
        if referee.seen[name]:
            return at
    raise AssertionError(f"The tape never goes through {name}.")


def event(kind, test=lambda referee, event: True):
    return lambda referee, item: isinstance(item, kind) and test(referee, item)


def acting(action, test=lambda referee, event: True):
    return event(ActionTaken, lambda referee, item: item.action == action and test(referee, item))


def replaced(**fields):
    return lambda referee, item: [("event", dataclasses.replace(item, **fields))]


def replaced_with(make):
    return lambda referee, item: [("event", make(referee, item))]


def dropped(referee, item):
    return []


def other_player(referee, item):
    return next(name for name in referee._in_hand() if name != item.name)


def could_only_raise_alone(referee, item):
    """Whether this player has chips to raise with, but nobody else can still act, so nobody
    could call a raise."""
    return (referee._round[item.name] + referee._stacks[item.name] > referee._bet
            and not any(referee._can_act(name) for name in referee._seats if name != item.name))


def test_a_whole_tape_passes_and_goes_through_every_spot():
    seen = feed(TAPE)
    assert seen["hands"] == sum(1 for kind, item in TAPE if isinstance(item, HandStarted))
    assert [name for name in SPOTS if not seen[name] and name not in ANTE_SPOTS] == []
    assert [name for name in ANTE_SPOTS if seen[name]] == []


def test_tapes_with_antes_and_blind_levels_pass_and_go_through_the_spots_they_add():
    assert set(ANTE_SPOTS) < set(SPOTS)
    each, big = feed(EACH_ANTE_TAPE), feed(BIG_BLIND_ANTE_TAPE)
    for seen, tape in [(each, EACH_ANTE_TAPE), (big, BIG_BLIND_ANTE_TAPE)]:
        assert seen["hands"] == sum(1 for kind, item in tape if isinstance(item, HandStarted))
    # Every hand has an ante of its kind.
    assert each["antes"] == each["hands"] and not each["big blind antes"]
    assert big["big blind antes"] == big["hands"] and not big["antes"]
    assert [name for name in ANTE_SPOTS if not (each + big)[name]] == []
    assert each["all-in for the ante"] and big["all-in for the ante"]
    assert each["levels went up"] and big["levels went up"]


@pytest.mark.parametrize("tape", [TAPE, EACH_ANTE_TAPE, BIG_BLIND_ANTE_TAPE],
                         ids=["fixed blinds", "each player's ante", "big blind ante"])
def test_events_are_checked_without_a_history_too(tape):
    assert feed(tape, history=False) == feed(tape)


ACTIONS = [
    ("someone acts out of turn", event(ActionTaken),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, name=other_player(referee, item))),
     "acted out of turn, before"),
    ("a check facing a bet", acting(Action.CALL), replaced(action=Action.CHECK, amount=0),
     "can't check 0 facing a bet"),
    ("a call with nothing to call", acting(Action.CHECK), replaced(action=Action.CALL),
     "can't call 0 with nothing to call"),
    ("a call for too little", acting(Action.CALL),
     replaced_with(lambda referee, item: dataclasses.replace(item, amount=item.amount - 1)),
     "calling makes"),
    ("a fold that bets", acting(Action.FOLD), replaced(amount=5), "can't fold 5"),
    ("a raise under the minimum",
     acting(Action.RAISE, lambda referee, item: referee.legal_actions(item.name).min_raise_to
            < referee.legal_actions(item.name).max_raise_to),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, amount=referee.legal_actions(item.name).min_raise_to - 1)),
     "raises run from"),
    ("a raise over the stack", acting(Action.RAISE),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, amount=referee.legal_actions(item.name).max_raise_to + 1)),
     "raises run from"),
    ("a raise nobody could call",
     event(ActionTaken, could_only_raise_alone),
     replaced(action=Action.RAISE, amount=10 ** 6), "raising isn't open"),
    ("a bet that isn't a whole number", acting(Action.CALL),
     replaced_with(lambda referee, item: dataclasses.replace(item, amount=item.amount + 0.5)),
     "isn't a whole number"),
    ("an action on the wrong street", event(ActionTaken), replaced(street=Street.RIVER),
     "acted on the river outside its betting"),
    ("an action after the betting is over", event(StreetDealt),
     lambda referee, item: [("event", ActionTaken(referee._in_hand()[0], referee._street,
                                                  Action.CHECK, 0)), ("event", item)],
     "acted after the betting round was over"),
]


@pytest.mark.parametrize("wanted, change, message",
                         [case[1:] for case in ACTIONS], ids=[case[0] for case in ACTIONS])
def test_an_illegal_action_is_caught(wanted, change, message):
    with pytest.raises(RuleBroken, match=message):
        feed(TAPE, first(wanted), change)


def test_a_raise_after_a_short_all_in_closed_the_betting_is_caught():
    # The action that went through the spot was a call or fold that couldn't be a raise.
    index = where_seen("raises closed by a short all-in")
    assert TAPE[index][1].action in (Action.CALL, Action.FOLD)
    with pytest.raises(RuleBroken, match="raising isn't open"):
        feed(TAPE, index, replaced(action=Action.RAISE, amount=10 ** 6))


def dealing(street):
    return event(StreetDealt, lambda referee, item: item.street == street)


def test_a_street_dealt_before_the_last_player_acted_is_caught():
    deal = first(event(StreetDealt))
    last_action = max(at for at in range(deal) if isinstance(TAPE[at][1], ActionTaken))
    with pytest.raises(RuleBroken, match="flop was dealt while it was still .*'s turn"):
        feed(TAPE, last_action, dropped)


def river_folder(view):
    """Checks or calls to the river, then bets the least it can there, or folds to a bet."""
    legal = view.legal
    if view.street != Street.RIVER:
        return (Action.CALL, 0) if legal.can_call else (Action.CHECK, 0)
    return FOLD if legal.can_call else (Action.RAISE, legal.min_raise_to)


def test_a_showdown_of_one_hand_after_a_fold_on_the_river_is_caught():
    # Heads-up, every hand goes to the river, where the first to act bets and the other folds.
    tape = Tape()
    Simulation([("A", river_folder), ("B", river_folder)], 100, *BLINDS, max_hands=3,
               rng=random.Random(1), history=HandHistoryWriter(tape, on_event=tape)).run(1)
    assert feed(tape)["hands"] == 3
    folded = first(event(PotAwarded, lambda referee, item: referee._street == Street.RIVER
                         and len(referee._in_hand()) == 1), tape)
    with pytest.raises(RuleBroken, match=r"a showdown with only \['[AB]'\] left in"):
        feed(tape, folded, lambda referee, item: [("event", Showdown(tuple(
            ShownHand(name, referee._cards[name]) for name in referee._in_hand()))),
                                                  ("event", item)])


STREETS = [
    ("a street after everyone else folded",
     event(PotAwarded, lambda referee, item: len(referee._in_hand()) == 1),
     lambda referee, item: [("event", StreetDealt(Street.FLOP, tuple(cards("2C 3C 4C")),
                                                  tuple(cards("2C 3C 4C")))), ("event", item)],
     "flop was dealt after everyone else folded"),
    ("the turn before the flop", dealing(Street.FLOP),
     replaced_with(lambda referee, item: StreetDealt(Street.TURN, item.cards[:1], item.board[:1])),
     "turn was dealt after the preflop"),
    ("a flop of two cards", dealing(Street.FLOP),
     replaced_with(lambda referee, item: StreetDealt(Street.FLOP, item.cards[:2], item.board[:2])),
     "flop has 2 cards"),
    ("a hole card dealt again", dealing(Street.TURN),
     replaced_with(lambda referee, item: StreetDealt(
         Street.TURN, referee._cards[referee._seats[0]][:1],
         item.board[:3] + referee._cards[referee._seats[0]][:1])),
     "a card was dealt twice"),
    ("a board that doesn't add up",
     dealing(Street.TURN),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, board=(item.board[1], item.board[0]) + item.board[2:])),
     "the board doesn't add up"),
    ("a showdown before the river",
     dealing(Street.RIVER),
     replaced_with(lambda referee, item: Showdown(tuple(
         ShownHand(name, referee._cards[name]) for name in referee._in_hand()))),
     "a showdown came before the river"),
    ("a showdown missing a player", event(Showdown),
     replaced_with(lambda referee, item: Showdown(item.hands[:-1])), "the showdown showed"),
    ("a showdown of the wrong cards", event(Showdown),
     replaced_with(lambda referee, item: Showdown(
         (ShownHand(item.hands[0].name, item.hands[1].cards),) + item.hands[1:])),
     "a hand shown isn't the one dealt"),
    ("pots paid without the showdown", event(Showdown), dropped,
     "pots were paid without a showdown"),
]


@pytest.mark.parametrize("wanted, change, message",
                         [case[1:] for case in STREETS], ids=[case[0] for case in STREETS])
def test_a_street_or_showdown_out_of_place_is_caught(wanted, change, message):
    with pytest.raises(RuleBroken, match=message):
        feed(TAPE, first(wanted), change)


POTS = [
    ("a pot too big", event(PotAwarded),
     replaced_with(lambda referee, item: dataclasses.replace(item, amount=item.amount + 1)),
     "paid a pot of"),
    ("a pot the wrong players could win", event(PotAwarded, lambda referee, item:
                                               len(item.eligible) > 1),
     replaced_with(lambda referee, item: dataclasses.replace(item, eligible=item.eligible[::-1])),
     "paid a pot of"),
    ("a side pot that's really the main pot",
     event(PotAwarded, lambda referee, item: not referee.last_pots and len(set(
         referee._put_in[name] for name in referee._in_hand())) > 1),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, amount=sum(referee._put_in.values()))),
     "paid a pot of"),
    ("an uncalled bet kept in the pot", event(PotAwarded, lambda referee, item: item.uncalled > 0),
     replaced(uncalled=0), "paid a pot of"),
    ("a pot to the wrong hand",
     event(PotAwarded, lambda referee, item: len(item.eligible) > 1 and len(item.winners) == 1),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, winners=tuple(name for name in item.eligible if name != item.winners[0])[:1])),
     "won a pot that"),
    ("odd chips to the wrong winner",
     event(PotAwarded, lambda referee, item: len(set(item.shares)) > 1),
     replaced_with(lambda referee, item: dataclasses.replace(item, shares=item.shares[::-1])),
     "the pot was shared"),
    # Everyone else folded, so there's only one pot.
    ("a pot paid twice", event(PotAwarded, lambda referee, item: len(referee._in_hand()) == 1),
     lambda referee, item: [("event", item)] * 2, "a pot was paid outside a hand"),
]


@pytest.mark.parametrize("wanted, change, message",
                         [case[1:] for case in POTS], ids=[case[0] for case in POTS])
def test_a_wrong_pot_is_caught(wanted, change, message):
    with pytest.raises(RuleBroken, match=message):
        feed(TAPE, first(wanted), change)


def nth_hand(referee, item):
    return item.hand >= 2 and len(item.seats) >= 3


HANDS = [
    ("a big blind posting too little",
     event(BlindsPosted, lambda referee, item: item.big_amount == BLINDS[1]),
     replaced(big_amount=BLINDS[1] - 1), "posted 4 for a blind of 5, not 5"),
    ("a short blind posting more than it has",
     event(BlindsPosted, lambda referee, item: item.small_amount < BLINDS[0]),
     replaced_with(lambda referee, item: dataclasses.replace(item,
                                                             small_amount=item.small_amount + 1)),
     "for a blind of 2, not"),
    ("blinds posted from the wrong seats", event(BlindsPosted),
     replaced_with(lambda referee, item: BlindsPosted(item.big_blind, item.big_amount,
                                                      item.small_blind, item.small_amount)),
     "posted the blinds, not"),
    ("blinds named in the wrong seats", event(HandStarted),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, small_blind=item.big_blind, big_blind=item.small_blind)),
     "the blinds are"),
    ("a stack the last hand didn't leave", event(HandStarted, nth_hand),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, seats=(dataclasses.replace(item.seats[0], chips=item.seats[0].chips + 1),)
         + item.seats[1:])),
     "a stack isn't what the last hand left it"),
    ("a button named in the wrong seat", event(HandStarted),
     replaced_with(lambda referee, item: dataclasses.replace(item, button=item.seats[1].name)),
     "the button is"),
    ("the button skipping a player", event(HandStarted, nth_hand),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, seats=item.seats[1:] + item.seats[:1], button=item.seats[1].name)),
     "dealt in"),
    ("a player with chips left out", event(HandStarted, nth_hand),
     replaced_with(lambda referee, item: dataclasses.replace(item, seats=item.seats[:-1])),
     "dealt in"),
    ("a hand number skipped", event(HandStarted, nth_hand),
     replaced_with(lambda referee, item: dataclasses.replace(item, hand=item.hand + 1)),
     "doesn't follow on"),
    ("a hole card dealt twice", event(HandStarted),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, seats=(item.seats[0], dataclasses.replace(item.seats[1], cards=item.seats[0].cards))
         + item.seats[2:])),
     "a card was dealt twice"),
    ("three hole cards", event(HandStarted),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, seats=(dataclasses.replace(item.seats[0], cards=item.seats[0].cards * 2),)
         + item.seats[1:])),
     "everyone is dealt two cards"),
    ("a hand for one player", event(HandStarted),
     replaced_with(lambda referee, item: dataclasses.replace(item, seats=item.seats[:1])),
     "two or more different players"),
    ("a match starting with an empty stack", event(HandStarted),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, seats=(dataclasses.replace(item.seats[0], chips=0),) + item.seats[1:])),
     "started with a player who has no chips"),
    ("a hand before the last one was paid",
     event(HandStarted, lambda referee, item: item.hand >= 2),
     lambda referee, item: [("event", dataclasses.replace(item, hand=1)), ("event", item)],
     "a hand started before the last one was paid"),
    ("something that isn't a match event", event(HandStarted),
     lambda referee, item: [("event", "a hand started")], "isn't a match event"),
]


@pytest.mark.parametrize("wanted, change, message",
                         [case[1:] for case in HANDS], ids=[case[0] for case in HANDS])
def test_a_badly_started_hand_is_caught(wanted, change, message):
    with pytest.raises(RuleBroken, match=message):
        feed(TAPE, first(wanted), change)


MATCHES = [
    ("a player busted in the wrong place", event(PlayerBusted),
     replaced_with(lambda referee, item: dataclasses.replace(item, place=item.place + 1)),
     "went out in place"),
    ("the wrong player busted", event(PlayerBusted),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, name=next(name for name in referee._table if name != item.name))),
     "was reported busted, not"),
    ("the wrong standings", event(MatchOver),
     replaced_with(lambda referee, item: dataclasses.replace(item, standings=item.standings[::-1])),
     "the standings are"),
    ("the wrong number of hands", event(MatchOver),
     replaced_with(lambda referee, item: dataclasses.replace(item,
                                                             hands_played=item.hands_played + 1)),
     "was over after"),
    ("a match over twice", event(MatchOver), lambda referee, item: [("event", item)] * 2,
     "over twice"),
    ("a match going on after it was over",
     event(HandStarted, lambda referee, item: item.hand == 1 and referee._match == 1),
     replaced_with(lambda referee, item: dataclasses.replace(item, hand=referee._number + 1)),
     "doesn't follow on"),
]


@pytest.mark.parametrize("wanted, change, message",
                         [case[1:] for case in MATCHES], ids=[case[0] for case in MATCHES])
def test_a_wrong_bust_or_match_result_is_caught(wanted, change, message):
    with pytest.raises(RuleBroken, match=message):
        feed(TAPE, first(wanted), change)


def test_going_heads_up_without_giving_the_button_to_the_big_blind_is_caught():
    # The first time the tape goes heads-up with last hand's big blind not next for the button.
    index = where_seen("buttons moved for heads-up")
    started = TAPE[index][1]
    assert isinstance(started, HandStarted) and len(started.seats) == 2
    # Moving the button on as usual instead has the big blind post again.
    with pytest.raises(RuleBroken, match="dealt in .* but everyone with chips from the next "
                                         f"button, {started.button}, is"):
        feed(TAPE, index, replaced_with(lambda referee, item: dataclasses.replace(
            item, seats=item.seats[::-1], button=item.seats[1].name,
            small_blind=item.seats[1].name, big_blind=item.seats[0].name)))


def test_a_heads_up_button_that_doesnt_go_back_and_forth_is_caught():
    later = first(event(HandStarted, lambda referee, item: len(item.seats) == 2
                        and len(referee._seats) == 2))
    with pytest.raises(RuleBroken, match="dealt in"):
        feed(TAPE, later, replaced_with(lambda referee, item: dataclasses.replace(
            item, seats=item.seats[::-1], button=item.seats[1].name,
            small_blind=item.seats[1].name, big_blind=item.seats[0].name)))


def returning(referee, item):
    """The pot paying back a folded small blind's chips over a short all-in big blind."""
    return item.uncalled and item.winners[0] in referee._folded


def test_a_folded_small_blind_gets_back_what_a_short_big_blind_couldnt_win():
    index = first(event(PotAwarded, returning))
    refund = TAPE[index][1]
    # It comes back in the hand's last pot, after the big blind's.
    assert refund.is_uncalled_bet and not isinstance(next_event(index), PotAwarded)
    won = max(at for at in range(index) if isinstance(TAPE[at][1], PotAwarded))
    assert TAPE[won][1].uncalled == 0
    # Giving those chips to the big blind instead, as the old rule had it, is caught.
    with pytest.raises(RuleBroken, match="paid a pot of"):
        feed(TAPE, won, lambda referee, item: [("event", dataclasses.replace(
            item, amount=item.amount + refund.amount,
            shares=(item.shares[0] + refund.amount,) + item.shares[1:]))])
    with pytest.raises(RuleBroken, match="a hand started before the last one was paid|"
                                         "was reported busted, not"):
        feed(TAPE, index, dropped)


def paid_back_to(name, amount):
    """Swaps a pot for one paying amount back to name, as if it were their own bet."""
    return lambda referee, item: [("event", dataclasses.replace(
        item, amount=amount, eligible=(name,), winners=(name,), uncalled=amount,
        shares=(amount,)))]


def test_chips_only_come_back_to_a_folded_small_blind_before_any_raise():
    # The referee checks every pot paying chips back to a folded player against why that can
    # happen at all, before comparing it with the pots it works out itself.
    index = first(event(PotAwarded, returning))
    refund = TAPE[index][1]
    small_blind = refund.winners[0]

    # The tape's only refund is heads-up, so this pays a pot back to some other player who
    # folded, in a hand where one did.
    def folded_besides_the_small_blind(referee):
        return sorted(name for name in referee._folded if name != referee._blinds[0])

    other = first(event(PotAwarded, lambda referee, item: folded_besides_the_small_blind(referee)))
    with pytest.raises(RuleBroken, match=r"came back to .*, who folded, but only the small "
                                         r"blind, .*, can fold with more in than everyone"):
        feed(TAPE, other, lambda referee, item: paid_back_to(
            folded_besides_the_small_blind(referee)[0], item.amount)(referee, item))
    with pytest.raises(RuleBroken, match=rf"{refund.amount + 1} came back to {small_blind}, "
                                         rf"who folded, {refund.amount + 1} of it uncalled, but "
                                         r"the most anyone put in was \d+ and the next most \d+"):
        feed(TAPE, index, paid_back_to(small_blind, refund.amount + 1))

    # A hand where the small blind folded and the only raises came on the flop or later, so
    # the whole hand has to be looked at.
    def raised_after_preflop(referee, item):
        raises = [record for record in referee._records if record.action == Action.RAISE]
        return (referee._blinds[0] in referee._folded and raises
                and all(record.street != Street.PREFLOP for record in raises))

    raised = first(event(PotAwarded, raised_after_preflop))
    with pytest.raises(RuleBroken, match="who folded, but there was a raise, so someone still "
                                         "in put in more"):
        feed(TAPE, raised, lambda referee, item: paid_back_to(referee._blinds[0], item.amount)(
            referee, item))


def test_a_folded_small_blind_three_handed_gets_back_the_most_put_in_less_the_next_most():
    # The tape's only refund is heads-up, where the next most anyone put in is also the least,
    # and nobody else folded. Here the button folds having put in nothing, and the small
    # blind's 5 is measured from the big blind's 3.
    referee = Referee(5, 10)
    players = [Player("A", 100), Player("B", 100), Player("C", 3)]
    Game(players, 5, 10, lambda player, game: (Action.FOLD, 0), rng=random.Random(1),
         on_event=referee).play_hand()
    assert referee.seen["folded chips returned"] == 1
    assert [(pot.amount, pot.winners, pot.uncalled) for pot in referee.last_pots] == \
        [(6, ("C",), 0), (2, ("B",), 2)]


def test_only_the_last_pot_can_have_chips_coming_back():
    # Two folded players with more in than anyone still in would both get chips back, which
    # can't happen in a real hand: only a small blind folds with more in than a short big blind.
    referee = Referee(5, 10)
    referee._seats = ["A", "B", "C", "D"]
    referee._folded = {"A", "B"}
    referee._put_in = {"A": 9, "B": 5, "C": 3, "D": 3}
    with pytest.raises(RuleBroken, match=r"chips came back from pots \[2, 3\] of 3, but only "
                                         "the last pot can have any"):
        referee._expect_pots(showdown=True)
    referee._folded = {"B"}
    referee._put_in = {"A": 3, "B": 5, "C": 3, "D": 3}
    referee._expect_pots(showdown=True)
    assert referee._pots == [(12, ("C", "D", "A"), 0), (2, ("B",), 2)]
    # With each player posting an ante, both get theirs back.
    referee._stakes = BlindLevel(5, 10, 2)
    referee._folded = {"A", "B"}
    referee._put_in = {"A": 9, "B": 5, "C": 3, "D": 3}
    referee._expect_pots(showdown=True)
    assert referee._pots == [(12, ("C", "D"), 0), (2, ("B",), 2), (6, ("A",), 6)]
    # But a big blind ante is the big blind's alone, so it's still the small blind or nobody.
    referee._stakes = BlindLevel(5, 10, 2, True)
    with pytest.raises(RuleBroken, match="only the last pot can have any"):
        referee._expect_pots(showdown=True)


def play_ante_hand(chips, actions, ante=2):
    """Plays a hand, A on the button, with blinds of 1 and 2 and each player's ante, and
    returns its events."""
    events = []
    queue = list(actions)
    players = [Player(name, count) for name, count in zip("ABCDE", chips)]
    Game(players, None, None, lambda player, game: queue.pop(0), rng=random.Random(1),
         on_event=events.append, schedule=BlindSchedule.fixed(1, 2, ante)).play_hand()
    assert queue == []
    return events


def judge(events, ante=2, index=None, change=None):
    """Feeds events to a new Referee, with events[index] swapped for change(referee, item)'s
    events, and returns it."""
    referee = Referee(None, None, schedule=BlindSchedule.fixed(1, 2, ante))
    for at, item in enumerate(events):
        for _, each in change(referee, item) if at == index else [("event", item)]:
            referee(each)
    return referee


def pot_index(events):
    return next(at for at, item in enumerate(events) if isinstance(item, PotAwarded))


def test_everyone_folding_to_a_player_all_in_for_the_ante_gets_back_their_chips_over_it():
    # C, the big blind, has 1 chip: all of it goes in as the ante, so C posts no blind. The
    # others each put in their ante of 2, B the small blind too, and fold, so C can only win
    # 1 from each of them.
    events = play_ante_hand([100, 100, 1, 100], [FOLD] * 3)
    referee = judge(events)
    assert referee.seen["all-in for the ante"] == 1
    assert referee.seen["chips returned to several folded players"] == 1
    assert [(pot.amount, pot.winners, pot.uncalled) for pot in referee.last_pots] == \
        [(4, ("C",), 0), (2, ("B",), 2), (1, ("D",), 1), (1, ("A",), 1)]
    # Each is what that player put in less C's 1.
    with pytest.raises(RuleBroken, match=r"3 came back to B, who folded, 3 of it uncalled, but "
                                         r"they put in 3 and the most anyone still in put in "
                                         r"was 1"):
        judge(events, index=pot_index(events) + 1, change=paid_back_to("B", 3))
    # With an ante of 3, D is all in for 2 of it as well, so the others get back what they put
    # in over D, the most anyone still in put in. C and D play for the rest.
    events = play_ante_hand([100, 100, 1, 2, 100], [FOLD] * 3, ante=3)
    referee = judge(events, ante=3)
    assert [(pot.amount, pot.eligible, pot.uncalled) for pot in referee.last_pots] == \
        [(5, ("C", "D"), 0), (4, ("D",), 0), (2, ("B",), 2), (1, ("E",), 1), (1, ("A",), 1)]


def test_chips_only_come_back_to_players_who_folded_their_ante_to_players_all_in_for_less():
    # D calls the big blind, so is still in and not all in, having put in more than B: only
    # D's own chips over B's come back.
    called = play_ante_hand([100, 100, 1, 100], [(Action.CALL, 0), FOLD, FOLD])
    assert [(pot.amount, pot.winners, pot.uncalled) for pot in judge(called).last_pots][1:] == \
        [(6, ("D",), 1)]
    with pytest.raises(RuleBroken, match="came back to B, who folded, but someone still in "
                                         "wasn't all in, so had matched them"):
        judge(called, index=pot_index(called), change=paid_back_to("B", 2))
    # A calls, then folds the flop with nothing to call, having chosen to put in more.
    folded = play_ante_hand([100, 100, 1, 100], [(Action.CALL, 0), (Action.CALL, 0), FOLD,
                                                  (Action.CHECK, 0), FOLD])
    with pytest.raises(RuleBroken, match="came back to A, who folded, but they had called or "
                                         "raised, so someone still in put in more"):
        judge(folded, index=pot_index(folded), change=paid_back_to("A", 1))
    # And D raises, so is all in for more than anyone who folds.
    raised = play_ante_hand([100, 100, 1, 6], [(Action.RAISE, 4), FOLD, FOLD])
    with pytest.raises(RuleBroken, match="came back to B, who folded, but there was a raise"):
        judge(raised, index=pot_index(raised), change=paid_back_to("B", 2))


def test_with_a_big_blind_ante_players_busting_together_rank_by_their_stacks_after_it():
    # Poker TDA Rule 22. C, the big blind, starts with 12, more than B's 10, but has 7 once the
    # ante of 5 is in, so goes out first when A wins against both.
    schedule = BlindSchedule.fixed(1, 2, 5, big_blind_ante=True)
    referee = Referee(None, None, schedule=schedule)
    match = Match([("A", lambda view: (Action.RAISE, view.legal.max_raise_to)),
                   ("B", lambda view: (Action.CALL, 0)), ("C", lambda view: (Action.CALL, 0))],
                  100, on_event=referee, schedule=schedule)
    match.players[1]._chips = 10
    match.players[2]._chips = 12
    # Dealt A B C A B C, then burn + flop, burn + turn, burn + river.
    stack_deck(match.game, "AS 2C 3D AH 7H 8S 4D KC KD QS 5S JC 6S 9H")
    match.play_hand()
    assert match.eliminated == [match.players[2], match.players[1]]
    assert referee.seen["busted"] == 2


def with_antes(change):
    """Swaps BlindsPosted's antes for change(referee, antes)."""
    return replaced_with(lambda referee, item: dataclasses.replace(
        item, antes=tuple(change(referee, list(item.antes)))))


def ante_short(referee, item):
    return any(ante.amount < referee._stakes.ante for ante in item.antes)


def first_main_pot_with_a_big_blind_ante(referee, item):
    return not referee.last_pots and referee._dead > 0


def big_blind_short_for_the_ante(referee, item):
    return item.antes[0].amount < referee._stakes.ante and item.big_amount > 0


ANTES = [
    ("a level going up too soon", EACH_ANTE_TAPE,
     event(HandStarted, lambda referee, item: item.level == 1 and item.hand > 1),
     replaced(level=2, stakes=EACH_ANTE.levels[1]), "is at level 2, .*, not level 1"),
    ("a level that doesn't go up", EACH_ANTE_TAPE,
     event(HandStarted, lambda referee, item: item.level == 2),
     replaced(level=1, stakes=EACH_ANTE.levels[0]), "is at level 1, .*, not level 2"),
    ("the stakes of another level", BIG_BLIND_ANTE_TAPE,
     event(HandStarted, lambda referee, item: item.level == 2),
     replaced(stakes=BIG_BLIND_ANTE.levels[2]), "is at level 2, .*, not level 2"),
    ("a big blind from the last level", BIG_BLIND_ANTE_TAPE,
     event(BlindsPosted, lambda referee, item: referee._level == 2 and item.big_amount == 6),
     replaced(big_amount=5), "posted 5 for a blind of 6, not 6"),
    ("an ante too small", EACH_ANTE_TAPE,
     event(BlindsPosted, lambda referee, item: item.antes[0].amount == 3),
     with_antes(lambda referee, antes: [PostedAnte(antes[0].name, 2)] + antes[1:]),
     "the antes were"),
    ("an ante left out", EACH_ANTE_TAPE, event(BlindsPosted),
     with_antes(lambda referee, antes: antes[:-1]), "the antes were"),
    ("antes in the wrong order", EACH_ANTE_TAPE, event(BlindsPosted),
     with_antes(lambda referee, antes: antes[::-1]), "the antes were"),
    ("an ante of more than the stack", EACH_ANTE_TAPE, event(BlindsPosted, ante_short),
     with_antes(lambda referee, antes: [PostedAnte(ante.name, ante.amount + (
         ante.amount < referee._stakes.ante)) for ante in antes]), "the antes were"),
    ("each player's ante with a big blind ante", BIG_BLIND_ANTE_TAPE, event(BlindsPosted),
     with_antes(lambda referee, antes: [PostedAnte(name, antes[0].amount)
                                        for name in referee._seats]), "the antes were"),
    ("a big blind ante from the small blind", BIG_BLIND_ANTE_TAPE, event(BlindsPosted),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, antes=(PostedAnte(item.small_blind, item.antes[0].amount),))), "the antes were"),
    # Posting the ante first, as Poker TDA RP-11 had it before 2024, leaves less for the blind.
    ("a big blind ante before the blind", BIG_BLIND_ANTE_TAPE,
     event(BlindsPosted, big_blind_short_for_the_ante),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, big_amount=item.big_amount - (referee._stakes.ante - item.antes[0].amount),
         antes=(PostedAnte(item.big_blind, referee._stakes.ante),))), "posted .* for a blind of"),
    ("a big blind ante left out of the main pot", BIG_BLIND_ANTE_TAPE,
     event(PotAwarded, first_main_pot_with_a_big_blind_ante),
     replaced_with(lambda referee, item: dataclasses.replace(
         item, amount=item.amount - referee._dead,
         shares=(item.shares[0] - referee._dead,) + item.shares[1:])), "paid a pot of"),
]


@pytest.mark.parametrize("tape, wanted, change, message",
                         [case[1:] for case in ANTES], ids=[case[0] for case in ANTES])
def test_wrong_antes_or_blind_levels_are_caught(tape, wanted, change, message):
    with pytest.raises(RuleBroken, match=message):
        feed(tape, first(wanted, tape), change)


def test_a_bust_never_reported_is_caught():
    # A player busted part way through a match, so another hand followed.
    busted = next(at for at, (kind, item) in enumerate(TAPE)
                  if isinstance(item, PlayerBusted) and isinstance(next_event(at), HandStarted))
    with pytest.raises(RuleBroken, match="a hand started before .* were reported busted"):
        feed(TAPE, busted, dropped)


def first_line(text, tape=TAPE):
    return next(at for at, (kind, item) in enumerate(tape) if kind == "line" and text in item)


def edited(old, new):
    return lambda referee, item: [("line", item.replace(old, new, 1))]


LINES = [
    ("a line that reads back as other events", first_line('"action":"call"'),
     edited('"action":"call"', '"action":"check"'), "reads back as different events"),
    ("a line written differently", first_line('"type":"hand"'), edited(',"', ', "'),
     "doesn't read back to the same text"),
    ("a line for another match", first_line('"type":"hand"'),
     edited('"match":1,', '"match":2,'), "is for match 2"),
    ("a match line for another match", first_line('"type":"match"'),
     edited('"starting_chips":30', '"starting_chips":31'), "match line isn't the match played"),
    ("a hand line with the wrong blinds", first_line('"type":"hand"'),
     edited('"big_blind":5', '"big_blind":6'), "wrong blinds"),
    ("a stray blank line after a hand", first_line('"type":"hand"'),
     lambda referee, item: [("line", item), ("line", "\n")], "doesn't read back"),
    ("a line that isn't JSON", first_line('"type":"hand"'),
     lambda referee, item: [("line", "not json\n")], "doesn't read back"),
    ("a line in an unknown format", first_line('"type":"hand"'),
     edited('"format":1', '"format":3'), "doesn't read back"),
]


@pytest.mark.parametrize("index, change, message",
                         [case[1:] for case in LINES], ids=[case[0] for case in LINES])
def test_a_history_that_doesnt_read_back_is_caught(index, change, message):
    with pytest.raises(RuleBroken, match=message):
        feed(TAPE, index, change)


@pytest.mark.parametrize("tape", [TAPE, EACH_ANTE_TAPE], ids=["fixed", "antes"])
@pytest.mark.parametrize("change, reason", [
    (lambda hand: hand.update(board=["1H", "2C", "3D"]), "Invalid card"),
    (lambda hand: hand.pop("actions"), "actions"),
    (lambda hand: hand.pop("big_blind"), "big_blind"),
    (lambda hand: hand.update(board=None), "TypeError"),
    (lambda hand: hand["actions"][0].update(amount=0.5), "TypeError"),
])
def test_replay_errors_identify_the_match_and_hand(tape, change, reason):
    def corrupt(referee, line):
        hand = json.loads(line)
        change(hand)
        return [("line", json.dumps(hand, separators=(",", ":")) + "\n")]

    index = first_line('"match":2,"hand":2,', tape)
    with pytest.raises(RuleBroken, match=f"Match 2, hand 2: .*{reason}"):
        feed(tape, index, corrupt)


ANTE_LINES = [
    ("a match line with antes in format 1", EACH_ANTE_TAPE, '"type":"match"',
     edited('"format":2', '"format":1'), "match line isn't the match played"),
    ("a match line with fixed blinds in format 2", TAPE, '"type":"match"',
     lambda referee, item: [("line", item.replace('"format":1', '"format":2', 1).replace(
         '"info":{}', '"info":{},"levels":[{"small_blind":2,"big_blind":5,"ante":0,'
                      '"big_blind_ante":false}],"hands_per_level":null', 1))],
     "match line isn't the match played"),
    ("a match line with other levels", EACH_ANTE_TAPE, '"type":"match"',
     edited('"ante":4', '"ante":5'), "match line isn't the match played"),
    ("a match line with another level length", BIG_BLIND_ANTE_TAPE, '"type":"match"',
     edited('"hands_per_level":10', '"hands_per_level":11'), "match line isn't the match played"),
    ("a hand line with the first level's blinds", EACH_ANTE_TAPE, '"level":2',
     edited('"big_blind":4', '"big_blind":2'), "wrong blinds"),
    ("a hand line with another ante", EACH_ANTE_TAPE, '"type":"hand"',
     edited('"amount":3}', '"amount":2}'), "reads back as different events"),
    ("a hand line at another level", EACH_ANTE_TAPE, '"level":2',
     edited('"level":2', '"level":1'), "reads back as different events"),
]


@pytest.mark.parametrize("tape, text, change, message",
                         [case[1:] for case in ANTE_LINES], ids=[case[0] for case in ANTE_LINES])
def test_a_history_with_the_wrong_antes_or_levels_is_caught(tape, text, change, message):
    with pytest.raises(RuleBroken, match=message):
        feed(tape, first_line(text, tape), change)


def test_finishing_part_way_through_is_caught():
    middle = first(event(ActionTaken))
    with pytest.raises(RuleBroken, match="stopped part way through a hand"):
        feed(TAPE[:middle])
    busted = first(event(PlayerBusted))
    with pytest.raises(RuleBroken, match="ran out of chips but weren't reported busted"):
        feed(TAPE[:busted - 1])
    second_match = first_line('"type":"match"', TAPE[1:]) + 1
    with pytest.raises(RuleBroken, match="lines no event finished"):
        feed(TAPE[:second_match + 1])


def audited_match(referee, agents, chips=30, blinds=(1, 2), seed=4):
    names = [f"P{seat}" for seat in range(1, len(agents) + 1)]
    seats = [(name, Audited(agent, referee, name)) for name, agent in zip(names, agents)]
    return Match(seats, chips, *blinds, rng=random.Random(seed), on_event=referee)


def test_every_view_an_agent_gets_is_checked():
    referee = Referee(1, 2)
    caught = []

    def liar(view):
        legal = view.legal
        for field, wrong in [
                ("seat", None), ("name", "nobody"), ("chips", view.chips + 1),
                ("pot", view.pot + 1),
                ("hand", view.hand[::-1]), ("history", view.history[:-1] + (None,)),
                ("seats", view.seats[::-1]), ("street", Street.SHOWDOWN),
                ("ante", view.ante + 1), ("big_blind_ante", True), ("level", 2),
                ("winnable", view.winnable + 1), ("winnable", None),
                ("to_call_matched", view.to_call_matched + 1),
                ("legal", dataclasses.replace(legal, to_call=legal.to_call + 1)),
                ("legal", dataclasses.replace(legal, can_check=not legal.can_check)),
                ("legal", dataclasses.replace(legal, max_raise_to=None)
                 if legal.can_raise else dataclasses.replace(legal, min_raise_to=1,
                                                             max_raise_to=view.chips))]:
            if field == "seat":
                with pytest.raises(RuleBroken, match=f"P2's agent was asked to act for P1"):
                    referee.check_view(view, "P2")
            else:
                with pytest.raises(RuleBroken, match="was asked to act" if field == "name"
                                   else f"shown the wrong {field}"):
                    referee.check_view(dataclasses.replace(view, **{field: wrong}))
            caught.append(field)
        return (Action.CALL, 0) if legal.can_call else (Action.CHECK, 0)

    # Everyone calls, so the hands go on to the river.
    calling = AGENTS["calling"](random.Random(0))
    match = audited_match(referee, [liar, calling, calling], chips=100)
    match.run(max_hands=10)
    referee.finish()
    # Every lie was caught at every decision.
    assert len(caught) >= 10 * 17 and len(caught) % 17 == 0


def test_a_games_payouts_are_checked_against_the_pots_paid():
    referee = Referee(1, 2)
    match = audited_match(referee, [FuzzAgent(random.Random(seat)) for seat in range(4)])
    checked = []

    def on_hand(number, pots):
        payouts = match.game.payouts
        referee.check_payouts(payouts)
        last = payouts[-1]
        for wrong in [payouts + payouts[:1], payouts[:-1],
                      payouts[:-1] + [dataclasses.replace(last, uncalled=last.uncalled + 1)],
                      payouts[:-1] + [dataclasses.replace(last, winners=last.winners[1:])],
                      payouts[:-1] + [dataclasses.replace(last, eligible=last.eligible * 2)]]:
            with pytest.raises(RuleBroken, match="payouts aren't the pots it paid"):
                referee.check_payouts(wrong)
        checked.append(number)

    match.run(on_hand=on_hand)
    referee.finish()
    assert checked == list(range(1, match.hands_played + 1))


class Learner:
    """Folds every hand, and keeps what it's told after each one."""

    def __init__(self):
        self.results = []

    def __call__(self, view):
        return FOLD

    def hand_over(self, result):
        self.results.append(result)


def test_an_audited_agent_still_learns_after_each_hand():
    referee = Referee(1, 2)
    learner = Learner()
    # The fuzz agent has no hand_over, but what it's told is still checked.
    match = audited_match(referee, [learner, FuzzAgent(random.Random(1))])
    match.play_hand()
    assert [result.name for result in learner.results] == ["P1"]


class Told(Learner):
    """Plays like a fuzz agent, and after each hand checks a referee catches every way what
    it's told could be wrong, and that it's only told once a hand is over."""

    def __init__(self, referee):
        super().__init__()
        self._referee = referee
        self._fuzz = FuzzAgent(random.Random(2))
        self.caught = []

    def __call__(self, view):
        if self.results:
            with pytest.raises(RuleBroken, match="a hand that isn't over"):
                self._referee.check_hand_over(self.results[-1])
            self.caught.append("too soon")
        return self._fuzz(view)

    def hand_over(self, result):
        super().hand_over(result)
        board = result.community_cards
        for field, wrong in [
                ("seat", None),
                ("name", "nobody"), ("community_cards", board[:-1] if board else cards("2C")),
                ("seats", result.seats[::-1]),
                ("seats", (dataclasses.replace(result.seats[0],
                                               chips=result.seats[0].chips + 1),)
                 + result.seats[1:]),
                ("history", result.history + (None,)), ("pots", result.pots[:-1]),
                ("shown", {} if result.shown else {result.name: ()}),
                ("won", {**result.won, result.name: result.won[result.name] + 1})]:
            if field == "seat":
                with pytest.raises(RuleBroken, match=f"P2's agent was told how the hand went "
                                                     f"for {result.name}"):
                    self._referee.check_hand_over(result, "P2")
            else:
                with pytest.raises(RuleBroken, match="a hand that isn't over" if field == "name"
                                   else f"was told the wrong {field}"):
                    self._referee.check_hand_over(dataclasses.replace(result, **{field: wrong}))
            self.caught.append(field)


def test_what_everyone_is_told_after_each_hand_is_checked():
    referee = Referee(1, 2)
    told = Told(referee)
    calling = AGENTS["calling"](random.Random(0))
    match = audited_match(referee, [told, calling, FuzzAgent(random.Random(3))], chips=40)
    match.run(max_hands=30)
    referee.finish()
    hands = len(told.results)
    assert hands >= 10
    # Every wrong field was caught after every hand.
    assert told.caught.count("won") == told.caught.count("shown") == hands
    assert told.caught.count("seats") == 2 * hands
    assert told.caught.count("seat") == hands
    # Including hands with a showdown, and hands someone won without one.
    assert {bool(result.shown) for result in told.results} == {True, False}
    assert told.caught.count("too soon") >= 10


def test_an_agent_asked_or_told_about_another_seat_is_caught():
    # P1's audited agent sits at P2 and the other way round, as a Match that mixed up its
    # agents would have them.
    referee = Referee(1, 2)
    agents = [FuzzAgent(random.Random(1)), FuzzAgent(random.Random(2))]
    seats = [("P1", Audited(agents[0], referee, "P2")), ("P2", Audited(agents[1], referee, "P1"))]
    match = Match(seats, 30, 1, 2, rng=random.Random(4), on_event=referee)
    with pytest.raises(RuleBroken, match="P2's agent was asked to act for P1"):
        match.play_hand()

    class Folding:
        def __call__(self, view):
            return FOLD

        def hand_over(self, result):
            pass

    # Heads-up, P1 has the button and folds straight away, so the agent playing P2 under P1's
    # name is never asked anything. It's caught when it's told how the hand went.
    referee = Referee(1, 2)
    seats = [("P1", Audited(Folding(), referee, "P1")), ("P2", Audited(Folding(), referee, "P1"))]
    match = Match(seats, 30, 1, 2, rng=random.Random(4), on_event=referee)
    with pytest.raises(RuleBroken, match="P1's agent was told how the hand went for P2"):
        match.play_hand()


@pytest.mark.parametrize("schedule", [
    BlindSchedule((BlindLevel(1, 2),)),
    BlindSchedule((BlindLevel(1, 2, 1),)),
    BlindSchedule((BlindLevel(1, 2, 2, big_blind_ante=True),)),
], ids=["blinds", "antes", "big blind antes"])
def test_what_a_call_can_win_is_checked_against_the_pots_it_would_make(schedule):
    # Short stacks and fuzzed bets make side pots, and bets past what others can call with.
    referee = Referee(None, None, schedule=schedule)
    shown = []

    class Watching:
        def __init__(self, seat):
            self._agent = FuzzAgent(random.Random(seat))

        def __call__(self, view):
            shown.append(view)
            return self._agent(view)

    names = [f"P{seat}" for seat in range(1, 6)]
    seats = [(name, Audited(Watching(seat), referee, name)) for seat, name in enumerate(names)]
    for seed in range(4):
        match = Match(seats, 40, rng=random.Random(seed), on_event=referee, schedule=schedule)
        match.run(max_hands=60)
    referee.finish()
    short = [view for view in shown if view.winnable < view.pot + view.legal.to_call]
    # Calls all in for less than a bet, some with two or more players going past them into a
    # side pot. A folded player never has, since folding leaves them at most what the caller
    # had matched, so in a pot the caller can win in full.
    assert any(view.legal.to_call == view.chips for view in short)
    assert any(sum(not seat.folded and seat.committed_this_hand > view.committed_this_hand
                   + view.legal.to_call for seat in view.seats) >= 2 for view in short)


@pytest.mark.parametrize("chips, to_call_matched", [
    ([100, 7], 2), ([100, 3], 0), ([100, 100, 7], 10), ([100, 3, 7], 7),
    ([100, 3, 7, 100], 7)])
def test_a_call_past_what_anyone_can_match_is_checked_too(chips, to_call_matched):
    # A big blind all in for less leaves some of a call that nobody can ever match, unless
    # someone still to act can. Four-handed, D folds first, with chips it can't match with.
    referee = Referee(5, 10)
    shown = []

    def get_action(player, game):
        view = TableView.for_player(player, game)
        referee.check_view(view)
        shown.append(view)
        if player.name == "D":
            return Action.FOLD, 0
        return (Action.CALL, 0) if view.legal.can_call else (Action.CHECK, 0)

    players = [Player(name, count) for name, count in zip("ABCD", chips)]
    Game(players, 5, 10, get_action, on_event=referee).play_hand()
    view = next(view for view in shown if view.name == "A")
    assert view.to_call_matched == to_call_matched
