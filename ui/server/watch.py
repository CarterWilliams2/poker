import json
import random
from typing import Callable, Literal
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from server.cards import card_text
from server.engine import (AGENTS, MAX_PLAYERS, MIN_PLAYERS, Match, PotAwarded, Showdown, TableView,
                           best_five, chen_score, evaluate, hand_name)

# How many cards are on the board once each street has been dealt.
BOARD_SIZES = {"flop": 3, "turn": 4, "river": 5}

# The most chips a player can start with, and the biggest blind. The web app reads every number
# as a JavaScript one, which only holds whole numbers exactly up to 2 ** 53, so every chip at a
# full table has to add up to less than that. The web app's setup form has the same limit.
MOST_CHIPS = 1_000_000_000

class TableSettings(BaseModel):
    """What every start message can choose, watching or playing. ui/PROTOCOL.md describes each
    field."""
    # Strict so that "100" isn't taken for 100, and a misspelled field is an error, not ignored.
    model_config = ConfigDict(strict=True, extra="forbid")

    type: Literal["start"]
    chips: int = Field(default=100, ge=1, le=MOST_CHIPS)
    small_blind: int = Field(default=1, ge=1, le=MOST_CHIPS)
    big_blind: int = Field(default=2, ge=1, le=MOST_CHIPS)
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

def bot_seats(bots: list[str], rng: random.Random, numbers: list[int] | None = None):
    """A named seat for each bot, numbered by the seat it sits in, like "Tuned 1". That's from 1 up
    unless numbers gives each bot's. Each bot gets its own random source from rng, in the order of
    bots, the way simulate.py seeds them."""
    numbers = range(1, len(bots) + 1) if numbers is None else numbers
    return [(f"{bot.capitalize()} {number}", AGENTS[bot](random.Random(rng.random())))
            for number, bot in zip(numbers, bots)]

def card_texts(cards):
    return [card_text(card) for card in cards]

class LookingFirst:
    """Plays agent's moves, calling look before each one. The engine tells an agent how each hand
    went only if it has a hand_over method, so this has one exactly when agent does, and passes
    it straight on. A bot that learns from its hands plays the same here as in simulate.py."""

    def __init__(self, agent, look: Callable[[], None]):
        self._agent = agent
        self._look = look
        if hasattr(agent, "hand_over"):
            self.hand_over = agent.hand_over

    def __call__(self, view):
        self._look()
        return self._agent(view)

class MatchReporter:
    """Plays a match between bots and reports it to send, one JSON message per thing that happens.

    The engine plays a whole hand at once, so this takes a look at the game whenever a bot is about
    to decide, and again when the hand ends, and reports what has happened since the last look.
    _table is the table as of the last message. It can't simply be read from the game, because the
    game may have moved on: a call that ends a betting round is only seen once the next street has
    cleared the bets, and the last action of a hand only once the winners have been paid. How the
    hand ended, who showed down and what each pot paid, comes from the engine's events, which it
    sends before play_hand returns.

    With a viewer, it reports the match as the player of that name sees it: everyone else's cards
    stay face down until a showdown, their own stay face up to the end of the hand even if they
    fold, and the match ends when the viewer runs out of chips. Without one, it shows every player's
    cards, for watching.
    """

    def __init__(self, settings: TableSettings, seats: list, seed: int, deck_rng: random.Random,
                 send: Callable[[str], None], max_hands: int | None = None,
                 viewer: str | None = None):
        self._max_hands = max_hands
        self._seed = seed
        self._send = send
        self._match = Match([(name, self._looking_first(agent)) for name, agent in seats],
                            settings.chips, settings.small_blind, settings.big_blind, rng=deck_rng,
                            on_event=self._hear)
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
        # The hand's Showdown, if it had one, and its PotAwardeds in the order they came.
        self._showdown = None
        self._pots = []

    def _hear(self, event):
        # Every other event is either reported from the game itself or holds cards that may be
        # hidden, so only these two are kept.
        if isinstance(event, Showdown):
            self._showdown = event
        elif isinstance(event, PotAwarded):
            self._pots.append(event)

    def _looking_first(self, agent):
        return LookingFirst(agent, self._look)

    def play(self):
        self._report("match_start", seed=self._seed)
        match = self._match
        while not (match.is_over() or match.hands_played == self._max_hands
                   or self._viewer in match.eliminated):
            match.play_hand()
            self._finish_hand()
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
        self._report_actions()
        self._report_streets()

    def _report_actions(self):
        game = self._match.game
        if not self._hand_started:
            self._start_hand()
        for player, _, action, amount in game.history[self._actions_reported:]:
            self._report_action(player, action.value, amount)
            self._actions_reported += 1

    def _report_streets(self):
        board = card_texts(self._match.game.community_cards)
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
        # Only the viewer's own cards are ever scored, so the score gives nothing else away.
        score = {} if self._viewer is None else {"chen_score": chen_score(self._viewer.hand)}
        self._report("hand_start", **score)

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
            seat["folded"] = True
            # The engine clears a player's cards when they fold. The viewer still knows their own,
            # so those stay as they were dealt until the next hand's are.
            if player is not self._viewer:
                seat["cards"] = []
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

    def _finish_hand(self):
        # The betting is over once the last action is in, so a bet nobody called goes back before
        # any streets dealt after it, the way a dealer would hand it back.
        self._report_actions()
        self._report_returned(self._pots[-1])
        self._report_streets()
        self._clear_bets()
        if self._showdown is not None:
            self._report_showdown(self._showdown, self._match.game.community_cards)
        for pot in self._pots:
            if not pot.is_uncalled_bet:
                self._report_pot(pot)
        self._report_busts()
        self._stacks = {player.name: player.chips for player in self._match.players}
        self._hand_started = False
        self._actions_reported = 0
        self._showdown = None
        self._pots = []

    def _report_returned(self, last_pot: PotAwarded):
        # Only the last pot can hold chips nobody called, and they're its one winner's own bet, so
        # they come out of what's still in front of them.
        if last_pot.uncalled == 0:
            return
        seat = self._seats[last_pot.winners[0]]
        seat["chips"] += last_pot.uncalled
        seat["bet"] -= last_pot.uncalled
        self._table["pot"] -= last_pot.uncalled
        self._report("returned", name=seat["name"], amount=last_pot.uncalled)

    def _report_showdown(self, showdown: Showdown, board: list):
        self._table["street"] = "showdown"
        hands = []
        for shown in showdown.hands:
            # Hole cards first, so that when they play as well as a board card would, best_five
            # picks the player's own.
            seven_cards = [*shown.cards, *board]
            hands.append({"name": shown.name, "cards": card_texts(shown.cards),
                          "hand": hand_name(evaluate(seven_cards)),
                          "best": card_texts(best_five(seven_cards))})
            # Turns over the cards of everyone still in. When watching, they were face up already.
            self._seats[shown.name]["cards"] = card_texts(shown.cards)
        self._report("showdown", hands=hands)

    def _report_pot(self, pot: PotAwarded):
        # Chips nobody called went back before the showdown, so they aren't part of what was won.
        # They're always the first winner's, as the only one.
        shares = [pot.shares[0] - pot.uncalled, *pot.shares[1:]]
        for winner, share in zip(pot.winners, shares):
            self._seats[winner]["chips"] += share
        amount = pot.amount - pot.uncalled
        self._table["pot"] -= amount
        self._report("pot", amount=amount, winners=list(pot.winners), shares=shares)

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
