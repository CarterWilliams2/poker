import operator
import random
from dataclasses import dataclass
from typing import Callable
from agent import Agent
from blinds import BlindSchedule
from game import Game, Action, GameEvent
from player import Player
from table_view import HandResult, TableView

MIN_PLAYERS = 2
MAX_PLAYERS = 8

class IllegalActionError(Exception):
    """An agent returned an action the rules don't allow. The game would otherwise ask it forever."""

@dataclass(frozen=True)
class PlayerBusted:
    """An event: a player ran out of chips and finished in place, where 1 is the winner. It comes
    after the hand's last PotAwarded, and when several bust in one hand, worst place first."""
    name: str
    place: int

@dataclass(frozen=True)
class Standing:
    name: str
    chips: int

@dataclass(frozen=True)
class MatchOver:
    """An event: Match.run finished, because one player has all the chips or max_hands ran
    out. standings is everyone from first to last, as Match.standings gives them."""
    hands_played: int
    standings: tuple[Standing, ...]

MatchEvent = GameEvent | PlayerBusted | MatchOver

def starting_stack(chips: int, *, allow_empty: bool = False) -> int:
    """Whole chips only. Restoring a saved match starts with empty stacks."""
    if isinstance(chips, bool):
        raise TypeError("starting_chips must be an integer, not a boolean.")
    chips = operator.index(chips)
    minimum = 0 if allow_empty else 1
    if chips < minimum:
        raise ValueError(f"starting_chips must be at least {minimum}, got {chips}.")
    return chips


class Match:
    """Seats 2 to 8 agents at one table and plays hands until one player has all the chips.

    Every seat is driven by an agent, so the same match works for random bots now and AI
    agents later. on_action is called after each decision with (player, action, amount, game).
    rng shuffles the deck; pass a seeded one for repeatable deals.

    The blinds are small_blind and big_blind for every hand, with no ante, unless a schedule
    is given instead (see blinds), which raises the blinds and antes as the hands go by. With a
    schedule, small_blind and big_blind can be left out, or must be its first level's.

    on_event, if given, is called with every event as it happens: the game's events for each
    hand (see Game), then a PlayerBusted for each player who ran out, and a MatchOver when run
    finishes. Events carry every player's hole cards, folded players' included, so whatever
    shows them to a player must hide the cards that player shouldn't see. If on_event raises,
    the match stops there, part way through updating its state, so don't keep using it.

    saved_match saves a match between hands and restores it to play on exactly as it would have.
    """

    def __init__(self, seats: list[tuple[str, Agent]], starting_chips: int,
                 small_blind: int | None = None, big_blind: int | None = None,
                 on_action: Callable[[Player, Action, int, Game], None] | None = None,
                 rng: random.Random | None = None,
                 on_event: Callable[[MatchEvent], None] | None = None,
                 schedule: BlindSchedule | None = None):
        if not MIN_PLAYERS <= len(seats) <= MAX_PLAYERS:
            raise ValueError(f"A match needs {MIN_PLAYERS} to {MAX_PLAYERS} players, got {len(seats)}.")
        names = [name for name, _ in seats]
        if len(set(names)) != len(names):
            raise ValueError("Every player needs a different name.")
        starting_chips = starting_stack(starting_chips, allow_empty=True)
        self.players = [Player(name, starting_chips) for name in names]
        self._agents = {player: agent for player, (_, agent) in zip(self.players, seats)}
        self._on_action = on_action
        self._on_event = on_event
        self.game = Game(self.players, small_blind, big_blind, self._decide, rng, on_event,
                         schedule)
        self.hands_played = 0
        # Busted players, in the order they ran out of chips.
        self.eliminated: list[Player] = []
        self._in_hand = False
        self._finished = False

    @property
    def agents(self):
        """Each player's agent, by name in seat order."""
        return {player.name: agent for player, agent in self._agents.items()}

    @property
    def hand_in_progress(self):
        """Whether play_hand is part way through a hand. It stays True after a hand that
        stopped with an error, since the match can't carry on from part way through."""
        return self._in_hand

    @property
    def finished(self):
        """Whether run has played the match to its end, and reported a MatchOver to on_event.
        A match run stopped with stop_after, or that's played with play_hand, isn't finished."""
        return self._finished

    def _decide(self, player: Player, game: Game):
        action, amount = self._agents[player](TableView.for_player(player, game))
        if not game.is_legal(player, action, amount):
            raise IllegalActionError(f"{player.name} tried to {action.value} {amount}.")
        if self._on_action:
            self._on_action(player, action, amount, game)
        return action, amount

    def is_over(self):
        return self.game.is_over()

    def play_hand(self):
        """Plays one hand and returns the pots as (amount, winners) pairs. game.payouts has the
        same pots with more detail, such as who could win each one. Afterwards, every agent
        dealt in that has a hand_over method is told how the hand went."""
        self._in_hand = True
        chips_before = {player: player.chips for player in self.players}
        results = self.game.play_hand()
        self.hands_played += 1
        for player in self.game.seated:
            hand_over = getattr(self._agents[player], "hand_over", None)
            if hand_over:
                hand_over(HandResult.for_player(player, self.game, results, chips_before))
        busted = [p for p in self.players if p.chips == 0 and p not in self.eliminated]
        # Whoever started the hand with more chips places higher, so goes out later. With a big
        # blind ante, it's whoever had more after the ante went in, as Poker TDA Rule 22 has it.
        bba = self.game.stakes.big_blind_ante
        busted.sort(key=lambda p: p.committed_this_hand - (p.ante_this_hand if bba else 0))
        self.eliminated.extend(busted)
        if self._on_event is not None:
            for player in busted:
                place = len(self.players) - self.eliminated.index(player)
                self._on_event(PlayerBusted(player.name, place))
        self._in_hand = False
        return results

    def run(self, max_hands: int | None = None,
            on_hand: Callable[[int, list[tuple[int, list[Player]]]], None] | None = None,
            stop_after: int | None = None):
        """Plays until one player is left or max_hands is reached, and returns the standings.

        stop_after, if given, stops sooner, once that many hands in all have been played,
        without a MatchOver, since the match isn't over. Stopped that way, or between
        play_hand calls, a match can be saved and carried on later (see saved_match)."""
        while not self.is_over() and (max_hands is None or self.hands_played < max_hands):
            if stop_after is not None and self.hands_played >= stop_after:
                return self.standings()
            results = self.play_hand()
            if on_hand:
                on_hand(self.hands_played, results)
        self._finished = True
        standings = self.standings()
        if self._on_event is not None:
            self._on_event(MatchOver(self.hands_played,
                                     tuple(Standing(p.name, p.chips) for p in standings)))
        return standings

    def standings(self):
        """Players still in, from most chips to fewest, then busted players, last out first."""
        alive = [p for p in self.players if p.chips > 0]
        alive.sort(key=lambda p: p.chips, reverse=True)
        return alive + self.eliminated[::-1]
