import io
import json
import random
import pytest
from blinds import BlindLevel, BlindSchedule
from card import Card
from conftest import cards, stack_deck
from game import Action, BlindsPosted, Game, HandStarted, SeatStart
from hand_history import (FORMAT, FORMATS, HandHistoryWriter, card_text, parse_card, read_records,
                          record_events)
from match import Match
from player import Player
from random_agent import RandomAgent
from simulation import CashSimulation, Simulation
from test_events import plain

FOLD = (Action.FOLD, 0)
FULL_DECK = [rank + suit for rank in "2 3 4 5 6 7 8 9 10 J Q K A".split() for suit in "HDCS"]
# Seeds for whole random-bot matches, by player count, picked so each match has the hands the
# tests need. test_the_matches_have_every_kind_of_hand checks they do.
SEEDS = {2: 1, 3: 3, 8: 11}
# Blinds going up every 3 hands, with each player's ante and then a big blind ante, for
# matches written in format 2.
RISING = BlindSchedule((BlindLevel(1, 2), BlindLevel(2, 4, 1), BlindLevel(3, 6, 2),
                        BlindLevel(5, 10, 10, True)), 3)


def random_seats(count, seed=0):
    return [(f"Bot {i}", RandomAgent(random.Random(seed + i))) for i in range(count)]


def record_match(count, seed, chips=60, blinds=(1, 2), max_hands=None, schedule=None):
    """Runs a whole random-bot match saving its history, and returns the file's text, every
    event the match reported, and the match."""
    file = io.StringIO()
    events = []
    writer = HandHistoryWriter(file, on_event=events.append)
    seats = random_seats(count, seed)
    if schedule is not None:
        blinds = (None, None)
    writer.start_match([name for name, _ in seats], chips, *blinds, max_hands, schedule=schedule)
    match = Match(seats, chips, *blinds, rng=random.Random(seed), on_event=writer,
                  schedule=schedule)
    match.run(max_hands)
    return file.getvalue(), events, match


def hands(records):
    return [r for r in records if r["type"] == "hand"]


def stacks_after(hand):
    """Each player's chips after a hand, worked out from its record alone: their stack before
    the antes and blinds, less their ante, their blind and the last bet they made on each
    street, plus their shares."""
    put_in = {}
    for ante in hand.get("antes", []):
        put_in[ante["name"]] = ante["amount"]
    blinds = hand["blinds"]
    street_bets = {("preflop", b["name"]): b["amount"] for b in blinds.values()}
    for action in hand["actions"]:
        if action["action"] in ("call", "raise"):
            street_bets[action["street"], action["name"]] = action["amount"]
    for (_, name), amount in street_bets.items():
        put_in[name] = put_in.get(name, 0) + amount
    stacks = {s["name"]: s["chips"] - put_in.get(s["name"], 0) for s in hand["seats"]}
    for pot in hand["pots"]:
        for name, share in zip(pot["winners"], pot["shares"]):
            stacks[name] += share
    return stacks


def test_cards_are_written_rank_then_suit():
    assert card_text(Card("10", "H")) == "10H"
    assert card_text(Card("A", "S")) == "AS"
    card = parse_card("10H")
    assert (card.value, card.suit) == ("10", "H")
    assert [card_text(parse_card(text)) for text in FULL_DECK] == FULL_DECK


def test_a_hand_is_written_on_one_line_as_the_docstring_shows():
    file = io.StringIO()
    writer = HandHistoryWriter(file)
    writer.start_match(["A", "B"], 100, 5, 10)
    game = Game([Player("A", 100), Player("B", 100)], 5, 10, lambda player, game: FOLD,
                on_event=writer)
    stack_deck(game, "AS KS AH KH")
    game.play_hand()
    # Written as soon as the last pot is paid, with no later event needed.
    match_line, hand_line = file.getvalue().splitlines()
    assert json.loads(match_line) == {
        "type": "match", "format": 1, "match": 1, "players": ["A", "B"], "starting_chips": 100,
        "small_blind": 5, "big_blind": 10, "max_hands": None, "info": {}}
    assert hand_line == (
        '{"type":"hand","format":1,"match":1,"hand":1,"small_blind":5,"big_blind":10,'
        '"button":"A","seats":[{"name":"A","chips":100,"cards":["AS","AH"]},{"name":"B",'
        '"chips":100,"cards":["KS","KH"]}],"blinds":{"small":{"name":"A","amount":5},'
        '"big":{"name":"B","amount":10}},"actions":[{"name":"A","street":"preflop",'
        '"action":"fold","amount":0}],"board":[],"showdown":null,"pots":[{"amount":15,'
        '"eligible":["B"],"winners":["B"],"shares":[15],"uncalled":5}]}')


