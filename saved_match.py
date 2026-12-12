"""Saving a tournament Match between hands, and restoring it later to play on exactly as it
would have: the same cards, the same decisions, the same events and hand history lines, and
the same standings.

save_match turns a Match into a dict that json can write, and restore_match turns one back
into a Match ready for its next hand. write_saved_match and read_saved_match put one in an open
file and read it back, and write_saved_match_file saves one to a path without losing what was
there if it fails part way, which save_path_problem checks it can do before playing. To keep
adding to the same hand history file, open it for appending and call
HandHistoryWriter.resume_match with the match's number in the file, which info can keep.

Only between hands, and only before the match is over. Stop a match to save it between
play_hand calls, or with Match.run's stop_after. Match.run without stop_after plays to the end
and reports a MatchOver, so carrying the match on would report the end twice, and save_match
refuses a match run has finished. It also refuses a match part way through a hand, such as
from an on_event callback, or one a hand stopped part way through with an error. A restored
match doesn't have the last hand's details, such as game.payouts, game.seated and the board,
which are empty as before a first hand. The hand history has them.

Agents
------
A seat can be saved as a bot from agents.BOTS, by name, and is rebuilt by name when restored,
with its random source where it was. For that, the agent must keep its random source, if it
has one, as _rng, as every agent in this repo does, and keep nothing else that changes as it
plays. save_match checks it by building the bot afresh with the same random source and
comparing the two, and refuses an agent that isn't what the bot builds, or that has learned
something from the hands so far. It also refuses agents, or an agent and the deck, sharing one
random source, which restoring would split in two. The bot's agent and settings are saved,
and restoring refuses a bot whose settings have changed since, which would play differently.

Any other seat, such as a person in the UI, a bot that remembers past hands, or an agent that
isn't registered, is saved without its agent. restore_match must be given one for it, by name,
and whoever restores it is responsible for that agent carrying on where it was.

The format
----------
A saved match is a JSON object, written with json and readable as text. Its "format" is
SAVE_FORMAT, and restore_match refuses any other. Any change to the keys or what they mean
bumps it. The keys, in the order they're written:

    type            "saved_match"
    format          1
    hands_played    hands played so far, 0 or more
    max_hands       the most hands the match is to play, or null for no limit. Match.run
                    takes it, so pass it to the restored match's run.
    levels          the blind schedule's levels in order, as {"small_blind", "big_blind",
                    "ante", "big_blind_ante"}, like blinds.BlindLevel
    hands_per_level how many hands each level lasts, the last lasting the rest of the match,
                    or null when there's one level
    seats           every player in seat order, as {"name", "chips", "bot"}. bot is null for
                    a seat saved without its agent, or {"name", "agent", "settings",
                    "random"}: its name in agents.BOTS, its agent's class and settings as
                    benchmarking.describe_bot gives them, and its random source, or null for
                    an agent without one
    busted          the players who ran out of chips, in the order they did
    button          who had the button last hand, or null before the first hand
    last_big_blind  who posted the big blind last hand, or null before the first hand
    deck_random     the random source that shuffles the deck
    info            anything else the caller saved, such as {"history_match": 1}, or {}
    checksum        the SHA-256 of the rest, in hex (see checksum). It catches a file
                    changed by accident, by a slip while editing it or damage to it. Anyone can
                    work it out again, so it's no seal against a change made on purpose.

A random source is random.Random.getstate() as {"state", "position", "gauss_next"}: state is
its 624 32-bit words as one string of 4,992 lower-case hex digits, position how far through
them it is, from 0 to 624, and gauss_next the number its next gauss() call returns, or null.

Restoring checks the whole file and raises SavedMatchError, saying what's wrong, rather than
play a match that couldn't have been saved: a key missing or extra, a value of the wrong kind,
a checksum that doesn't match, a random source that would only ever give zeros, or a match
that doesn't add up, such as a busted player with chips. save_match runs the same checks on
what it makes, so it never saves a match that couldn't be restored.
"""
import contextlib
import hashlib
import io
import json
import os
import random
import re
import secrets
import shutil
from typing import IO, Callable
from agent import Agent
from agents import BOTS
from benchmarking import describe_bot, json_path_problem
from blinds import BlindLevel, BlindSchedule
from game import Action, Game
from match import MAX_PLAYERS, MIN_PLAYERS, Match, MatchEvent
from player import Player

SAVE_FORMAT = 1

