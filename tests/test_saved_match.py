import hashlib
import io
import json
import math
import os
import random
import sys
from collections import Counter
from dataclasses import dataclass
import pytest
from agents import AGENTS, BOTS, Bot
from blinds import BlindLevel, BlindSchedule
from calling_station_agent import CallingStationAgent
from fuzz_agent import FuzzAgent
from game import Action, HandStarted
from hand_history import HandHistoryWriter
from match import Match, MatchOver, Standing
from random_agent import RandomAgent
from referee import Referee, plain
from saved_match import (SAVE_FORMAT, SavedMatchError, checksum, read_saved_match,
                         restore_match, save_match, save_path_problem, write_saved_match,
                         write_saved_match_file)

# Every registered bot, and FuzzAgent, which isn't registered, so its seats are saved without
# a bot and passed back in.
BUILD = {**AGENTS, "fuzz": FuzzAgent}
KINDS = list(BUILD)

FIXED = BlindSchedule.fixed(1, 2)
ANTES = BlindSchedule((BlindLevel(1, 2), BlindLevel(2, 4, 1), BlindLevel(3, 6, 2),
                       BlindLevel(5, 10, 5)), 6)
BIG_BLIND_ANTES = BlindSchedule((BlindLevel(1, 2, 2, True), BlindLevel(2, 4, 4, True),
                                 BlindLevel(5, 10, 10, True)), 6)
SCHEDULES = {FIXED: "fixed blinds", ANTES: "antes", BIG_BLIND_ANTES: "big blind antes"}


@dataclass(frozen=True)
class Case:
    seed: int
    kinds: tuple[str, ...]
    schedule: BlindSchedule
    chips: int = 40
    max_hands: int | None = 200


# Every table size with fixed blinds, rising blinds with each player posting an ante, and big
# blind antes, each with short, middling and deep stacks and a different mix of bots, played
# until one player has every chip, so each goes heads-up at the end, unless max_hands runs out.
CASES = [Case(100 * size + 10 * number + depth,
              tuple(KINDS[(size + number + depth + seat) % len(KINDS)] for seat in range(size)),
              schedule, chips)
         for size in range(2, 9) for number, schedule in enumerate(SCHEDULES)
         for depth, chips in enumerate((25, 40, 80))]


def case_name(case: Case):
    return f"{len(case.kinds)} seats, {SCHEDULES[case.schedule]}, {case.chips} chips"


def seat_up(case: Case):
    rng = random.Random(case.seed)
    seats = [(f"{kind} {number}", BUILD[kind](random.Random(rng.getrandbits(64))))
             for number, kind in enumerate(case.kinds, start=1)]
    return seats, random.Random(rng.getrandbits(64))


def bots(seats):
    """Every seat but the fuzz agents', saved as the bot it was built by."""
    return {name: name.split()[0] for name, _ in seats if not name.startswith("fuzz")}


def snapshot(match: Match):
    """Everything a match shows between hands that the next hand depends on."""
    game = match.game
    return (match.hands_played, [(p.name, p.chips) for p in match.players],
            [p.name for p in match.eliminated], match.is_over(), game.level, game.stakes,
            game.button and game.button.name, game.last_big_blind and game.last_big_blind.name,
            game.schedule, game.rng.getstate(),
            {name: getattr(agent, "_rng", None) and agent._rng.getstate()
             for name, agent in match.agents.items()})


def play(case: Case, restore_after=None, run_for=None):
    """Plays a case's match with a hand history and a Referee, and returns its events, its
    history, its standings and the referee's spots.

    With restore_after, the match is played with play_hand, and saved to JSON text and
    restored, with a new writer carrying on the same history, before each hand
    restore_after(hands played so far) is true for, and once more at the end. With run_for,
    it's played as play_bots.py plays it: with run, stopped with stop_after every run_for
    hands, then saved and restored the same way, until run finishes it."""
    seats, deck = seat_up(case)
    history = io.StringIO()
    events = []
    referee = Referee(None, None, schedule=case.schedule)

    def on_event(event):
        events.append(plain(event))
        referee(event)

    writer = HandHistoryWriter(history, on_event)
    writer.start_match([name for name, _ in seats], case.chips, max_hands=case.max_hands,
                       schedule=case.schedule)
    match = Match(seats, case.chips, rng=deck, on_event=writer, schedule=case.schedule)
    fuzz = {name: agent for name, agent in seats if name.startswith("fuzz")}

    def round_trip(match: Match):
        text = io.StringIO()
        write_saved_match(save_match(match, bots(seats), case.max_hands), text)
        saved = read_saved_match(io.StringIO(text.getvalue()))
        writer = HandHistoryWriter(history, on_event)
        writer.resume_match(1, saved["hands_played"], case.schedule)
        restored = restore_match(saved, fuzz, on_event=writer)
        assert snapshot(restored) == snapshot(match)
        return restored

    if restore_after is not None:
        while True:
            over = match.is_over() or match.hands_played == case.max_hands
            if over or restore_after(match.hands_played):
                match = round_trip(match)
            if over:
                break
            match.play_hand()
    if run_for is not None:
        # Bounded, so a match that never finishes fails rather than hangs.
        for _ in range(case.max_hands + 1):
            match.run(case.max_hands, stop_after=match.hands_played + run_for)
            if match.finished:
                break
            match = round_trip(match)
    else:
        match.run(case.max_hands)
    seen = referee.finish()
    return events, history.getvalue(), [(p.name, p.chips) for p in match.standings()], seen