def test_a_match_must_be_started_before_its_first_hand():
    writer = HandHistoryWriter(io.StringIO())
    game = Game([Player("A", 100), Player("B", 100)], 5, 10, lambda player, game: FOLD,
                on_event=writer)
    with pytest.raises(ValueError, match="start_match"):
        game.play_hand()


def test_each_match_must_be_started_not_just_the_first():
    file = io.StringIO()
    writer = HandHistoryWriter(file)
    writer.start_match(["A", "B"], 100, 5, 10)
    Game([Player("A", 100), Player("B", 100)], 5, 10, lambda player, game: FOLD,
         on_event=writer).play_hand()
    # A second game on the same writer starts again from hand 1, with no match line for it.
    second = Game([Player("C", 50), Player("D", 50)], 1, 2, lambda player, game: FOLD,
                  on_event=writer)
    with pytest.raises(ValueError, match="Hand 1 doesn't follow on from match 1"):
        second.play_hand()
    assert [r["type"] for r in read_records(io.StringIO(file.getvalue()))] == ["match", "hand"]
    # Started properly, it's match 2 with its own blind sizes.
    writer.start_match(["C", "D"], 50, 1, 2)
    Game([Player("C", 50), Player("D", 50)], 1, 2, lambda player, game: FOLD,
         on_event=writer).play_hand()
    last = list(read_records(io.StringIO(file.getvalue())))[-1]
    assert (last["match"], last["hand"], last["small_blind"], last["big_blind"]) == (2, 1, 1, 2)


def test_each_hand_must_be_at_the_blinds_and_antes_the_match_was_started_with():
    def write(played, hands=1, **start):
        writer = HandHistoryWriter(io.StringIO())
        writer.start_match(["A", "B"], 100, **start)
        game = Game([Player("A", 100), Player("B", 100)], None, None,
                    lambda player, game: FOLD, on_event=writer, schedule=played)
        for _ in range(hands):
            game.play_hand()

    # Given only blinds, a match with antes would be written in format 1 without them.
    with pytest.raises(ValueError, match=r"Hand 1 is at level 1, BlindLevel\(small_blind=5, "
                                         r"big_blind=10, ante=2, big_blind_ante=False\), but "
                                         r"match 1 was started with level 1, BlindLevel\("
                                         r"small_blind=5, big_blind=10, ante=0, "
                                         r"big_blind_ante=False\) for it\. Give start_match"):
        write(BlindSchedule.fixed(5, 10, 2), small_blind=5, big_blind=10)
    # Other blinds would be written as the match line's.
    with pytest.raises(ValueError, match=r"Hand 1 is at level 1, BlindLevel\(small_blind=1, "
                                         r"big_blind=2, .* was started with level 1, "
                                         r"BlindLevel\(small_blind=5, big_blind=10"):
        write(BlindSchedule.fixed(1, 2), small_blind=5, big_blind=10)
    # And another schedule from the hand where the two part.
    rising = BlindSchedule((BlindLevel(5, 10), BlindLevel(10, 20)), 2)
    write(BlindSchedule.fixed(5, 10), hands=2, schedule=rising)
    with pytest.raises(ValueError, match=r"Hand 3 is at level 1, .* started with level 2, "
                                         r"BlindLevel\(small_blind=10, big_blind=20"):
        write(BlindSchedule.fixed(5, 10), hands=3, schedule=rising)
    write(rising, hands=5, schedule=rising)