_KEYS = ("type", "format", "hands_played", "max_hands", "levels", "hands_per_level", "seats",
         "busted", "button", "last_big_blind", "deck_random", "info", "checksum")
_SEAT_KEYS = ("name", "chips", "bot")
_BOT_KEYS = ("name", "agent", "settings", "random")
_LEVEL_KEYS = ("small_blind", "big_blind", "ante", "big_blind_ante")
_RANDOM_KEYS = ("state", "position", "gauss_next")
# random.Random's state: 624 words and a position, in the version Python 3 writes.
_WORDS = 624
_RANDOM_VERSION = 3


class SavedMatchError(ValueError):
    """A saved match that can't be restored, and why: in a format this module doesn't know,
    changed since it was saved, or not a match that could have been played."""


def save_match(match: Match, bots: dict[str, str] | None = None, max_hands: int | None = None,
               info: dict | None = None):
    """The match as a dict json can write, in the format above. Call it between hands.

    bots names the bot in agents.BOTS each seat's agent was built by, by seat name. Those
    seats are rebuilt by name when restored, and the rest have to be passed to restore_match.
    max_hands is kept for running the restored match, and info, which json must be able to
    write, for anything else, such as the match's number in a hand history.

    Raises ValueError for a match part way through a hand or that run has finished, a seat
    that can't be saved as the bot named, random sources that are shared, a bad max_hands or
    info, or anything else restore_match would refuse, such as a seat with no name, and
    describe_bot's TypeError for a bot it can't describe."""
    bots = dict(bots or {})
    if match.hand_in_progress:
        raise ValueError("Can't save a match part way through a hand. Save it between hands.")
    if match.finished:
        raise ValueError("Can't save a match that run has finished: its MatchOver is out, so "
                         "carrying it on would report the end twice. Stop it with run's "
                         "stop_after, or between play_hand calls.")
    agents = match.agents
    unknown = [name for name in bots if name not in agents]
    if unknown:
        raise ValueError(f"bots names {', '.join(unknown)}, who isn't playing in this match.")
    if max_hands is not None and (type(max_hands) is not int or max_hands < 1):
        raise ValueError(f"max_hands must be None or a whole number of at least 1, got "
                         f"{max_hands!r}.")
    if max_hands is not None and match.hands_played > max_hands:
        raise ValueError(f"The match has played {match.hands_played} hands, more than "
                         f"max_hands, {max_hands}.")
    _check_unshared(match.game.rng, agents)
    try:
        info = json.loads(json.dumps(dict(info or {}), allow_nan=False))
    except (TypeError, ValueError) as error:
        raise ValueError(f"info must be something json can write: {error}") from error
    game = match.game
    schedule = game.schedule
    saved = {
        "type": "saved_match", "format": SAVE_FORMAT, "hands_played": match.hands_played,
        "max_hands": max_hands,
        "levels": [{"small_blind": level.small_blind, "big_blind": level.big_blind,
                    "ante": level.ante, "big_blind_ante": level.big_blind_ante}
                   for level in schedule.levels],
        "hands_per_level": schedule.hands_per_level,
        "seats": [{"name": player.name, "chips": player.chips,
                   "bot": _save_bot(player.name, bots[player.name], agents[player.name])
                   if player.name in bots else None}
                  for player in match.players],
        "busted": [player.name for player in match.eliminated],
        "button": game.button.name if game.button is not None else None,
        "last_big_blind": (game.last_big_blind.name if game.last_big_blind is not None
                           else None),
        "deck_random": _save_random(game.rng, "the deck"),
        "info": info,
    }
    saved["checksum"] = checksum(saved)
    try:
        _check(saved)
    except SavedMatchError as error:
        why = str(error).removeprefix(_REFUSED)
        raise ValueError(f"Can't save this match, since restoring it would fail: {why}") \
            from error
    return saved