@pytest.fixture(scope="module")
def straight():
    """Each case played straight through, once for every test."""
    return {case: play(case) for case in CASES}


@pytest.mark.parametrize("case", CASES, ids=case_name)
def test_a_match_restored_after_every_hand_plays_exactly_as_one_never_stopped(case, straight):
    assert play(case, lambda hands: True) == straight[case]


@pytest.mark.parametrize("case", CASES, ids=case_name)
def test_a_match_restored_at_random_hands_plays_exactly_as_one_never_stopped(case, straight):
    picks = random.Random(case.seed)
    assert play(case, lambda hands: picks.random() < 0.2) == straight[case]


# A table of each size, short, middling and deep, each kind of blinds among them.
RUN_CASES = [case for case in CASES if (len(case.kinds) + case.chips) % 3 == 0]


@pytest.mark.parametrize("case", RUN_CASES, ids=case_name)
@pytest.mark.parametrize("run_for", [1, 4])
def test_a_match_stopped_by_run_and_carried_on_plays_exactly_as_one_never_stopped(case,
                                                                                  run_for,
                                                                                  straight):
    # The way play_bots.py stops a match to save it: a MatchOver only comes at the very end,
    # and the referee following along sees one match.
    assert play(case, run_for=run_for) == straight[case]


def test_run_only_finishes_a_match_it_plays_to_the_end():
    events = []
    match = Match([("A", CallingStationAgent()), ("B", CallingStationAgent())], 100, 1, 2,
                  on_event=events.append)
    assert not match.finished
    match.run(stop_after=2)
    assert (match.hands_played, match.finished, [e for e in events if isinstance(e, MatchOver)]) \
        == (2, False, [])
    # Already that far, it plays nothing more.
    match.run(stop_after=1)
    assert match.hands_played == 2
    # Stopping after max_hands, or after the end, still finishes it.
    standings = match.run(3, stop_after=5)
    assert (match.hands_played, match.finished) == (3, True)
    assert events[-1] == MatchOver(3, tuple(Standing(p.name, p.chips) for p in standings))


def test_a_match_run_has_finished_cant_be_saved():
    # Carried on, it would report its end twice, and a referee would refuse the hands after.
    match = Match([("A", CallingStationAgent()), ("B", CallingStationAgent())], 100, 1, 2)
    match.run(3)
    with pytest.raises(ValueError, match="Can't save a match that run has finished: its "
                                         "MatchOver is out"):
        save_match(match)


def test_the_restored_matches_go_through_every_change_between_hands(straight):
    # The cases above are only worth as much as what happens between their hands.
    seen = sum((result[3] for result in straight.values()), start=Counter())
    for spot in ("busted", "buttons moved for heads-up", "levels went up", "antes",
                 "big blind antes", "all-in for the ante"):
        assert seen[spot] > 0, spot
    # Most go to the end, heads-up, which is when last hand's big blind matters.
    assert sum(result[2][1][1] == 0 for result in straight.values()) > len(CASES) / 2


def test_a_match_saved_before_its_first_hand_has_no_button_yet():
    seats = [("A", RandomAgent(random.Random(1))), ("B", RandomAgent(random.Random(2)))]
    match = Match(seats, 50, 1, 2, rng=random.Random(3))
    saved = save_match(match, {"A": "random", "B": "random"})
    assert (saved["hands_played"], saved["button"], saved["last_big_blind"]) == (0, None, None)
    restored = restore_match(saved)
    assert (restored.game.button, restored.game.last_big_blind, restored.game.level) == \
        (None, None, 1)
    assert snapshot(restored) == snapshot(match)


def test_the_file_is_indented_json_in_the_documented_order():
    seats = [("Ann", RandomAgent(random.Random(1))), ("Bob", CallingStationAgent()),
             ("Cy", FuzzAgent(random.Random(2)))]
    match = Match(seats, 50, rng=random.Random(3), schedule=ANTES)
    match.play_hand()
    saved = save_match(match, {"Ann": "random", "Bob": "calling"}, 30, {"history_match": 2})
    assert list(saved) == ["type", "format", "hands_played", "max_hands", "levels",
                           "hands_per_level", "seats", "busted", "button", "last_big_blind",
                           "deck_random", "info", "checksum"]
    assert (saved["type"], saved["format"], saved["hands_played"], saved["max_hands"]) == \
        ("saved_match", SAVE_FORMAT, 1, 30)
    assert saved["levels"][1] == {"small_blind": 2, "big_blind": 4, "ante": 1,
                                  "big_blind_ante": False}
    assert saved["hands_per_level"] == 6
    ann, bob, cy = saved["seats"]
    assert ann["name"] == "Ann" and ann["chips"] == match.players[0].chips
    assert {key: ann["bot"][key] for key in ("name", "agent", "settings")} == \
        {"name": "random", "agent": "RandomAgent", "settings": {}}
    # A random source is its words in hex, where it is in them, and the next gauss.
    version, words, gauss_next = seats[0][1]._rng.getstate()
    assert ann["bot"]["random"] == {"state": "".join(f"{w:08x}" for w in words[:624]),
                                    "position": words[624], "gauss_next": gauss_next}
    # An agent without a random source has none saved, and one saved without a bot has nothing.
    assert bob["bot"] == {"name": "calling", "agent": "CallingStationAgent", "settings": {},
                          "random": None}
    assert cy == {"name": "Cy", "chips": match.players[2].chips, "bot": None}
    assert (saved["button"], saved["last_big_blind"], saved["busted"]) == ("Ann", "Cy", [])
    assert saved["info"] == {"history_match": 2}
    assert saved["checksum"] == checksum(saved) and len(saved["checksum"]) == 64
    file = io.StringIO()
    write_saved_match(saved, file)
    assert file.getvalue().startswith('{\n  "type": "saved_match",\n  "format": 1,\n')
    assert file.getvalue().endswith("}\n")
    assert read_saved_match(io.StringIO(file.getvalue())) == saved