def test_a_hand_at_another_level_is_refused_even_with_the_same_blinds():
    # Two levels with the same blinds, so the third hand differs from fixed blinds only in its
    # level, which the lines would otherwise leave out.
    played = BlindSchedule((BlindLevel(5, 10), BlindLevel(5, 10)), 2)
    writer = HandHistoryWriter(io.StringIO())
    writer.start_match(["A", "B"], 100, 5, 10)
    game = Game([Player("A", 100), Player("B", 100)], None, None, lambda player, game: FOLD,
                on_event=writer, schedule=played)
    game.play_hand()
    game.play_hand()
    with pytest.raises(ValueError, match=r"Hand 3 is at level 2, BlindLevel\(small_blind=5, "
                                         r"big_blind=10, .* started with level 1, "
                                         r"BlindLevel\(small_blind=5, big_blind=10"):
        game.play_hand()


def test_a_hand_started_without_stakes_is_refused():
    # Only an event built by hand has no stakes, and it can't say what blinds were played.
    writer = HandHistoryWriter(io.StringIO())
    writer.start_match(["A", "B"], 100, 5, 10)
    seats = (SeatStart("A", 100, tuple(cards("AS AH"))), SeatStart("B", 100, tuple(cards("KS KH"))))
    with pytest.raises(ValueError, match=r"Hand 1 is at level 1, None, but match 1 was started "
                                         r"with level 1, BlindLevel\(small_blind=5, big_blind=10"):
        writer(HandStarted(1, "A", "A", "B", seats))


def test_the_writer_passes_every_event_on_after_saving_it():
    file = io.StringIO()
    seen = []

    def on_event(event):
        # The hand line is already saved when its last pot is passed on.
        seen.append((type(event).__name__, file.getvalue().count("\n")))

    writer = HandHistoryWriter(file, on_event)
    writer.start_match(["A", "B"], 100, 5, 10)
    Game([Player("A", 100), Player("B", 100)], 5, 10, lambda player, game: FOLD,
         on_event=writer).play_hand()
    assert seen == [("HandStarted", 1), ("BlindsPosted", 1), ("ActionTaken", 1),
                    ("PotAwarded", 2)]


@pytest.mark.parametrize("count", [2, 3, 8])
def test_reading_a_file_back_gives_every_event_the_match_reported(count):
    text, events, _ = record_match(count, SEEDS[count])
    records = list(read_records(io.StringIO(text)))
    rebuilt = [event for record in records for event in record_events(record)]
    assert plain(rebuilt) == plain(events)
    # Written then read gives the same data, byte for byte.
    assert "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records) == text


@pytest.mark.parametrize("count", [2, 3, 8])
def test_the_matches_have_every_kind_of_hand(count):
    # The round trip, stack and replay tests only mean something if these come up.
    records = list(read_records(io.StringIO(record_match(count, SEEDS[count])[0])))
    pots = [pot for hand in hands(records) for pot in hand["pots"]]
    assert any(len(hand["pots"]) > 1 for hand in hands(records))
    assert any(hand["showdown"] for hand in hands(records))
    assert any(hand["showdown"] is None for hand in hands(records))
    assert any(pot["uncalled"] for pot in pots)
    assert any(len(pot["winners"]) > 1 for pot in pots)
    # Heads-up, both players put the same into a split pot, so it can't split unevenly.
    assert any(len(set(pot["shares"])) > 1 for pot in pots) == (count > 2)
    assert any(len(hand["board"]) == 5 and not any(a["street"] == "river" for a in hand["actions"])
               for hand in hands(records))
    assert sum(r["type"] == "busted" for r in records) == count - 1


