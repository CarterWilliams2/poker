import random
from dataclasses import dataclass
from enum import Enum
from typing import Callable
from player import Player
from card import Card
from deck import Deck
from hand_evaluator import evaluate

class Street(Enum):
    PREFLOP = "preflop"
    FLOP = "flop"
    TURN = "turn"
    RIVER = "river"
    SHOWDOWN = "showdown"

class Action(Enum):
    FOLD = "fold"
    CHECK = "check"
    CALL = "call"
    RAISE = "raise"

@dataclass(frozen=True)
class Payout:
    """One pot paid out at the end of a hand, with more detail than the (amount, winners) pairs
    play_hand returns.

    eligible is everyone still in the hand who put in enough to win this pot, and winners is
    the ones who did. Both run from the first player left of the button, and when the pot splits
    unevenly, the first winner gets the odd chips.

    uncalled is how many of the pot's chips are its winner's own bet that nobody else matched,
    which go back to them rather than being won: whatever the top bettor put in above everyone
    else's total for the hand, folded players included. Only the last pot can have any. It can
    also hold chips the bettor won, so is_uncalled_bet is False there.

    A pot with only one eligible player isn't necessarily uncalled. If a player matched the bet
    and then folded, their chips were won. Use is_uncalled_bet, not len(eligible), to tell a
    returned bet from a won pot.
    """
    amount: int
    eligible: tuple[Player, ...]
    winners: tuple[Player, ...]
    uncalled: int

    @property
    def is_uncalled_bet(self):
        """Whether the whole pot is a bet coming back to its owner, with nothing won."""
        return self.uncalled == self.amount

# Events. A Game or Match given an on_event callable calls it with one of these each time
# something happens, in the order it happens. They carry everything, every player's hole cards
# included, so a consumer showing them to a player must hide what that player shouldn't see:
# nothing here filters them. Players are named rather than passed as Player objects, so an event
# stays as it was when it happened. Without on_event, none of them are made.

@dataclass(frozen=True)
class SeatStart:
    """One player dealt into a hand, with their stack before the blinds and their hole cards."""
    name: str
    chips: int
    cards: tuple[Card, ...]

@dataclass(frozen=True)
class HandStarted:
    """The cards are dealt, and the blinds are about to be reported by BlindsPosted. hand counts
    from 1. seats is everyone dealt in, starting from the button. With two players, the button
    is also the small blind."""
    hand: int
    button: str
    small_blind: str
    big_blind: str
    seats: tuple[SeatStart, ...]

@dataclass(frozen=True)
class BlindsPosted:
    """The chips each blind put in, which are less than the blind when a player is short."""
    small_blind: str
    small_amount: int
    big_blind: str
    big_amount: int

@dataclass(frozen=True)
class ActionTaken:
    """A player decided, as in Game.history. amount is the player's total bet this round after a
    call or raise, and 0 for a check or fold."""
    name: str
    street: Street
    action: Action
    amount: int

@dataclass(frozen=True)
class StreetDealt:
    """A betting round ended and the next street was dealt, clearing the bets into the pot.
    cards are the new ones and board is every card dealt so far. Once all but one of the players
    are all-in, the streets left come one after another with no actions between them."""
    street: Street
    cards: tuple[Card, ...]
    board: tuple[Card, ...]

@dataclass(frozen=True)
class ShownHand:
    name: str
    cards: tuple[Card, ...]

@dataclass(frozen=True)
class Showdown:
    """Two or more players were still in after the river. hands is each of them, starting from
    the button. There's no showdown when everyone else folded."""
    hands: tuple[ShownHand, ...]

@dataclass(frozen=True)
class PotAwarded:
    """One pot paid out, with the same details as the Payout in Game.payouts, by name. shares
    is the chips each winner got, in the same order as winners, so the first winner's share
    includes any odd chips."""
    amount: int
    eligible: tuple[str, ...]
    winners: tuple[str, ...]
    uncalled: int
    shares: tuple[int, ...]

    @property
    def is_uncalled_bet(self):
        """Whether the whole pot is a bet coming back to its owner, with nothing won."""
        return self.uncalled == self.amount

GameEvent = HandStarted | BlindsPosted | ActionTaken | StreetDealt | Showdown | PotAwarded