def test_a_random_source_is_restored_exactly_even_part_way_through_a_gauss():
    # gauss() makes numbers in pairs and keeps the second for its next call, which the state
    # has to carry, although no agent here calls it.
    deck = random.Random(1)
    deck.gauss()
    match = Match([("A", CallingStationAgent()), ("B", CallingStationAgent())], 10, 1, 2,
                  rng=deck)
    saved = json.loads(json.dumps(save_match(match)))
    assert type(saved["deck_random"]["gauss_next"]) is float
    restored = restore_match(saved, dict(match.agents)).game.rng
    assert restored.getstate() == deck.getstate()
    assert [restored.gauss() for _ in range(3)] == [deck.gauss() for _ in range(3)]


def test_info_is_kept_as_json_has_it():
    match = Match([("A", CallingStationAgent()), ("B", CallingStationAgent())], 10, 1, 2)
    saved = save_match(match, info={"seeds": (1, 2), 3: "three"})
    assert saved["info"] == {"seeds": [1, 2], "3": "three"}
    assert restore_match(saved, dict(match.agents)).hands_played == 0


def test_the_checksum_is_of_every_other_key_sorted_with_no_spaces():
    saved = {"type": "saved_match", "checksum": "anything", "format": 1}
    text = '{"format":1,"type":"saved_match"}'
    assert checksum(saved) == hashlib.sha256(text.encode()).hexdigest()


# Saving

def heads_up(first=None, second=None):
    seats = [("A", first or RandomAgent(random.Random(1))),
             ("B", second or RandomAgent(random.Random(2)))]
    return Match(seats, 100, 1, 2, rng=random.Random(3))


@pytest.mark.parametrize("state", ["80000000" + "0" * 4984, "0" * 4984 + "00000001"],
                         ids=["top bit of the first word", "last bit of the last word"])
def test_a_random_source_with_any_bit_of_state_restores(state):
    # Either is enough to make numbers other than zero, once the words have been mixed.
    rng = restore_match(forged(setter("deck_random", "state", value=state))).game.rng
    assert any(rng.getrandbits(32) for _ in range(2 * 624))


@pytest.mark.parametrize("name, message", [("", "seat 1's name is '', not some text"),
                                           (5, "seat 1's name is 5")])
def test_a_match_that_couldnt_be_restored_isnt_saved(name, message):
    match = Match([(name, CallingStationAgent()), ("B", CallingStationAgent())], 100, 1, 2)
    with pytest.raises(ValueError, match=f"^Can't save this match, since restoring it would "
                                         f"fail: {message}"):
        save_match(match)


def test_a_match_cant_be_saved_part_way_through_a_hand():
    tries = []

    def save_now(event):
        if isinstance(event, HandStarted):
            with pytest.raises(ValueError, match="Can't save a match part way through a hand"):
                save_match(match)
            tries.append(match.hand_in_progress)

    match = Match([("A", CallingStationAgent()), ("B", CallingStationAgent())], 100, 1, 2,
                  on_event=save_now)
    assert not match.hand_in_progress
    match.play_hand()
    assert tries == [True] and not match.hand_in_progress
    save_match(match)


def test_a_match_a_hand_stopped_part_way_through_cant_be_saved():
    def broken(view):
        raise RuntimeError("the bot crashed")

    match = heads_up(broken, broken)
    with pytest.raises(RuntimeError):
        match.play_hand()
    assert match.hand_in_progress
    with pytest.raises(ValueError, match="part way through a hand"):
        save_match(match)


def test_bots_must_name_players_and_registered_bots():
    match = heads_up()
    with pytest.raises(ValueError, match="bots names C, who isn't playing in this match"):
        save_match(match, {"C": "random"})
    with pytest.raises(ValueError, match="A can't be saved as the robot bot: there's no bot "
                                         "called that in agents.BOTS"):
        save_match(match, {"A": "robot"})