@pytest.mark.parametrize("count", [2, 3, 8])
def test_chip_stacks_can_be_rebuilt_from_the_file_alone(count):
    text, _, match = record_match(count, SEEDS[count])
    records = list(read_records(io.StringIO(text)))
    (start,) = [r for r in records if r["type"] == "match"]
    stacks = {name: start["starting_chips"] for name in start["players"]}
    busted = []
    for record in records:
        if record["type"] == "hand":
            # Everyone with chips is dealt in, with the stack the last hand left them.
            assert {s["name"]: s["chips"] for s in record["seats"]} == \
                {name: chips for name, chips in stacks.items() if chips > 0}
            stacks.update(stacks_after(record))
        elif record["type"] == "busted":
            assert stacks[record["name"]] == 0
            busted.append(record["name"])
    (over,) = [r for r in records if r["type"] == "match_over"]
    assert over["hands_played"] == len(hands(records)) == match.hands_played
    assert [(s["name"], s["chips"]) for s in over["standings"]] == \
        [(p.name, p.chips) for p in match.standings()]
    assert stacks == {p.name: p.chips for p in match.players}
    assert busted == [p.name for p in match.eliminated]
    assert sum(stacks.values()) == count * start["starting_chips"]


def replay(hand):
    """Plays a hand record through a new Game, with the same seats, cards and decisions, and
    returns the events it reports."""
    used = {text for seat in hand["seats"] for text in seat["cards"]} | set(hand["board"])
    spare = iter(text for text in FULL_DECK if text not in used)
    holes = [seat["cards"] for seat in hand["seats"]]
    board = hand["board"]
    # Hole cards go round the table twice, then a card is burned before each street.
    order = [hole[0] for hole in holes] + [hole[1] for hole in holes]
    for start, end in [(0, 3), (3, 4), (4, 5)]:
        order += [next(spare)] + (board[start:end] or [next(spare) for _ in range(end - start)])
    actions = iter((Action(a["action"]), a["amount"]) for a in hand["actions"])
    players = [Player(seat["name"], seat["chips"]) for seat in hand["seats"]]
    events = []
    schedule = BlindSchedule.fixed(hand["small_blind"], hand["big_blind"], hand.get("ante", 0),
                                   hand.get("big_blind_ante", False))
    game = Game(players, None, None, lambda player, game: next(actions), on_event=events.append,
                schedule=schedule)
    stack_deck(game, " ".join(order))
    game.play_hand()
    assert next(actions, None) is None
    return events


@pytest.mark.parametrize("count", [2, 3, 8])
def test_every_hand_replays_exactly_through_the_engine(count):
    text, _, _ = record_match(count, SEEDS[count])
    for hand in hands(read_records(io.StringIO(text))):
        # Hand numbers restart, since each replay is the first hand of a new game.
        assert plain(replay({**hand, "hand": 1})) == plain(record_events({**hand, "hand": 1}))


@pytest.mark.parametrize("count", [2, 3, 8])
def test_a_match_with_antes_and_levels_reads_back_rebuilds_and_replays(count):
    text, events, match = record_match(count, SEEDS[count], schedule=RISING)
    records = list(read_records(io.StringIO(text)))
    assert {record["format"] for record in records} == {2}
    rebuilt = [event for record in records for event in record_events(record)]
    assert plain(rebuilt) == plain(events)
    assert "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records) == text
    # Every stack adds up from the file alone, antes included.
    stacks = {name: 60 for name in records[0]["players"]}
    for hand in hands(records):
        assert {s["name"]: s["chips"] for s in hand["seats"]} == \
            {name: chips for name, chips in stacks.items() if chips > 0}
        stacks.update(stacks_after(hand))
        # Each replays as the first hand of a game at its level's blinds and ante.
        first = {**hand, "hand": 1, "level": 1}
        assert plain(replay(first)) == plain(record_events(first))
    assert stacks == {p.name: p.chips for p in match.players}
    # The match got as far as each player posting an ante.
    assert {hand["level"] for hand in hands(records)} >= {1, 2, 3}
    assert [hand["antes"] for hand in hands(records) if hand["level"] == 1] == \
        [[]] * sum(hand["level"] == 1 for hand in hands(records))
    assert all(len(hand["antes"]) == len(hand["seats"]) for hand in hands(records)
               if hand["level"] in (2, 3))