def restore_match(saved: dict, agents: dict[str, Agent] | None = None,
                  on_action: Callable[[Player, Action, int, Game], None] | None = None,
                  on_event: Callable[[MatchEvent], None] | None = None):
    """A Match carrying on from saved, as save_match made it, ready for its next hand.

    agents is the agent for every seat saved without a bot, by name, and only those. Seats
    saved as bots are rebuilt by name. on_action and on_event are the Match's. To play to the
    saved max_hands, pass saved["max_hands"] to its run.

    Raises SavedMatchError if saved isn't a match save_match could have made, and ValueError
    if agents doesn't have exactly the seats saved without a bot."""
    _check(saved)
    agents = dict(agents or {})
    needed = [seat["name"] for seat in saved["seats"] if seat["bot"] is None]
    missing = [name for name in needed if name not in agents]
    extra = [name for name in agents if name not in needed]
    if missing:
        raise ValueError(f"These seats were saved without an agent, so agents needs one for "
                         f"each: {', '.join(missing)}.")
    if extra:
        raise ValueError(f"agents has {', '.join(extra)}, but only seats saved without a bot "
                         f"take one: {', '.join(needed) or 'none here'}.")
    seats = [(seat["name"], agents[seat["name"]] if seat["bot"] is None
              else BOTS[seat["bot"]["name"]].build(_restore_random(seat["bot"]["random"])))
             for seat in saved["seats"]]
    schedule = _schedule(saved)
    # Every stack starts empty and is given its saved chips.
    match = Match(seats, 0, on_action=on_action, rng=_restore_random(saved["deck_random"]),
                  on_event=on_event, schedule=schedule)
    players = {player.name: player for player in match.players}
    for player, seat in zip(match.players, saved["seats"]):
        player.collect(seat["chips"])
    match.eliminated.extend(players[name] for name in saved["busted"])
    match.hands_played = saved["hands_played"]
    match.game.resume(saved["hands_played"], players.get(saved["button"]),
                      players.get(saved["last_big_blind"]))
    return match


def write_saved_match(saved: dict, file: IO[str]):
    """Writes a saved match to an open text file as indented JSON."""
    file.write(json.dumps(saved, indent=2, allow_nan=False) + "\n")


def read_saved_match(file: IO[str]):
    """Reads a saved match from an open text file, for restore_match, which checks it. Raises
    SavedMatchError if it isn't JSON that can be read: not text in the file's encoding,
    nested too deeply, or with a number too long to read."""
    try:
        return json.load(file)
    except (ValueError, RecursionError) as error:
        raise SavedMatchError(f"Can't restore this match: it isn't JSON that can be read "
                              f"({type(error).__name__}: {error}).") from error


def save_path_problem(path: str):
    """Why write_saved_match_file couldn't save to path, or None if it can: any reason
    benchmarking.json_path_problem gives, or a folder that can't take a new file, which the
    save is written to first. Ask before playing, so a bad path doesn't lose the match."""
    problem = json_path_problem(path)
    if problem:
        return problem
    folder = os.path.dirname(_target(path))
    if not os.access(folder, os.W_OK | os.X_OK):
        return f"{folder} can't take a new file, which saving writes first"
    return None


def write_saved_match_file(saved: dict, path: str):
    """Writes a saved match to the file at path, as write_saved_match does, all at once: to a
    new file in the same folder, which then takes path's place. So if anything goes wrong,
    whatever was at path is left as it was, such as the save a match was resumed from. The
    new file is flushed to disk before it takes path's place. A file already at path keeps
    its permissions, a new one gets the usual ones for a new file (0o666 less the umask), and
    a link is written through, to the file it leads to."""
    text = io.StringIO()
    write_saved_match(saved, text)
    target = _target(path)
    handle, temporary = _new_file(os.path.dirname(target))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
            file.write(text.getvalue())
            file.flush()
            os.fsync(file.fileno())
        if os.path.exists(target):
            shutil.copymode(target, temporary)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.remove(temporary)
        raise


def _new_file(folder: str):
    """Makes a new, empty file in folder with a name no other file has, and returns it open
    for writing and its path. Like a file open makes, and unlike one from tempfile.mkstemp,
    which only its owner can read, it has 0o666 less the umask. The umask is applied as the
    file is made, rather than read, which would mean changing it for every thread."""
    while True:
        path = os.path.join(folder, f".saved-match-{secrets.token_hex(8)}.tmp")
        try:
            return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666), path
        except FileExistsError:
            continue


def _target(path: str):
    """The file writing to path writes to, through a link, as an absolute path."""
    return os.path.abspath(os.path.realpath(path) if os.path.islink(path) else path)