def test_a_seat_must_be_what_its_bot_builds():
    match = heads_up(CallingStationAgent())
    with pytest.raises(ValueError, match="A can't be saved as the random bot: its agent isn't "
                                         "what that bot builds"):
        save_match(match, {"A": "random"})
    # Settings count too: the tuned bot isn't the strength bot with another random source.
    match = heads_up(AGENTS["tuned"](random.Random(1)))
    with pytest.raises(ValueError, match="A can't be saved as the strength bot"):
        save_match(match, {"A": "strength"})
    save_match(match, {"A": "tuned", "B": "random"})


class Forgetful:
    """Keeps its setting under another name, so describe_bot can't describe it."""

    def __init__(self, rng=None, size=3):
        self.size = size

    def __call__(self, view):
        return Action.FOLD, 0


class Learner:
    """Remembers every hand it's told about, so rebuilding it by name would forget them."""

    def __init__(self, rng=None):
        self._rng = rng or random.Random()
        self._seen = []

    def __call__(self, view):
        return (Action.CALL, 0) if view.legal.can_call else (Action.CHECK, 0)

    def hand_over(self, result):
        self._seen.append(result.won)


class LateLearner(Learner):
    """Learns into an attribute it only makes once it has something to keep."""

    def __init__(self, rng=None):
        self._rng = rng or random.Random()

    def hand_over(self, result):
        self._last = result.won


@pytest.mark.parametrize("kind", [Learner, LateLearner])
def test_a_bot_that_learns_as_it_plays_cant_be_saved_as_a_bot(monkeypatch, kind):
    monkeypatch.setitem(BOTS, "learner", Bot("Learns.", kind))
    match = heads_up(kind(random.Random(1)))
    save_match(match, {"A": "learner"})
    match.play_hand()
    with pytest.raises(ValueError, match="A can't be saved as the learner bot: .* or has "
                                         "changed as it played"):
        save_match(match, {"A": "learner"})
    # Saved without a bot and passed back in, it carries on with what it learned.
    learner = match.agents["A"]
    restored = restore_match(save_match(match, {"B": "random"}), {"A": learner})
    assert restored.agents["A"] is learner


def test_random_sources_cant_be_shared():
    shared = random.Random(1)
    match = heads_up(RandomAgent(shared), RandomAgent(shared))
    with pytest.raises(ValueError, match="A and B share a random source, which restoring "
                                         "would split in two"):
        save_match(match)
    deck = random.Random(1)
    match = Match([("A", RandomAgent(deck)), ("B", CallingStationAgent())], 100, 1, 2, rng=deck)
    with pytest.raises(ValueError, match="the deck and A share a random source"):
        save_match(match)


class OtherRandom(random.Random):
    """A random source of another kind, which save_match can't be sure of restoring."""


def test_only_a_random_random_can_be_saved():
    match = Match([("A", CallingStationAgent()), ("B", CallingStationAgent())], 100, 1, 2,
                  rng=OtherRandom(1))
    with pytest.raises(ValueError, match="The random source of the deck is a OtherRandom, but "
                                         "only a random.Random can be saved"):
        save_match(match)
    match = heads_up(RandomAgent(OtherRandom(1)))
    with pytest.raises(ValueError, match="The random source of A is a OtherRandom"):
        save_match(match, {"A": "random"})


@pytest.mark.parametrize("max_hands, message", [
    (0, "max_hands must be None or a whole number of at least 1, got 0"),
    (True, "got True"),
    (2.5, "got 2.5"),
    (1, "The match has played 2 hands, more than max_hands, 1"),
])
def test_max_hands_must_be_a_limit_the_match_is_within(max_hands, message):
    match = heads_up(CallingStationAgent(), CallingStationAgent())
    match.play_hand()
    match.play_hand()
    with pytest.raises(ValueError, match=message):
        save_match(match, max_hands=max_hands)
    assert save_match(match, max_hands=2)["max_hands"] == 2


@pytest.mark.parametrize("info", [{"seen": {1, 2}}, {"odds": math.nan}])
def test_info_must_be_something_json_can_write(info):
    with pytest.raises(ValueError, match="info must be something json can write"):
        save_match(heads_up(), info=info)


# Restoring

def base():
    """A saved three-handed match with antes, a hand in, every seat a bot."""
    seats = [("A", RandomAgent(random.Random(1))), ("B", AGENTS["tuned"](random.Random(2))),
             ("C", CallingStationAgent())]
    match = Match(seats, 60, rng=random.Random(3), schedule=ANTES)
    match.play_hand()
    return save_match(match, {"A": "random", "B": "tuned", "C": "calling"}, 50)


def forged(change):
    """The base save, changed and given the checksum it would then have."""
    saved = json.loads(json.dumps(base()))
    change(saved)
    saved["checksum"] = checksum(saved)
    return saved


def bust(saved, name="C"):
    """Has name lose every chip to A, and be busted."""
    seats = {seat["name"]: seat for seat in saved["seats"]}
    seats["A"]["chips"] += seats[name]["chips"]
    seats[name]["chips"] = 0
    saved["busted"].append(name)


def setter(*path, value):
    def change(saved):
        where = saved
        for key in path[:-1]:
            where = where[key]
        where[path[-1]] = value
    return change


def deleter(*path):
    def change(saved):
        where = saved
        for key in path[:-1]:
            where = where[key]
        del where[path[-1]]
    return change


