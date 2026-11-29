import json
import random
from typing import Callable, Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from server.cards import card_text
from server.engine import AGENTS, MAX_PLAYERS, MIN_PLAYERS, Match, TableView, evaluate, hand_name

# How many cards are on the board once each street has been dealt.
BOARD_SIZES = {"flop": 3, "turn": 4, "river": 5}

class TableSettings(BaseModel):
    """What every start message can choose, watching or playing. ui/PROTOCOL.md describes each
    field."""
    # Strict so that "100" isn't taken for 100, and a misspelled field is an error, not ignored.
    model_config = ConfigDict(strict=True, extra="forbid")

    type: Literal["start"]
    chips: int = Field(default=100, ge=1)
    small_blind: int = Field(default=1, ge=1)
    big_blind: int = Field(default=2, ge=1)
    seed: int | None = None

    @model_validator(mode="after")
    def blinds_in_order(self):
        if self.small_blind > self.big_blind:
            raise ValueError("small_blind can't be more than big_blind")
        return self

def known_bots(bots: list[str]):
    """The bots, if the engine has every one of them. Raises ValueError naming one it hasn't."""
    for bot in bots:
        if bot not in AGENTS:
            raise ValueError(f"there's no bot called {bot!r}, choose from "
                             f"{', '.join(sorted(AGENTS))}")
    return bots

class WatchSettings(TableSettings):
    """The start message for watching, which chooses the match."""
    bots: list[str] = Field(default_factory=lambda: list(AGENTS)[:MAX_PLAYERS],
                            min_length=MIN_PLAYERS, max_length=MAX_PLAYERS)
    max_hands: int = Field(default=1000, ge=1)

    @field_validator("bots")
    @classmethod
    def bots_exist(cls, bots: list[str]):
        return known_bots(bots)

def describe(problem: dict):
    """One thing pydantic found wrong, as the field's name and what's wrong with it."""
    return ": ".join([*map(str, problem["loc"]), problem["msg"].removeprefix("Value error, ")])

def parse(kind: type[BaseModel], text: str):
    """A message from the browser, read as kind. Raises ValueError saying what's wrong with it."""
    try:
        return kind.model_validate_json(text)
    except ValidationError as error:
        raise ValueError("; ".join(map(describe, error.errors()))) from None

def pick_seed(settings: TableSettings):
    """The settings' seed, or a new one when they have none, so that any match can be replayed."""
    return random.randrange(2 ** 32) if settings.seed is None else settings.seed

def bot_seats(bots: list[str], rng: random.Random, first_number: int = 1):
    """A named seat for each bot, numbered from first_number, like "Tuned 1". Each bot gets its own
    random source from rng, the way simulate.py seeds them."""
    return [(f"{bot.capitalize()} {number}", AGENTS[bot](random.Random(rng.random())))
            for number, bot in enumerate(bots, start=first_number)]

def card_texts(cards):
    return [card_text(card) for card in cards]