def test_a_match_with_antes_is_written_in_format_2_as_the_docstring_shows():
    file = io.StringIO()
    writer = HandHistoryWriter(file)
    schedule = BlindSchedule((BlindLevel(5, 10, 2), BlindLevel(10, 20, 20, True)), 3)
    writer.start_match(["A", "B"], 100, None, None, schedule=schedule)
    game = Game([Player("A", 100), Player("B", 100)], None, None, lambda player, game: FOLD,
                on_event=writer, schedule=schedule)
    stack_deck(game, "AS KS AH KH")
    game.play_hand()
    match_line, hand_line = file.getvalue().splitlines()
    assert json.loads(match_line) == {
        "type": "match", "format": 2, "match": 1, "players": ["A", "B"], "starting_chips": 100,
        "small_blind": 5, "big_blind": 10, "max_hands": None, "info": {},
        "levels": [{"small_blind": 5, "big_blind": 10, "ante": 2, "big_blind_ante": False},
                   {"small_blind": 10, "big_blind": 20, "ante": 20, "big_blind_ante": True}],
        "hands_per_level": 3}
    assert hand_line == (
        '{"type":"hand","format":2,"match":1,"hand":1,"level":1,"small_blind":5,"big_blind":10,'
        '"ante":2,"big_blind_ante":false,"button":"A","seats":[{"name":"A","chips":100,'
        '"cards":["AS","AH"]},{"name":"B","chips":100,"cards":["KS","KH"]}],"blinds":{"small":'
        '{"name":"A","amount":5},"big":{"name":"B","amount":10}},"antes":[{"name":"A",'
        '"amount":2},{"name":"B","amount":2}],"actions":[{"name":"A","street":"preflop",'
        '"action":"fold","amount":0}],"board":[],"showdown":null,"pots":[{"amount":19,'
        '"eligible":["B"],"winners":["B"],"shares":[19],"uncalled":5}]}')


def test_fixed_blinds_given_as_a_schedule_are_written_in_format_1_byte_for_byte():
    def written(*blinds, schedule=None):
        file = io.StringIO()
        writer = HandHistoryWriter(file)
        writer.start_match(["A", "B"], 100, *blinds, schedule=schedule)
        game = Game([Player("A", 100), Player("B", 100)], 5, 10, lambda player, game: FOLD,
                    on_event=writer)
        stack_deck(game, "AS KS AH KH")
        game.play_hand()
        return file.getvalue()

    assert written(5, 10) == written(None, None, schedule=BlindSchedule.fixed(5, 10)) == \
        written(5, 10, schedule=BlindSchedule.fixed(5, 10))
    assert '"format":1' in written(5, 10) and '"level"' not in written(5, 10)


def test_a_format_1_file_from_before_antes_still_reads():
    # As hand histories were written before format 2, every hand at level 1 with no ante.
    lines = [
        '{"type":"match","format":1,"match":1,"players":["A","B"],"starting_chips":100,'
        '"small_blind":5,"big_blind":10,"max_hands":null,"info":{}}\n',
        '{"type":"hand","format":1,"match":1,"hand":1,"small_blind":5,"big_blind":10,'
        '"button":"A","seats":[{"name":"A","chips":100,"cards":["AS","AH"]},{"name":"B",'
        '"chips":100,"cards":["KS","KH"]}],"blinds":{"small":{"name":"A","amount":5},'
        '"big":{"name":"B","amount":10}},"actions":[{"name":"A","street":"preflop",'
        '"action":"fold","amount":0}],"board":[],"showdown":null,"pots":[{"amount":15,'
        '"eligible":["B"],"winners":["B"],"shares":[15],"uncalled":5}]}\n']
    records = list(read_records(lines))
    started, posted = record_events(records[1])[:2]
    assert isinstance(started, HandStarted) and isinstance(posted, BlindsPosted)
    assert (started.level, started.stakes) == (1, BlindLevel(5, 10))
    assert posted.antes == ()
    assert FORMATS == (1, 2) and FORMAT == 2


def test_reading_skips_blank_lines_and_refuses_unknown_formats():
    line = json.dumps({"type": "match", "format": FORMAT})
    assert list(read_records([line + "\n", "\n", "  \n", line])) == [json.loads(line)] * 2
    newer = json.dumps({"type": "match", "format": FORMAT + 1})
    with pytest.raises(ValueError, match="Line 2 is in format 3, but only formats 1 and 2 can "
                                         "be read"):
        list(read_records([line, newer]))
    with pytest.raises(ValueError, match="format None"):
        list(read_records(['{"type": "match"}']))
    # True equals 1, but isn't format 1.
    with pytest.raises(ValueError, match="format True"):
        list(read_records(['{"type": "match", "format": true}']))
    for not_an_object in ["[1]", '"x"', "1", "null"]:
        with pytest.raises(ValueError, match="Line 1 isn't a JSON object"):
            list(read_records([not_an_object]))