def test_the_base_save_restores():
    # The premise of the cases below: A had the button for the first hand and C the big blind,
    # and nobody is out yet.
    saved = base()
    assert (saved["button"], saved["last_big_blind"], saved["busted"]) == ("A", "C", [])
    restored = restore_match(forged(lambda saved: None))
    assert [p.name for p in restored.players] == ["A", "B", "C"]
    # And with a player busted, as bust has it.
    restored = restore_match(forged(bust))
    assert [p.name for p in restored.eliminated] == ["C"]


@pytest.mark.parametrize("change, message", [
    # What it is
    (setter("type", value="match"), "its type is 'match', not 'saved_match'"),
    (deleter("hands_per_level"), "it has no hands_per_level"),
    (setter("extra", value=1), "it has 'extra', which it shouldn't"),
    # Hands
    (setter("hands_played", value=-1), "hands_played is -1, not a whole number"),
    (setter("hands_played", value=True), "hands_played is True"),
    (setter("max_hands", value=0), "max_hands is 0, not null or a whole number of at least "
                                   "hands_played"),
    (setter("hands_played", value=51), "max_hands is 50"),
    (setter("max_hands", value=False), "max_hands is False"),
    (lambda saved: saved.update(hands_played=0, button=None, last_big_blind=None, max_hands=0),
     "max_hands is 0"),
    # Blinds
    (setter("levels", value=[]), "levels isn't a list of levels"),
    (setter("levels", value={"small_blind": 1}), "levels isn't a list of levels"),
    (setter("levels", 0, value=[1, 2]), "level 1 isn't a JSON object"),
    (deleter("levels", 1, "ante"), "level 2 has no ante"),
    (setter("levels", 0, "small_blind", value=True), "level 1 isn't whole numbers of chips"),
    (setter("levels", 0, "big_blind", value=2.0), "level 1 isn't whole numbers of chips"),
    (setter("levels", 0, "big_blind_ante", value=0), "level 1 isn't whole numbers of chips "
                                                     "and true or false"),
    (setter("levels", 0, "big_blind", value=0), "its blind schedule can't be played: The small "
                                                "blind must be at least 1 and no more than the "
                                                "big blind, got 1 and 0"),
    (setter("hands_per_level", value=None), "its blind schedule can't be played: A blind "
                                            "schedule with more than one level needs"),
    (setter("hands_per_level", value="6"), "hands_per_level is '6', not null or a whole number"),
    # Seats
    (setter("seats", value={}), "seats isn't a list of 2 to 8 players"),
    (lambda saved: saved["seats"].__delitem__(slice(1, None)),
     "seats isn't a list of 2 to 8 players"),
    (lambda saved: saved["seats"].extend(
        {**saved["seats"][2], "name": f"C{i}"} for i in range(6)),
     "seats isn't a list of 2 to 8 players"),
    (setter("seats", 1, value="B"), "seat 2 isn't a JSON object"),
    (deleter("seats", 0, "bot"), "seat 1 has no bot"),
    (setter("seats", 0, "name", value=""), "seat 1's name is '', not some text"),
    (setter("seats", 0, "name", value=7), "seat 1's name is 7"),
    (setter("seats", 1, "name", value="A"), "two seats have the same name"),
    (setter("seats", 0, "chips", value=-5), "A has -5 chips, not a whole number"),
    (setter("seats", 0, "chips", value=5.5), "A has 5.5 chips"),
    # Bots
    (setter("seats", 0, "bot", value="random"), "A's bot isn't a JSON object"),
    (deleter("seats", 0, "bot", "settings"), "A's bot has no settings"),
    (setter("seats", 0, "bot", "name", value="robot"), "A's bot is 'robot', which isn't in "
                                                       "agents.BOTS"),
    (setter("seats", 0, "bot", "name", value=["random"]), "A's bot is \\['random'\\]"),
    (setter("seats", 1, "bot", "settings", "preflop_call", value=4),
     "B's bot, tuned, was saved as HandStrengthAgent with .*'preflop_call': 4.*, but is now "
     "HandStrengthAgent with .*'preflop_call': 3.*, so it would play differently"),
    (setter("seats", 2, "bot", "agent", value="RandomAgent"), "C's bot, calling, was saved as "
                                                               "RandomAgent"),
    (setter("seats", 0, "bot", "random", value=[]), "A's random source isn't a JSON object"),
    (deleter("seats", 0, "bot", "random", "position"), "A's random source has no position"),
    (lambda saved: saved["seats"][0]["bot"]["random"].update(
        state=saved["seats"][0]["bot"]["random"]["state"][:-1]),
     "A's random source's state isn't 4992 hex digits"),
    (lambda saved: saved["seats"][0]["bot"]["random"].update(
        state=saved["seats"][0]["bot"]["random"]["state"][:-1] + "g"),
     "A's random source's state isn't 4992 hex digits"),
    (lambda saved: saved["seats"][0]["bot"]["random"].update(
        state=saved["seats"][0]["bot"]["random"]["state"].upper()),
     "A's random source's state isn't 4992 hex digits"),
    (setter("seats", 0, "bot", "random", "state", value=7),
     "A's random source's state isn't 4992 hex digits"),
    (setter("seats", 0, "bot", "random", "position", value=625), "A's random source's position "
                                                                 "is 625, not 0 to 624"),
    (setter("seats", 0, "bot", "random", "position", value=-1),
     "A's random source's position is -1"),
    (setter("seats", 0, "bot", "random", "gauss_next", value="0.5"),
     "A's random source's gauss_next is '0.5', not null or a number"),
    # Busted
    (setter("busted", value="C"), "busted is 'C', not a list of different players in the match"),
    (setter("busted", value=["D"]), "busted is \\['D'\\]"),
    (lambda saved: (bust(saved), saved["busted"].append("C")), "busted is \\['C', 'C'\\]"),
    (setter("busted", value=["C"]), "the players with no chips, \\[\\], aren't the ones busted, "
                                    "\\['C'\\]"),
    (lambda saved: (bust(saved), saved["busted"].clear()), "the players with no chips, "
                                                           "\\['C'\\], aren't the ones busted"),
    (lambda saved: (bust(saved, "B"), bust(saved, "C"), bust(saved, "A")),
     "everyone is busted"),
    # The button
    (setter("button", value="D"), "button is 'D', not a player in the match"),
    (setter("last_big_blind", value=None), "last_big_blind is None, not a player"),
    (lambda saved: saved.update(hands_played=0, last_big_blind=None),
     "button is 'A' before the first hand"),
    (lambda saved: saved.update(hands_played=0, button=None),
     "last_big_blind is 'C' before the first hand"),
    # The deck and info
    (deleter("deck_random", "gauss_next"), "deck_random has no gauss_next"),
    (setter("deck_random", "state", value="0" * 4992), "deck_random's state is all zeros, so "
                                                      "it would only ever give zeros"),
    # The rest of the first word isn't part of the state.
    (setter("deck_random", "state", value="7fffffff" + "0" * 4984), "deck_random's state is all "
                                                                    "zeros"),
    (setter("deck_random", "position", value=True), "deck_random's position is True"),
    (setter("info", value=[]), "info isn't a JSON object"),
])
def test_a_save_that_couldnt_have_been_made_is_refused(change, message):
    saved = forged(change)
    with pytest.raises(SavedMatchError, match=f"^Can't restore this match: {message}"):
        restore_match(saved)