def checksum(saved: dict):
    """The checksum a saved match should have: the SHA-256 of every key but "checksum", as
    JSON with sorted keys and no spaces, in UTF-8, in hex."""
    rest = {key: value for key, value in saved.items() if key != "checksum"}
    text = json.dumps(rest, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Saving

def _save_bot(name: str, bot: str, agent: Agent):
    if bot not in BOTS:
        raise ValueError(f"{name} can't be saved as the {bot} bot: there's no bot called that "
                         f"in agents.BOTS.")
    rng = getattr(agent, "_rng", None)
    saved_random = _save_random(rng, name) if rng is not None else None
    # Built again from the same random source, the bot must be the same agent, or restoring
    # it by name would play differently.
    if not _same_agent(BOTS[bot].build(_restore_random(saved_random)), agent):
        raise ValueError(f"{name} can't be saved as the {bot} bot: its agent isn't what that "
                         f"bot builds, or has changed as it played. Save it without a bot, and "
                         f"pass it to restore_match.")
    return {"name": bot, **_description(bot), "random": saved_random}


def _description(bot: str):
    """The bot's agent and settings, as describe_bot gives them, as they'd read back from
    JSON, so a tuple is a list."""
    return json.loads(json.dumps(describe_bot(bot)))


def _same_agent(built: Agent, agent: Agent):
    """Whether two agents are of the same class and have the same attributes, random sources
    compared by their state."""
    if type(built) is not type(agent):
        return False
    mine, theirs = vars(built), vars(agent)
    return mine.keys() == theirs.keys() and all(
        _same_value(mine[key], theirs[key]) for key in mine)


def _same_value(a, b):
    if isinstance(a, random.Random) and isinstance(b, random.Random):
        return a.getstate() == b.getstate()
    return a == b


def _check_unshared(deck: random.Random, agents: dict[str, Agent]):
    """Refuses random sources shared by two agents, or an agent and the deck, since each is
    saved and restored as a copy of its own."""
    owners = {id(deck): "the deck"}
    for name, agent in agents.items():
        rng = getattr(agent, "_rng", None)
        if rng is None:
            continue
        if id(rng) in owners:
            raise ValueError(f"{owners[id(rng)]} and {name} share a random source, which "
                             f"restoring would split in two. Give each its own.")
        owners[id(rng)] = name


def _save_random(rng: random.Random, whose: str):
    if type(rng) is not random.Random:
        raise ValueError(f"The random source of {whose} is a {type(rng).__name__}, but only a "
                         f"random.Random can be saved.")
    version, state, gauss_next = rng.getstate()
    return {"state": "".join(f"{word:08x}" for word in state[:_WORDS]),
            "position": state[_WORDS], "gauss_next": gauss_next}


# Restoring

def _restore_random(saved: dict | None):
    rng = random.Random(0)
    if saved is not None:
        words = tuple(int(saved["state"][i:i + 8], 16) for i in range(0, 8 * _WORDS, 8))
        rng.setstate((_RANDOM_VERSION, words + (saved["position"],), saved["gauss_next"]))
    return rng


def _schedule(saved: dict):
    return BlindSchedule(tuple(BlindLevel(**level) for level in saved["levels"]),
                         saved["hands_per_level"])


_REFUSED = "Can't restore this match: "


def _fail(message: str):
    raise SavedMatchError(f"{_REFUSED}{message}.")


def _expect(condition: bool, message: str):
    if not condition:
        _fail(message)


def _is_int(value, least: int = 0):
    # bool is a kind of int in Python, but true isn't a number of chips.
    return type(value) is int and value >= least


def _check_keys(value, keys: tuple[str, ...], what: str):
    _expect(isinstance(value, dict), f"{what} isn't a JSON object")
    missing = [key for key in keys if key not in value]
    extra = [key for key in value if key not in keys]
    _expect(not missing, f"{what} has no {', '.join(missing)}")
    _expect(not extra, f"{what} has {', '.join(map(repr, extra))}, which it shouldn't")


def _check(saved):
    """Raises SavedMatchError unless saved is a match save_match could have made."""
    _expect(isinstance(saved, dict), "it isn't a JSON object")
    version = saved.get("format")
    _expect(type(version) is int and version == SAVE_FORMAT,
            f"it's in format {version!r}, but only format {SAVE_FORMAT} can be restored")
    _check_keys(saved, _KEYS, "it")
    _expect(saved["type"] == "saved_match", f"its type is {saved['type']!r}, not 'saved_match'")
    try:
        expected = checksum(saved)
    except (TypeError, ValueError):
        _fail("it holds something JSON can't, such as NaN")
    _expect(saved["checksum"] == expected,
            "its checksum doesn't match, so it has been changed since it was saved")
    hands, max_hands = saved["hands_played"], saved["max_hands"]
    _expect(_is_int(hands), f"hands_played is {hands!r}, not a whole number")
    _expect(max_hands is None or _is_int(max_hands, 1) and max_hands >= hands,
            f"max_hands is {max_hands!r}, not null or a whole number of at least hands_played")
    _check_schedule(saved)
    seats = saved["seats"]
    _expect(isinstance(seats, list) and MIN_PLAYERS <= len(seats) <= MAX_PLAYERS,
            f"seats isn't a list of {MIN_PLAYERS} to {MAX_PLAYERS} players")
    for number, seat in enumerate(seats, start=1):
        _check_seat(seat, f"seat {number}")
    names = [seat["name"] for seat in seats]
    _expect(len(set(names)) == len(names), "two seats have the same name")
    busted = saved["busted"]
    _expect(isinstance(busted, list) and all(name in names for name in busted)
            and len(set(busted)) == len(busted),
            f"busted is {busted!r}, not a list of different players in the match")
    broke = [seat["name"] for seat in seats if seat["chips"] == 0]
    _expect(sorted(broke) == sorted(busted),
            f"the players with no chips, {broke}, aren't the ones busted, {busted}")
    _expect(len(busted) < len(seats), "everyone is busted")
    for key in ("button", "last_big_blind"):
        if hands:
            _expect(saved[key] in names, f"{key} is {saved[key]!r}, not a player in the match")
        else:
            _expect(saved[key] is None, f"{key} is {saved[key]!r} before the first hand")
    _check_random(saved["deck_random"], "deck_random")
    _expect(isinstance(saved["info"], dict), "info isn't a JSON object")


def _check_schedule(saved: dict):
    levels = saved["levels"]
    _expect(isinstance(levels, list) and levels, "levels isn't a list of levels")
    for number, level in enumerate(levels, start=1):
        _check_keys(level, _LEVEL_KEYS, f"level {number}")
        _expect(all(type(level[key]) is int for key in _LEVEL_KEYS[:3])
                and type(level["big_blind_ante"]) is bool,
                f"level {number} isn't whole numbers of chips and true or false")
    hands_per_level = saved["hands_per_level"]
    _expect(hands_per_level is None or type(hands_per_level) is int,
            f"hands_per_level is {hands_per_level!r}, not null or a whole number")
    try:
        _schedule(saved)
    except ValueError as error:
        _fail(f"its blind schedule can't be played: {error}")


def _check_seat(seat, where: str):
    _check_keys(seat, _SEAT_KEYS, where)
    name, chips, bot = seat["name"], seat["chips"], seat["bot"]
    _expect(isinstance(name, str) and name, f"{where}'s name is {name!r}, not some text")
    _expect(_is_int(chips), f"{name} has {chips!r} chips, not a whole number")
    if bot is None:
        return
    _check_keys(bot, _BOT_KEYS, f"{name}'s bot")
    _expect(isinstance(bot["name"], str) and bot["name"] in BOTS,
            f"{name}'s bot is {bot['name']!r}, which isn't in agents.BOTS")
    try:
        now = _description(bot["name"])
    except TypeError as error:
        _fail(f"{name}'s bot, {bot['name']}, can't be described any more: {error}")
    _expect({"agent": bot["agent"], "settings": bot["settings"]} == now,
            f"{name}'s bot, {bot['name']}, was saved as {bot['agent']} with "
            f"{bot['settings']}, but is now {now['agent']} with {now['settings']}, so it "
            f"would play differently")
    if bot["random"] is not None:
        _check_random(bot["random"], f"{name}'s random source")


def _check_random(saved, what: str):
    _check_keys(saved, _RANDOM_KEYS, what)
    state, position, gauss_next = saved["state"], saved["position"], saved["gauss_next"]
    _expect(isinstance(state, str) and re.fullmatch(f"[0-9a-f]{{{8 * _WORDS}}}", state),
            f"{what}'s state isn't {8 * _WORDS} hex digits")
    # Only the top bit of the first word is part of the generator's state. With that and every
    # other word zero, it only ever gives zeros, which can leave equity sampling for ever.
    _expect(int(state[0], 16) >= 8 or state[8:].strip("0"),
            f"{what}'s state is all zeros, so it would only ever give zeros")
    _expect(_is_int(position) and position <= _WORDS,
            f"{what}'s position is {position!r}, not 0 to {_WORDS}")
    _expect(gauss_next is None or type(gauss_next) is float,
            f"{what}'s gauss_next is {gauss_next!r}, not null or a number")
