from dataclasses import dataclass
from card import Card
from game import Game, Action, Street
from player import Player

@dataclass(frozen=True)
class SeatView:
    """What everyone at the table can see about one player. Never their cards."""
    name: str
    chips: int
    committed_this_round: int
    committed_this_hand: int
    folded: bool

    @property
    def all_in(self):
        return not self.folded and self.chips == 0

@dataclass(frozen=True)
class ActionRecord:
    """One decision from this hand. amount is the player's total bet this round after a call
    or raise, and 0 for a check or fold."""
    name: str
    street: Street
    action: Action
    amount: int

@dataclass(frozen=True)
class LegalActions:
    """The moves open to the player whose turn it is. Folding is always allowed."""
    can_check: bool
    # Chips it takes to call, capped at the player's stack. 0 when there's nothing to call.
    to_call: int
    # The smallest and largest totals the player can raise to, or None when raising isn't allowed.
    # Every total in between is legal too.
    min_raise_to: int | None
    max_raise_to: int | None

    @property
    def can_call(self):
        return self.to_call > 0

    @property
    def can_raise(self):
        return self.min_raise_to is not None

@dataclass(frozen=True)
class TableView:
    """Everything one player is allowed to know when it's their turn: their own cards plus the
    public state of the table. Agents get this instead of the game, so they can't see anyone
    else's cards.

    small_blind, big_blind, ante and big_blind_ante are this hand's, at its blind level, which
    counts from 1 and only changes between hands (see blinds). pot holds every chip put in this
    hand, antes included, and committed_this_hand includes the player's ante, but an ante is
    never part of committed_this_round or current_bet.

    winnable is what the player can win this hand if they call, their own chips included:
    every chip in the pots they'd be in, as Game pays them. That's the big blind ante, if any,
    which is dead money in the main pot, and from every player dealt in, folded or not, what
    they've put in up to what the player will have once they've called. It can be less than
    pot plus to_call, as chips a bet goes past what the player can call with come back to the
    bettor or go to a side pot. With nothing to call, it's what the player can win by
    checking. It's None in a view built without it, such as by hand in a test."""
    name: str
    hand: tuple[Card, ...]
    chips: int
    committed_this_round: int
    committed_this_hand: int
    community_cards: tuple[Card, ...]
    street: Street
    pot: int
    current_bet: int
    min_raise: int
    small_blind: int
    big_blind: int
    # Everyone dealt into this hand, starting from the button.
    seats: tuple[SeatView, ...]
    history: tuple[ActionRecord, ...]
    legal: LegalActions
    ante: int = 0
    big_blind_ante: bool = False
    level: int = 1
    winnable: int | None = None

    @property
    def button(self):
        return self.seats[0].name

    @property
    def opponents(self):
        return tuple(seat for seat in self.seats if seat.name != self.name)

    @classmethod
    def for_player(cls, player: Player, game: Game):
        return cls(
            name=player.name,
            hand=tuple(player.hand),
            chips=player.chips,
            committed_this_round=player.committed_this_round,
            committed_this_hand=player.committed_this_hand,
            community_cards=tuple(game.community_cards),
            street=game.street,
            pot=game.pot,
            current_bet=game.current_bet,
            min_raise=game.min_raise,
            small_blind=game.small_blind,
            big_blind=game.big_blind,
            seats=_seat_views(game),
            history=_action_records(game),
            legal=_legal_actions(player, game),
            ante=game.stakes.ante,
            big_blind_ante=game.stakes.big_blind_ante,
            level=game.level,
            winnable=_winnable(player, game),
        )

@dataclass(frozen=True)
class PotResult:
    """One pot paid out at the end of a hand, and who it went to. A bet nobody called comes
    back to its owner as a pot with one winner. When a pot splits unevenly, the first winner
    gets the odd chips."""
    amount: int
    winners: tuple[str, ...]

@dataclass(frozen=True)
class HandResult:
    """What one player learns when a hand ends: everything public about how it went, plus the
    cards shown at a showdown. Agents get this through an optional hand_over method."""
    # The player this result was made for, so an agent that was never asked to act still knows
    # which seat was its own.
    name: str
    community_cards: tuple[Card, ...]
    # Everyone dealt into the hand, starting from the button, with their stacks after the pots
    # were paid.
    seats: tuple[SeatView, ...]
    history: tuple[ActionRecord, ...]
    pots: tuple[PotResult, ...]
    # The cards of every player still in at the showdown, by name. Empty when everyone else
    # folded, since the winner never has to show.
    shown: dict[str, tuple[Card, ...]]
    # How many chips each player dealt in won this hand, less what they put in.
    won: dict[str, int]

    @classmethod
    def for_player(cls, player: Player, game: Game, pots: list[tuple[int, list[Player]]],
                   chips_before: dict[Player, int]):
        """Builds the result from a game whose hand just ended, with pots as Game.play_hand
        returned them and each player's chips before the hand."""
        in_hand = [p for p in game.seated if not p.folded]
        shown = {p.name: tuple(p.hand) for p in in_hand} if len(in_hand) > 1 else {}
        return cls(
            name=player.name,
            community_cards=tuple(game.community_cards),
            seats=_seat_views(game),
            history=_action_records(game),
            pots=tuple(PotResult(amount, tuple(p.name for p in winners))
                       for amount, winners in pots),
            shown=shown,
            won={p.name: p.chips - chips_before[p] for p in game.seated},
        )

def _winnable(player: Player, game: Game):
    """TableView.winnable, by the rules Game._build_pots makes the pots with."""
    # Only a big blind ante is left out of what the others have to match.
    dead = {p: p.ante_this_hand if game.stakes.big_blind_ante else 0 for p in game.seated}
    to_call = min(game.current_bet - player.committed_this_round, player.chips)
    mine = player.committed_this_hand - dead[player] + to_call
    return sum(dead.values()) + mine + sum(min(p.committed_this_hand - dead[p], mine)
                                           for p in game.seated if p is not player)

def _seat_views(game: Game):
    return tuple(SeatView(p.name, p.chips, p.committed_this_round, p.committed_this_hand,
                          p.folded) for p in game.seated)

def _action_records(game: Game):
    return tuple(ActionRecord(p.name, street, action, amount)
                 for p, street, action, amount in game.history)

def _legal_actions(player: Player, game: Game):
    all_in_total = player.committed_this_round + player.chips
    to_call = min(game.current_bet - player.committed_this_round, player.chips)
    min_raise_to = max_raise_to = None
    if game.is_legal(player, Action.RAISE, all_in_total):
        min_raise_to = min(game.current_bet + game.min_raise, all_in_total)
        max_raise_to = all_in_total
    return LegalActions(game.is_legal(player, Action.CHECK, 0), to_call, min_raise_to, max_raise_to)