@pytest.mark.parametrize("saved, message", [
    ([], "it isn't a JSON object"),
    ({"format": 2}, "it's in format 2, but only format 1 can be restored"),
    ({"format": "1"}, "it's in format '1'"),
    ({"format": True}, "it's in format True"),
    ({}, "it's in format None"),
])
def test_a_save_in_another_format_is_refused(saved, message):
    with pytest.raises(SavedMatchError, match=f"^Can't restore this match: {message}"):
        restore_match(saved)


def test_a_save_changed_since_it_was_made_is_refused():
    saved = base()
    saved["seats"][0]["chips"] += 10
    with pytest.raises(SavedMatchError, match="its checksum doesn't match, so it has been "
                                              "changed since it was saved"):
        restore_match(saved)
    saved = base()
    saved["checksum"] = None
    with pytest.raises(SavedMatchError, match="its checksum doesn't match"):
        restore_match(saved)


def test_a_save_holding_what_json_cant_is_refused():
    file = io.StringIO(json.dumps(base()).replace('"gauss_next": null', '"gauss_next": NaN', 1))
    with pytest.raises(SavedMatchError, match="it holds something JSON can't, such as NaN"):
        restore_match(read_saved_match(file))


def read(path):
    with open(path, encoding="utf-8") as file:
        return read_saved_match(file)


def test_a_save_is_written_to_a_file_all_at_once(tmp_path):
    path = tmp_path / "match.json"
    write_saved_match_file(base(), str(path))
    assert read(path) == base()
    text = io.StringIO()
    write_saved_match(base(), text)
    assert path.read_text(encoding="utf-8") == text.getvalue()
    # Nothing is left beside it.
    assert os.listdir(tmp_path) == ["match.json"]