def test_a_match_line_has_no_event():
    assert record_events({"type": "match", "format": FORMAT}) == []


def test_busted_lines_name_the_hand_and_matches_are_numbered():
    file = io.StringIO()
    writer = HandHistoryWriter(file)
    always_shove = lambda view: (Action.RAISE, view.legal.max_raise_to) \
        if view.legal.can_raise else (Action.CALL, 0)
    for number in range(2):
        writer.start_match(["A", "B"], 10, 1, 2, max_hands=50, info={"game": number})
        Match([("A", always_shove), ("B", always_shove)], 10, 1, 2,
              rng=random.Random(number), on_event=writer).run(50)
    records = list(read_records(io.StringIO(file.getvalue())))
    assert [(r["type"], r["match"]) for r in records if r["type"] != "hand"] == [
        ("match", 1), ("busted", 1), ("match_over", 1),
        ("match", 2), ("busted", 2), ("match_over", 2)]
    assert [r["info"] for r in records if r["type"] == "match"] == [{"game": 0}, {"game": 1}]
    assert [r["max_hands"] for r in records if r["type"] == "match"] == [50, 50]
    for record in records:
        if record["type"] == "busted":
            last_hand = [r for r in hands(records) if r["match"] == record["match"]][-1]
            assert record["hand"] == last_hand["hand"]
            assert stacks_after(last_hand)[record["name"]] == 0


def simulation_history(seed, **options):
    file = io.StringIO()
    results = Simulation(random_seats(4, seed), 40, 1, 2, rng=random.Random(seed),
                         history=HandHistoryWriter(file), **options).run(5)
    return file.getvalue(), results


def test_a_simulation_saves_every_game_in_order():
    text, results = simulation_history(1, max_hands=200)
    records = list(read_records(io.StringIO(text)))
    starts = [r for r in records if r["type"] == "match"]
    assert [r["match"] for r in starts] == [1, 2, 3, 4, 5]
    # The seating rotates each game, as the simulation plays them.
    assert [r["players"][0] for r in starts] == ["Bot 0", "Bot 1", "Bot 2", "Bot 3", "Bot 0"]
    assert all(r["max_hands"] == 200 and r["starting_chips"] == 40 for r in starts)
    assert len(hands(records)) == results.hands
    overs = [r for r in records if r["type"] == "match_over"]
    winners = [r["standings"][0]["name"] for r in overs]
    assert {name: winners.count(name) for name in results.records} == \
        {name: record.wins for name, record in results.records.items()}
    assert [r["type"] for r in records][-1] == "match_over"


def test_the_same_seed_saves_the_same_bytes():
    assert simulation_history(3) == simulation_history(3)
    assert simulation_history(3)[0] != simulation_history(4)[0]

    def cash(seed):
        file = io.StringIO()
        CashSimulation(random_seats(3, seed), 50, 1, 2, rng=random.Random(seed),
                       history=HandHistoryWriter(file)).run(10)
        return file.getvalue()

    assert cash(5) == cash(5)
    assert cash(5) != cash(6)


def test_saving_histories_changes_no_results():
    def outcome(results):
        return [(name, r.wins, r.places) for name, r in results.records.items()], results.hands

    plain_results = Simulation(random_seats(4, 7), 40, 1, 2, rng=random.Random(7)).run(5)
    assert outcome(simulation_history(7)[1]) == outcome(plain_results)

    def cash(history):
        results = CashSimulation(random_seats(3, 8), 50, 1, 2, rng=random.Random(8),
                                 history=history).run(10)
        return {name: r.deals for name, r in results.records.items()}, results.hands

    assert cash(HandHistoryWriter(io.StringIO())) == cash(None)