class Game:
    def __init__(self, players: list[Player], small_blind: int, big_blind: int,
                 get_action: Callable[[Player, "Game"], tuple[Action, int]],
                 rng: random.Random | None = None,
                 on_event: Callable[[GameEvent], None] | None = None):
        """on_event, if given, is called with each event of every hand as it happens: HandStarted,
        BlindsPosted, then ActionTaken and StreetDealt as the betting goes, Showdown if two or
        more players are still in at the end, and a PotAwarded for each pot. It gets only the
        event, never the game, so it can't change how the hand goes. If it raises, the hand
        stops there, half finished, so don't keep using the game. Events hold every player's hole cards, so hide what a player shouldn't
        see before showing them one."""
        self._players = players
        # Shuffles the deck. Pass a seeded one for repeatable deals.
        self._deck = Deck(rng)
        self._community_cards = []
        self._small_blind = small_blind
        self._big_blind = big_blind
        self._get_action = get_action
        self._dealer_index = -1
        self._seated: list[Player] = []
        self._street = Street.PREFLOP
        self._pot = 0
        self._current_bet = 0
        self._min_raise = big_blind
        # The bet each player faced after their last action this round. A raise only reopens
        # betting for a player once the bet has gone up by at least a full raise since then.
        self._bet_after_acting: dict[Player, int] = {}
        # Every decision made this hand, in order, as (player, street, action, amount). The amount
        # is the player's total bet this round after a call or raise, and 0 for a check or fold.
        self._history: list[tuple[Player, Street, Action, int]] = []
        self._payouts: list[Payout] = []
        self._on_event = on_event
        self._hands_started = 0

    @property
    def community_cards(self):
        return list(self._community_cards)

    @property
    def pot(self):
        return self._pot

    @property
    def current_bet(self):
        return self._current_bet

    @property
    def min_raise(self):
        return self._min_raise

    @property
    def street(self):
        return self._street

    @property
    def small_blind(self):
        return self._small_blind

    @property
    def big_blind(self):
        return self._big_blind

    @property
    def seated(self):
        """Players dealt into this hand, starting from the button."""
        return list(self._seated)

    @property
    def history(self):
        return list(self._history)

    @property
    def payouts(self):
        """The pots the hand paid out, as Payouts in the same order as play_hand returned them.
        Empty until the hand ends, and kept until the next one starts."""
        return list(self._payouts)

    def get_player_count(self):
        return len(self._players)

    def is_over(self):
        return len([p for p in self._players if p.chips > 0]) < 2

    def play_hand(self):
        self.start_hand()
        self._run_betting_round(self._preflop_first_index())
        for street, deal in [(Street.FLOP, self.flop), (Street.TURN, self.turn), (Street.RIVER, self.river)]:
            if self._count_in_hand() < 2:
                break
            self._street = street
            deal()
            if self._on_event is not None:
                new = 3 if street == Street.FLOP else 1
                self._on_event(StreetDealt(street, tuple(self._community_cards[-new:]),
                                           tuple(self._community_cards)))
            self._start_betting_street()
            self._run_betting_round(1 % len(self._seated))
        self._street = Street.SHOWDOWN
        return self._award_pot()

    def start_hand(self):
        self._move_button()
        rotated = self._players[self._dealer_index:] + self._players[:self._dealer_index]
        self._seated = [p for p in rotated if p.chips > 0]
        self._deck.reset_cards()
        self._deck.shuffle_deck()
        self._community_cards = []
        self._pot = 0
        self._street = Street.PREFLOP
        self._history = []
        self._payouts = []
        for player in self._players:
            player.start_new_hand()
        self._post_blinds()
        self.deal_to_all_players()
        self._hands_started += 1
        if self._on_event is not None:
            self._report_hand_start()

    def _report_hand_start(self):
        small = self._seated[self._small_blind_index()]
        big = self._seated[self._small_blind_index() + 1]
        # Only the blinds have put chips in, so a stack before them is chips plus what went in.
        seats = tuple(SeatStart(p.name, p.chips + p.committed_this_hand, tuple(p.hand))
                      for p in self._seated)
        self._on_event(HandStarted(self._hands_started, self._seated[0].name, small.name,
                                   big.name, seats))
        self._on_event(BlindsPosted(small.name, small.committed_this_hand, big.name,
                                    big.committed_this_hand))

    def _move_button(self):
        count = len(self._players)
        for step in range(1, count + 1):
            index = (self._dealer_index + step) % count
            if self._players[index].chips > 0:
                self._dealer_index = index
                return

    def _small_blind_index(self):
        return 0 if len(self._seated) == 2 else 1

    def _preflop_first_index(self):
        return (self._small_blind_index() + 2) % len(self._seated)

    def _post_blinds(self):
        small_blind_index = self._small_blind_index()
        self._pot += self._seated[small_blind_index].post_blind(self._small_blind)
        self._pot += self._seated[small_blind_index + 1].post_blind(self._big_blind)
        self._current_bet = self._big_blind
        self._min_raise = self._big_blind

    def _start_betting_street(self):
        self._current_bet = 0
        self._min_raise = self._big_blind
        for player in self._seated:
            player.start_new_round()

    def _can_act(self, player: Player):
        return not player.folded and player.chips > 0

    def _count_in_hand(self):
        return len([p for p in self._seated if not p.folded])

    def _run_betting_round(self, first_index: int):
        count = len(self._seated)
        order = [self._seated[(first_index + i) % count] for i in range(count)]
        to_act = [p for p in order if self._can_act(p)]
        self._bet_after_acting = {}
        while to_act and self._count_in_hand() > 1:
            player = to_act.pop(0)
            others_can_act = any(self._can_act(p) for p in self._seated if p is not player)
            if not others_can_act and player.committed_this_round >= self._current_bet:
                break
            if self._apply_action(player):
                position = order.index(player)
                after = order[position + 1:] + order[:position]
                to_act = [p for p in after if self._can_act(p)]

    def is_legal(self, player: Player, action: Action, amount: int):
        if action == Action.CHECK:
            return player.committed_this_round == self._current_bet
        if action == Action.RAISE:
            # Once everyone else is all-in or folded, nobody could call a raise.
            if not any(self._can_act(p) for p in self._seated if p is not player):
                return False
            bet_after_acting = self._bet_after_acting.get(player)
            if bet_after_acting is not None and self._current_bet - bet_after_acting < self._min_raise:
                return False
            all_in_total = player.committed_this_round + player.chips
            if amount > all_in_total or amount <= self._current_bet:
                return False
            return amount >= self._current_bet + self._min_raise or amount == all_in_total
        return True

    def _apply_action(self, player: Player):
        action, amount = self._get_action(player, self)
        while not self.is_legal(player, action, amount):
            action, amount = self._get_action(player, self)

        raised = False
        if action == Action.FOLD:
            player.fold()
        elif action == Action.CALL:
            self._pot += player.call(self._current_bet)
        elif action == Action.RAISE:
            self._min_raise = max(self._min_raise, amount - self._current_bet)
            self._current_bet = amount
            self._pot += player.raise_to(amount)
            raised = True
        self._bet_after_acting[player] = self._current_bet
        total = player.committed_this_round if action in (Action.CALL, Action.RAISE) else 0
        self._history.append((player, self._street, action, total))
        if self._on_event is not None:
            self._on_event(ActionTaken(player.name, self._street, action, total))
        return raised

    def _build_pots(self, in_hand: list[Player]):
        pots = []
        previous = 0
        for level in sorted({p.committed_this_hand for p in in_hand}):
            amount = sum(min(p.committed_this_hand, level) - min(p.committed_this_hand, previous)
                         for p in self._seated)
            eligible = [p for p in in_hand if p.committed_this_hand >= level]
            if amount > 0:
                pots.append((amount, eligible))
            previous = level
        # Chips folded players put in above every remaining player's total go to the last pot.
        leftover = self._pot - sum(amount for amount, _ in pots)
        last_amount, last_eligible = pots[-1]
        pots[-1] = (last_amount + leftover, last_eligible)
        return pots

    def _award_pot(self):
        left_of_button = self._seated[1:] + self._seated[:1]
        in_hand = [p for p in left_of_button if not p.folded]
        scores = {}
        if len(in_hand) > 1:
            scores = {p: evaluate(p.hand + self._community_cards) for p in in_hand}
            if self._on_event is not None:
                self._on_event(Showdown(tuple(ShownHand(p.name, tuple(p.hand))
                                              for p in self._seated if not p.folded)))

        results = []
        pots = self._build_pots(in_hand)
        uncalled = self._uncalled_bet(in_hand)
        for index, (amount, eligible) in enumerate(pots):
            winners = eligible
            if len(eligible) > 1:
                best = max(scores[p] for p in eligible)
                winners = [p for p in eligible if scores[p] == best]
            share, remainder = divmod(amount, len(winners))
            for player in winners:
                player.collect(share)
            winners[0].collect(remainder)
            results.append((amount, winners))
            # The uncalled chips sit at the top of the biggest bet, so in the last pot.
            payout = Payout(amount, tuple(eligible), tuple(winners),
                            uncalled if index == len(pots) - 1 else 0)
            self._payouts.append(payout)
            if self._on_event is not None:
                shares = (share + remainder,) + (share,) * (len(winners) - 1)
                self._on_event(PotAwarded(amount, tuple(p.name for p in eligible),
                                          tuple(p.name for p in winners), payout.uncalled, shares))
        self._pot = 0
        return results

    def _uncalled_bet(self, in_hand: list[Player]):
        """How far the biggest bet still in the hand went past what anyone else put in."""
        top = max(in_hand, key=lambda p: p.committed_this_hand)
        others = max(p.committed_this_hand for p in self._seated if p is not top)
        return max(0, top.committed_this_hand - others)

    def shuffle_deck(self):
        self._deck.shuffle_deck()

    def _deal(self, player: Player):
        card = self._deck.get_a_card()
        player.add_card_to_hand(card)

    def deal_to_all_players(self):
        for _ in range(2):
            for player in self._seated:
                self._deal(player)

    def _burn_and_deal(self, count: int):
        self._deck.discard()
        for _ in range(count):
            card = self._deck.get_a_card()
            self._community_cards.append(card)

    def flop(self):
        self._burn_and_deal(3)

    def turn(self):
        self._burn_and_deal(1)

    def river(self):
        self._burn_and_deal(1)