def test_a_save_that_fails_leaves_the_file_as_it_was(tmp_path, monkeypatch):
    # Such as the save the match was resumed from, which may be its only copy.
    path = tmp_path / "match.json"
    path.write_text("the last save")
    unwritable = base()
    unwritable["info"] = {"odds": math.nan}
    with pytest.raises(ValueError):
        write_saved_match_file(unwritable, str(path))

    def fail(source, destination):
        raise OSError("the disk is full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="the disk is full"):
        write_saved_match_file(base(), str(path))
    assert path.read_text() == "the last save"
    assert os.listdir(tmp_path) == ["match.json"]


@pytest.mark.skipif(sys.platform == "win32",
                    reason="Windows has no permission bits, and needs special permission to "
                           "make links")
def test_a_save_keeps_its_files_permissions_and_writes_through_links(tmp_path):
    path = tmp_path / "match.json"
    path.write_text("the last save")
    os.chmod(path, 0o640)
    write_saved_match_file(base(), str(path))
    assert os.stat(path).st_mode & 0o777 == 0o640
    os.symlink(path, tmp_path / "link.json")
    later = forged(setter("info", value={"later": True}))
    write_saved_match_file(later, str(tmp_path / "link.json"))
    assert os.path.islink(tmp_path / "link.json") and read(path) == later


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no permission bits")
@pytest.mark.parametrize("umask", [0o022, 0o077, 0o002])
def test_a_new_save_gets_the_permissions_a_new_file_would(tmp_path, umask):
    old = os.umask(umask)
    try:
        write_saved_match_file(base(), str(tmp_path / "match.json"))
        (tmp_path / "opened.json").write_text("")
    finally:
        # Saving leaves the umask as it was.
        assert os.umask(old) == umask
    assert os.stat(tmp_path / "match.json").st_mode & 0o777 == 0o666 & ~umask \
        == os.stat(tmp_path / "opened.json").st_mode & 0o777


def test_a_save_never_writes_over_a_file_it_didnt_make(tmp_path, monkeypatch):
    # Such as another save's file, made at the same moment with the same name.
    names = iter(["taken", "taken", "free"])
    monkeypatch.setattr("output_files.secrets.token_hex", lambda size: next(names))
    (tmp_path / ".saved-match-taken.tmp").write_text("another save")
    write_saved_match_file(base(), str(tmp_path / "match.json"))
    assert (tmp_path / ".saved-match-taken.tmp").read_text() == "another save"
    assert read(tmp_path / "match.json") == base()
    assert sorted(os.listdir(tmp_path)) == [".saved-match-taken.tmp", "match.json"]


def test_a_save_is_on_disk_before_it_takes_the_files_place(tmp_path, monkeypatch):
    path = tmp_path / "match.json"
    path.write_text("the last save")
    steps = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(handle):
        # Everything written has reached the file by then.
        steps.append(("fsync", os.fstat(handle).st_size))
        real_fsync(handle)

    def replace(source, destination):
        steps.append(("replace", os.path.basename(destination)))
        real_replace(source, destination)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    write_saved_match_file(base(), str(path))
    assert [step for step, _ in steps] == ["fsync", "replace"]
    assert steps[1][1] == "match.json" and read(path) == base()
    assert steps[0][1] == os.path.getsize(path)


def test_a_save_path_is_checked_before_playing(tmp_path, monkeypatch):
    assert save_path_problem(str(tmp_path / "match.json")) is None
    # A file named on its own is in the current folder, as given on the command line.
    monkeypatch.chdir(tmp_path)
    assert save_path_problem("match.json") is None
    write_saved_match_file(base(), "match.json")
    assert read(tmp_path / "match.json") == base()
    (tmp_path / "match.json").unlink()
    assert save_path_problem(str(tmp_path)) == f"{tmp_path} is a folder"
    # A file that could be written over still needs a folder that takes a new file, which
    # the save is written to first. Faked, so it runs as root too.
    (tmp_path / "match.json").write_text("the last save")
    real_access = os.access
    monkeypatch.setattr(os, "access", lambda where, mode: (
        not mode & os.W_OK if where == str(tmp_path) else real_access(where, mode)))
    assert save_path_problem(str(tmp_path / "match.json")) == \
        f"{tmp_path} can't take a new file, which saving writes first"


@pytest.mark.parametrize("file, error", [
    (io.StringIO('{"type": "saved_match"'), "JSONDecodeError"),
    # Not UTF-8, such as a program given by mistake.
    (io.TextIOWrapper(io.BytesIO(b"\xcf\xfa\xed\xfe\x07\x00"), encoding="utf-8"),
     "UnicodeDecodeError"),
    # Nested too deeply for json to follow.
    (io.StringIO("[" * 100_000), "RecursionError"),
    # A number with more digits than Python reads.
    (io.StringIO('{"format": ' + "1" * 5000 + "}"), "ValueError"),
])
def test_a_file_that_isnt_json_that_can_be_read_is_refused(file, error):
    with pytest.raises(SavedMatchError, match=f"^Can't restore this match: it isn't JSON that "
                                              f"can be read \\({error}: "):
        read_saved_match(file)


class Sizes:
    """Keeps a tuple setting, which JSON reads back as a list."""

    def __init__(self, rng=None, sizes=(1, 2)):
        self._rng = rng or random.Random()
        self._sizes = sizes

    def __call__(self, view):
        return (Action.CALL, 0) if view.legal.can_call else (Action.CHECK, 0)


def test_a_bot_with_a_tuple_setting_restores(monkeypatch):
    monkeypatch.setitem(BOTS, "sizes", Bot("Sizes.", Sizes))
    match = heads_up(Sizes(random.Random(1)))
    match.play_hand()
    saved = json.loads(json.dumps(save_match(match, {"A": "sizes", "B": "random"})))
    assert saved["seats"][0]["bot"]["settings"] == {"sizes": [1, 2]}
    assert restore_match(saved).agents["A"]._sizes == (1, 2)


def test_a_bot_that_cant_be_described_any_more_is_refused(monkeypatch):
    saved = base()
    monkeypatch.setitem(BOTS, "random", Bot("Forgets.", Forgetful))
    with pytest.raises(SavedMatchError, match="A's bot, random, can't be described any more: "
                                              "Can't describe random"):
        restore_match(saved)


def test_a_bot_whose_settings_changed_since_it_was_saved_is_refused(monkeypatch):
    saved = base()
    monkeypatch.setitem(BOTS, "tuned", BOTS["strength"])
    with pytest.raises(SavedMatchError, match="B's bot, tuned, was saved as HandStrengthAgent "
                                              "with .* so it would play differently"):
        restore_match(saved)


def test_seats_saved_without_a_bot_need_their_agents_and_only_those():
    seats = [("Human", CallingStationAgent()), ("Bot", RandomAgent(random.Random(1))),
             ("Fuzz", FuzzAgent(random.Random(2)))]
    match = Match(seats, 100, 1, 2, rng=random.Random(3))
    match.play_hand()
    saved = save_match(match, {"Bot": "random"})
    with pytest.raises(ValueError, match="These seats were saved without an agent, so agents "
                                         "needs one for each: Human, Fuzz\\."):
        restore_match(saved)
    with pytest.raises(ValueError, match="needs one for each: Fuzz\\."):
        restore_match(saved, {"Human": seats[0][1]})
    with pytest.raises(ValueError, match="agents has Bot, but only seats saved without a bot "
                                         "take one: Human, Fuzz"):
        restore_match(saved, {"Human": seats[0][1], "Fuzz": seats[2][1], "Bot": seats[1][1]})
    every_bot = save_match(Match(seats[1:2] + [("C", CallingStationAgent())], 10, 1, 2),
                           {"Bot": "random", "C": "calling"})
    with pytest.raises(ValueError, match="agents has Human, but only seats saved without a "
                                         "bot take one: none here"):
        restore_match(every_bot, {"Human": seats[0][1]})
    restored = restore_match(saved, {"Human": seats[0][1], "Fuzz": seats[2][1]})
    assert restored.agents["Human"] is seats[0][1] and restored.agents["Fuzz"] is seats[2][1]
    assert type(restored.agents["Bot"]) is RandomAgent
    assert restored.agents["Bot"] is not seats[1][1]


def test_on_action_and_on_event_are_given_to_the_restored_match():
    match = heads_up()
    match.play_hand()
    actions, events = [], []
    restored = restore_match(save_match(match, {"A": "random", "B": "random"}),
                             on_action=lambda *args: actions.append(args), on_event=events.append)
    restored.play_hand()
    assert actions and isinstance(events[0], HandStarted) and events[0].hand == 2


# What the save is made from

def test_a_game_only_resumes_before_its_first_hand_with_its_own_players():
    match = heads_up()
    game = match.game
    other = heads_up().players[0]
    with pytest.raises(ValueError, match="A isn't playing in this game"):
        game.resume(3, other, match.players[1])
    with pytest.raises(ValueError, match="A isn't playing in this game"):
        game.resume(3, match.players[1], other)
    match.play_hand()
    with pytest.raises(ValueError, match="Only a game that hasn't started a hand can resume"):
        game.resume(3, match.players[0], match.players[1])


def test_a_game_shows_the_button_and_big_blind_between_hands():
    seats = [(name, CallingStationAgent()) for name in "ABC"]
    deck = random.Random(1)
    match = Match(seats, 100, 1, 2, rng=deck)
    assert (match.game.button, match.game.last_big_blind, match.game.rng) == (None, None, deck)
    match.play_hand()
    a, b, c = match.players
    assert (match.game.button, match.game.last_big_blind) == (a, c)
    match.play_hand()
    assert (match.game.button, match.game.last_big_blind) == (b, a)


def test_a_match_lists_its_agents_by_name_in_seat_order():
    seats = [(name, CallingStationAgent()) for name in "CAB"]
    assert list(Match(seats, 100, 1, 2).agents.items()) == seats


def test_a_history_carries_on_from_where_its_match_was_saved():
    file = io.StringIO()
    writer = HandHistoryWriter(file)
    writer.resume_match(3, 7, ANTES)
    game_events = []
    match = Match([("A", CallingStationAgent()), ("B", CallingStationAgent())], 100,
                  rng=random.Random(1), schedule=ANTES, on_event=game_events.append)
    match.game.resume(7, match.players[0], match.players[1])
    match.play_hand()
    for event in game_events:
        writer(event)
    line = json.loads(file.getvalue())
    # The hand is numbered on from the saved ones, at its level, in the schedule's format.
    assert (line["format"], line["match"], line["hand"], line["level"]) == (2, 3, 8, 2)
    # A hand that doesn't follow on is refused, as with start_match.
    writer.resume_match(3, 9, ANTES)
    with pytest.raises(ValueError, match="Hand 8 doesn't follow on from match 3"):
        writer(game_events[0])
    # Later matches are numbered after it.
    writer.resume_match(1, 0, FIXED)
    writer.start_match(["A", "B"], 100, schedule=FIXED)
    assert json.loads(file.getvalue().splitlines()[-1])["match"] == 2


@pytest.mark.parametrize("number, hands", [(0, 3), (1, -1)])
def test_a_history_only_resumes_a_real_match(number, hands):
    with pytest.raises(ValueError, match=f"Can't resume match {number} after {hands} hands"):
        HandHistoryWriter(io.StringIO()).resume_match(number, hands, FIXED)