class MatchReporter:
    """Plays a match between bots and reports it to send, one JSON message per thing that happens.

    The engine plays a whole hand at once, so this takes a look at the game whenever a bot is about
    to decide, and again when the hand ends, and reports what has happened since the last look.
    _table is the table as of the last message. It can't simply be read from the game, because the
    game may have moved on: a call that ends a betting round is only seen once the next street has
    cleared the bets, and the last action of a hand only once the winners have been paid.

    With a viewer, it reports the match as the player of that name sees it: everyone else's cards
    stay face down until a showdown, and the match ends when the viewer runs out of chips. Without
    one, it shows every player's cards, for watching.
    """

    def __init__(self, settings: TableSettings, seats: list, seed: int, deck_rng: random.Random,
                 send: Callable[[str], None], max_hands: int | None = None,
                 viewer: str | None = None):
        self._max_hands = max_hands
        self._seed = seed
        self._send = send
        self._match = Match([(name, self._looking_first(agent)) for name, agent in seats],
                            settings.chips, settings.small_blind, settings.big_blind, rng=deck_rng)
        self._viewer = next((p for p in self._match.players if p.name == viewer), None)
        self._seats = {player.name: {"name": player.name, "chips": player.chips, "bet": 0,
                                     "cards": [], "folded": False, "place": None}
                       for player in self._match.players}
        self._table = {"hand": 0, "street": None, "button": None, "small_blind": None,
                       "big_blind": None, "board": [], "pot": 0,
                       "seats": list(self._seats.values())}
        # What each player had when this hand started. The engine pays the winners before the last
        # look at a hand, but committed_this_hand still says what each player put in.
        self._stacks = {player.name: player.chips for player in self._match.players}
        self._hand_started = False
        self._actions_reported = 0

    def _looking_first(self, agent):
        def decide(view):
            self._look()
            return agent(view)
        return decide

    def play(self):
        self._report("match_start", seed=self._seed)
        match = self._match
        while not (match.is_over() or match.hands_played == self._max_hands
                   or self._viewer in match.eliminated):
            self._finish_hand(match.play_hand())
        self._report("match_over", hands_played=match.hands_played,
                     standings=[{"name": player.name, "chips": player.chips, "place": place}
                                for place, player in enumerate(match.standings(), start=1)])

    def report_turn(self, legal):
        """Tells the viewer it's their turn, and what they can do, from their view's legal."""
        self._report("your_turn", legal={"can_check": legal.can_check, "to_call": legal.to_call,
                                          "min_raise_to": legal.min_raise_to,
                                          "max_raise_to": legal.max_raise_to})

    def _report(self, kind: str, **details):
        self._send(json.dumps({"type": kind, **details, "table": self._table},
                              separators=(",", ":")))

    def _look(self):
        """Reports everything that has happened since the last look. That can't be more than one
        action, because the game asks for each one, but it can be several streets: nobody is
        asked anything once all but one of the players are all-in."""
        game = self._match.game
        if not self._hand_started:
            self._start_hand()
        for player, _, action, amount in game.history[self._actions_reported:]:
            self._report_action(player, action.value, amount)
            self._actions_reported += 1
        board = card_texts(game.community_cards)
        for street, size in BOARD_SIZES.items():
            if len(self._table["board"]) < size <= len(board):
                self._report_street(street, board[:size])

    def _start_hand(self):
        game = self._match.game
        seated = game.seated
        # Nobody has acted yet, so only the blinds have put chips in. Seats go from the button, and
        # the small blind comes before the big blind even when the button is the small blind.
        small_blind, big_blind = [p.name for p in seated if p.committed_this_hand > 0]
        self._table.update(hand=self._table["hand"] + 1, street="preflop", button=seated[0].name,
                           small_blind=small_blind, big_blind=big_blind, board=[])
        hole_cards = self._hole_cards()
        for player in self._match.players:
            self._seats[player.name].update(bet=player.committed_this_hand, folded=False,
                                            cards=hole_cards.get(player.name, []))
        self._update_chips()
        self._hand_started = True
        self._report("hand_start")

    def _hole_cards(self):
        """The cards each player was dealt this hand, by name, as the reporter may show them. The
        viewer sees only their own, through the engine's view from their seat, and everyone else
        dealt in gets None, for cards face down."""
        if self._viewer is None:
            return {player.name: card_texts(player.hand) for player in self._match.game.seated}
        view = TableView.for_player(self._viewer, self._match.game)
        return {**{seat.name: None for seat in view.seats}, view.name: card_texts(view.hand)}

    def _update_chips(self):
        players = self._match.players
        for player in players:
            seat = self._seats[player.name]
            seat["chips"] = self._stacks[player.name] - player.committed_this_hand
        self._table["pot"] = sum(player.committed_this_hand for player in players)

    def _report_action(self, player, action: str, amount: int):
        seat = self._seats[player.name]
        self._update_chips()
        if action == "fold":
            seat.update(folded=True, cards=[])
        elif amount > 0:
            seat["bet"] = amount
        self._report("action", name=player.name, action=action, amount=amount)

    def _clear_bets(self):
        for seat in self._seats.values():
            seat["bet"] = 0

    def _report_street(self, street: str, board: list[str]):
        new_cards = board[len(self._table["board"]):]
        self._clear_bets()
        self._table.update(street=street, board=board)
        self._report("street", street=street, cards=new_cards)

    def _finish_hand(self, results: list):
        self._look()
        game = self._match.game
        in_hand = [player for player in game.seated if not player.folded]
        self._clear_bets()
        if len(in_hand) > 1:
            self._report_showdown(in_hand, game.community_cards)
        for amount, winners in results:
            self._report_pot(amount, winners)
        self._report_busts()
        self._stacks = {player.name: player.chips for player in self._match.players}
        self._hand_started = False
        self._actions_reported = 0

    def _report_showdown(self, in_hand: list, board: list):
        self._table["street"] = "showdown"
        # Turns over the cards of everyone still in. When watching, they were face up already.
        for player in in_hand:
            self._seats[player.name]["cards"] = card_texts(player.hand)
        self._report("showdown", hands=[{"name": player.name, "cards": card_texts(player.hand),
                                         "hand": hand_name(evaluate(player.hand + board))}
                                        for player in in_hand])

    def _report_pot(self, amount: int, winners: list):
        # Pays out the way the engine does, which only reports each pot's total: an even share
        # each, and any odd chips to the first winner.
        share, odd_chips = divmod(amount, len(winners))
        for winner in winners:
            self._seats[winner.name]["chips"] += share
        self._seats[winners[0].name]["chips"] += odd_chips
        self._table["pot"] -= amount
        self._report("pot", amount=amount, winners=[winner.name for winner in winners])

    def _report_busts(self):
        players = self._match.players
        for number_out_before, player in enumerate(self._match.eliminated):
            seat = self._seats[player.name]
            if seat["place"] is None:
                seat["place"] = len(players) - number_out_before
                self._report("busted", name=player.name, place=seat["place"])

def play_match(settings: WatchSettings, send: Callable[[str], None]):
    """Plays the match settings describe, passing each message to send as JSON text, and returns
    when it's over. If send raises, the match stops there. Without a seed it picks one, which the
    first message reports, so any match can be replayed."""
    seed = pick_seed(settings)
    # Seeds the bots and then the deck, the way simulate.py does.
    rng = random.Random(seed)
    seats = bot_seats(settings.bots, rng)
    MatchReporter(settings, seats, seed, random.Random(rng.random()), send,
                  max_hands=settings.max_hands).play()