@pytest.mark.parametrize("duplicate", [True, False])
def test_a_cash_simulation_saves_each_hand_as_a_match_of_its_own(duplicate):
    file = io.StringIO()
    results = CashSimulation(random_seats(3, 9), 50, 1, 2, duplicate=duplicate,
                             rng=random.Random(9), history=HandHistoryWriter(file)).run(4)
    records = list(read_records(io.StringIO(file.getvalue())))
    # Anyone who lost their whole stack in the hand busted out of its one-hand match.
    assert [r["type"] for r in records if r["type"] != "busted"] == ["match", "hand"] * results.hands
    for number, record in enumerate(records):
        if record["type"] == "busted":
            assert records[number - 1]["type"] in ("hand", "busted")
            assert stacks_after(hands(records[:number])[-1])[record["name"]] == 0
    assert any(record["type"] == "busted" for record in records)
    starts = [r for r in records if r["type"] == "match"]
    replays = 3 if duplicate else 1
    assert [r["info"] for r in starts] == [{"deal": n} for n in range(1, 5) for _ in range(replays)]
    assert all(r["max_hands"] == 1 for r in starts)
    # Duplicate deals rotate the seating every replay, and the others every deal.
    first_seats = ["Bot 0", "Bot 1", "Bot 2"] * 4 if duplicate else ["Bot 0", "Bot 1", "Bot 2", "Bot 0"]
    assert [r["players"][0] for r in starts] == first_seats
    assert [r["players"] for r in starts] == \
        [[seat["name"] for seat in hand["seats"]] for hand in hands(records)]
    for record in hands(records):
        assert record["hand"] == 1
        assert all(seat["chips"] == 50 for seat in record["seats"])
    if duplicate:
        # Every replay of a deal gets the same cards from each seat, and the same board as far
        # as the hand got.
        replayed = hands(records)[:3]
        assert len({str([s["cards"] for s in hand["seats"]]) for hand in replayed}) == 1
        longest = max((hand["board"] for hand in replayed), key=len)
        assert all(hand["board"] == longest[:len(hand["board"])] for hand in replayed)
    # Chips won per deal, rebuilt from the hands, match what the simulation measured.
    won = {name: [] for name in results.records}
    for deal in range(4):
        deal_hands = hands(records)[deal * replays:(deal + 1) * replays]
        for name in won:
            total = sum(stacks_after(hand)[name] - 50 for hand in deal_hands)
            won[name].append(total / 2 / replays)
    assert won == {name: record.deals for name, record in results.records.items()}


def test_malformed_json_reports_the_physical_history_line():
    records = read_records(['{"format":1,"type":"match"}', " ", '{"format":1,'])
    assert next(records)["type"] == "match"
    with pytest.raises(ValueError, match="Line 3") as error:
        next(records)
    assert isinstance(error.value.__cause__, json.JSONDecodeError)


@pytest.mark.parametrize("text", ["", "A", "1S", "10X", "ASD", None])
def test_invalid_card_text_is_refused(text):
    with pytest.raises(ValueError, match="Invalid card"):
        parse_card(text)


def test_replay_refuses_to_drop_unknown_records():
    with pytest.raises(ValueError, match="record type"):
        record_events({"type": "typo", "format": 1})


@pytest.mark.parametrize("size", [1, 2, 6])
def test_replay_refuses_partial_or_extra_streets(size):
    text, _, _ = record_match(2, 1, max_hands=1)
    hand = hands(read_records(text.splitlines()))[0]
    hand["board"] = FULL_DECK[:size]
    with pytest.raises(ValueError, match="board"):
        record_events(hand)


@pytest.mark.parametrize("board, streets", [
    ([], ["flop"]), ([], ["preflpo"]), (["AS", "2C", "8D"], ["flop", "preflop"]),
])
def test_replay_cannot_drop_or_reorder_actions(board, streets):
    text, _, _ = record_match(2, 1, max_hands=1)
    hand = hands(read_records(text.splitlines()))[0]
    hand["board"] = board
    hand["actions"] = [dict(hand["actions"][0], street=street) for street in streets]
    with pytest.raises(ValueError, match="street"):
        record_events(hand)
