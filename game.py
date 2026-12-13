import random
from dataclasses import dataclass
from enum import Enum
from typing import Callable
from blinds import BlindLevel, BlindSchedule, blind_schedule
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

    For a pot that's won, eligible is everyone still in the hand who put in enough to win it,
    and winners is the ones who did. Both run from the first player left of the button, and
    when the pot splits unevenly, the first winner gets the odd chips. A pot with chips coming
    back (see uncalled) is the exception: the player they go back to is its only eligible
    player and its only winner, even if they folded and have no cards to show.

    uncalled is how many of the pot's chips are its winner's own bet that nobody else matched,
    which go back to them rather than being won. Only the last pot can have any, unless each
    player posts an ante. There are two ways to get some:

    - The top bettor still in put in more than anyone else did this hand, folded players
      included. The pot that holds the top of their bet comes back to them with uncalled set to
      the difference. It can also hold chips the bettor won, so is_uncalled_bet is False there.
    - A folded player put in more than anyone still in. An all-in player wins at most what they
      put in from each other player, so nobody left could win the rest: it comes back to the
      folded player in a pot of its own after the others, with them as its only eligible player
      and winner. Without antes, or with a big blind ante, only a small blind folding to a big
      blind all in for less can do this, so there's at most one such pot. With each player
      posting an ante, everyone who folds to players all in for less than the ante gets back
      what they put in over the most any of those put in, each in a pot of their own, from the
      first player left of the button. Then several pots at the end have chips coming back.

    Antes are part of the pots too. Each player's ante counts toward what they put in, like a
    bet, but a big blind ante is dead money and goes into the first pot, the main pot, which
    everyone still in can win (see blinds).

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
    """One player dealt into a hand, with their stack before the antes and blinds, and their
    hole cards."""
    name: str
    chips: int
    cards: tuple[Card, ...]

@dataclass(frozen=True)
class HandStarted:
    """The cards are dealt, and the blinds are about to be reported by BlindsPosted. hand counts
    from 1. seats is everyone dealt in, starting from the button. With two players, the button
    is also the small blind, and once a match is down to two, the last hand's big blind takes
    the button, so nobody posts the big blind twice in a row.

    level is the hand's blind level, counting from 1, and stakes is that level's blinds and
    ante (see blinds). Without a blind schedule, every hand is at level 1. stakes is None only
    in an event built by hand without it."""
    hand: int
    button: str
    small_blind: str
    big_blind: str
    seats: tuple[SeatStart, ...]
    level: int = 1
    stakes: BlindLevel | None = None

@dataclass(frozen=True)
class PostedAnte:
    """The chips one player put in as an ante, which are less than the ante when they're short:
    all they had, or for a big blind ante, all they had left after the blind."""
    name: str
    amount: int

@dataclass(frozen=True)
class BlindsPosted:
    """The chips each blind put in, which are less than the blind when a player is short.

    antes are the antes put in this hand, empty when the level has none. With each player
    posting an ante, it's everyone dealt in from the button, and the antes went in before the
    blinds. With a big blind ante, it's only the big blind's, put in after the blind. Antes
    aren't part of the blind amounts."""
    small_blind: str
    small_amount: int
    big_blind: str
    big_amount: int
    antes: tuple[PostedAnte, ...] = ()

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
    def __init__(self, players: list[Player], small_blind: int | None, big_blind: int | None,
                 get_action: Callable[[Player, "Game"], tuple[Action, int]],
                 rng: random.Random | None = None,
                 on_event: Callable[[GameEvent], None] | None = None,
                 schedule: BlindSchedule | None = None):
        """on_event, if given, is called with each event of every hand as it happens: HandStarted,
        BlindsPosted, then ActionTaken and StreetDealt as the betting goes, Showdown if two or
        more players are still in at the end, and a PotAwarded for each pot. It gets only the
        event, never the game, so it can't change how the hand goes. If it raises, the hand
        stops there, half finished, so don't keep using the game. Events hold every player's
        hole cards, so hide what a player shouldn't see before showing them one.

        schedule, if given, sets the blinds and ante of each hand by its number, counting the
        hands this game starts from 1 (see blinds). small_blind and big_blind can then be None,
        or must be its first level's. Without one, every hand has those blinds and no ante."""
        self._players = players
        # Shuffles the deck. Pass a seeded one for repeatable deals.
        self._deck = Deck(rng)
        self._community_cards = []
        self._schedule = blind_schedule(small_blind, big_blind, schedule)
        # The level of the hand being played, or of the first hand before any is.
        self._level = 1
        self._stakes = self._schedule.stakes(1)
        self._get_action = get_action
        self._dealer_index = -1
        self._seated: list[Player] = []
        self._street = Street.PREFLOP
        self._pot = 0
        self._current_bet = 0
        self._min_raise = self._stakes.big_blind
        # The bet each player faced after their last action this round. A raise only reopens
        # betting for a player once the bet has gone up by at least a full raise since then.
        self._bet_after_acting: dict[Player, int] = {}
        # Every decision made this hand, in order, as (player, street, action, amount). The amount
        # is the player's total bet this round after a call or raise, and 0 for a check or fold.
        self._history: list[tuple[Player, Street, Action, int]] = []
        self._payouts: list[Payout] = []
        self._on_event = on_event
        self._hands_started = 0
        # Who posted the big blind last hand, for moving the button heads-up.
        self._last_big_blind: Player | None = None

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
        """The small blind of this hand's level."""
        return self._stakes.small_blind

    @property
    def big_blind(self):
        """The big blind of this hand's level."""
        return self._stakes.big_blind

    @property
    def level(self):
        """This hand's blind level, counting from 1, or the first hand's before any is dealt."""
        return self._level

    @property
    def stakes(self):
        """The blinds and ante of this hand's level, as a BlindLevel."""
        return self._stakes

    @property
    def schedule(self):
        """The BlindSchedule the game plays to, a single level for fixed blinds."""
        return self._schedule

    @property
    def seated(self):
        """Players dealt into this hand, starting from the button."""
        return list(self._seated)

    @property
    def button(self):
        """The player on the button this hand, or last hand between hands, or None before the
        first hand. They may have run out of chips since."""
        return self._players[self._dealer_index] if self._dealer_index >= 0 else None

    @property
    def last_big_blind(self):
        """The player who posted the big blind this hand, or last hand between hands, or None
        before the first hand. Heads-up, they take the button next hand if still in."""
        return self._last_big_blind

    @property
    def rng(self):
        """The random source that shuffles the deck."""
        return self._deck.rng

    def resume(self, hands_started: int, button: Player | None, last_big_blind: Player | None):
        """Sets a new game up to carry on from a saved one, between hands (see saved_match):
        hands_started hands have been played, the last with button on the button and
        last_big_blind posting the big blind, both None if there wasn't one. The deck's random
        source and the players' stacks are set up by whoever made the game."""
        if self._hands_started:
            raise ValueError("Only a game that hasn't started a hand can resume a saved one.")
        for player in (button, last_big_blind):
            if player is not None and player not in self._players:
                raise ValueError(f"{player.name} isn't playing in this game.")
        self._hands_started = hands_started
        self._dealer_index = self._players.index(button) if button is not None else -1
        self._last_big_blind = last_big_blind
        # As after the last hand, which a level only changes after.
        self._level = self._schedule.level(max(hands_started, 1))
        self._stakes = self._schedule.stakes(max(hands_started, 1))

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
        # The level only changes here, between hands.
        self._level = self._schedule.level(self._hands_started + 1)
        self._stakes = self._schedule.stakes(self._hands_started + 1)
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
        # Only the antes and blinds have put chips in, so a stack before them is chips plus
        # what went in.
        seats = tuple(SeatStart(p.name, p.chips + p.committed_this_hand, tuple(p.hand))
                      for p in self._seated)
        self._on_event(HandStarted(self._hands_started, self._seated[0].name, small.name,
                                   big.name, seats, self._level, self._stakes))
        antes = ()
        if self._stakes.ante:
            posted = [big] if self._stakes.big_blind_ante else self._seated
            antes = tuple(PostedAnte(p.name, p.ante_this_hand) for p in posted)
        # An ante isn't a bet, so the blinds are what each put in this round.
        self._on_event(BlindsPosted(small.name, small.committed_this_round, big.name,
                                    big.committed_this_round, antes))

    def _move_button(self):
        live = [p for p in self._players if p.chips > 0]
        # Heads-up, the button posts the small blind. The Poker TDA rule "Button in Heads-up"
        # (Rule 36-C in the 2026 rules, 34 in 2017) says that "starting heads-up play, the button
        # may need to be adjusted to ensure no player has the big blind twice in a row". So with
        # two players left, last hand's big blind takes the button when they're still in. In the
        # heads-up hands after that, that's just the button moving on to the other player.
        if len(live) == 2 and self._last_big_blind in live:
            self._dealer_index = self._players.index(self._last_big_blind)
            return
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
        """Posts the antes and blinds. Each player's ante comes first, so a short stack pays it
        before any blind. A big blind ante comes after the big blind's blind, as Poker TDA
        Recommended Procedure 11 has it."""
        stakes = self._stakes
        small_blind_index = self._small_blind_index()
        self._last_big_blind = self._seated[small_blind_index + 1]
        if stakes.ante and not stakes.big_blind_ante:
            for player in self._seated:
                self._pot += player.post_ante(stakes.ante)
        self._pot += self._seated[small_blind_index].post_blind(stakes.small_blind)
        self._pot += self._last_big_blind.post_blind(stakes.big_blind)
        if stakes.ante and stakes.big_blind_ante:
            self._pot += self._last_big_blind.post_ante(stakes.ante)
        self._current_bet = stakes.big_blind
        self._min_raise = stakes.big_blind

    def _start_betting_street(self):
        self._current_bet = 0
        self._min_raise = self._stakes.big_blind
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
        """Whether the rules let player make this move now. A move that isn't one at all, an
        action that isn't an Action or an amount that isn't a whole number of chips (an int,
        and not a bool), raises TypeError instead: it's a bug in whatever made it, and asking
        again wouldn't fix it."""
        if not isinstance(action, Action):
            raise TypeError(f"{player.name} tried to make the move {action!r}, which isn't an "
                            f"Action.")
        if not isinstance(amount, int) or isinstance(amount, bool):
            raise TypeError(f"{player.name} tried to {action.value} with an amount of "
                            f"{amount!r}, which isn't a whole number of chips.")
        if action == Action.FOLD:
            return True
        if action == Action.CHECK:
            return player.committed_this_round == self._current_bet
        if action == Action.CALL:
            # With nothing to call, it's a check, as LegalActions has it.
            return player.committed_this_round < self._current_bet
        # A raise. Once everyone else is all-in or folded, nobody could call it.
        if not any(self._can_act(p) for p in self._seated if p is not player):
            return False
        bet_after_acting = self._bet_after_acting.get(player)
        if bet_after_acting is not None and self._current_bet - bet_after_acting < self._min_raise:
            return False
        all_in_total = player.committed_this_round + player.chips
        if amount > all_in_total or amount <= self._current_bet:
            return False
        return amount >= self._current_bet + self._min_raise or amount == all_in_total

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

    def _matched(self, player: Player):
        """What player put in this hand that the others have to match to win it, which is all
        of it but a big blind ante. That's dead money, in the main pot whoever wins it."""
        dead = player.ante_this_hand if self._stakes.big_blind_ante else 0
        return player.committed_this_hand - dead

    def _build_pots(self, in_hand: list[Player]):
        """The pots the hand pays, as (amount, eligible, uncalled), as Payout describes them.
        in_hand is the players still in, from the first left of the button."""
        matched = {p: self._matched(p) for p in self._seated}
        pots = []
        previous = 0
        for level in sorted({matched[p] for p in in_hand}):
            amount = sum(min(matched[p], level) - min(matched[p], previous) for p in self._seated)
            eligible = [p for p in in_hand if matched[p] >= level]
            if amount > 0:
                pots.append((amount, eligible, 0))
            previous = level
        # A big blind ante goes in the main pot, which everyone still in put enough in to win.
        amount, eligible, _ = pots[0]
        pots[0] = (amount + sum(p.committed_this_hand - matched[p] for p in self._seated),
                   eligible, 0)
        # The uncalled chips sit at the top of the biggest bet, so in the last pot.
        amount, eligible, _ = pots[-1]
        pots[-1] = (amount, eligible, self._uncalled_bet(in_hand))
        # Chips a folded player put in past everyone still in go back to them, since an all-in
        # player only wins what they put in from each other player. Then they're never won.
        top = max(matched[p] for p in in_hand)
        left_of_button = self._seated[1:] + self._seated[:1]
        pots += [(matched[p] - top, [p], matched[p] - top)
                 for p in left_of_button if matched[p] > top]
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
        for amount, eligible, uncalled in self._build_pots(in_hand):
            winners = eligible
            if len(eligible) > 1:
                best = max(scores[p] for p in eligible)
                winners = [p for p in eligible if scores[p] == best]
            share, remainder = divmod(amount, len(winners))
            for player in winners:
                player.collect(share)
            winners[0].collect(remainder)
            results.append((amount, winners))
            payout = Payout(amount, tuple(eligible), tuple(winners), uncalled)
            self._payouts.append(payout)
            if self._on_event is not None:
                shares = (share + remainder,) + (share,) * (len(winners) - 1)
                self._on_event(PotAwarded(amount, tuple(p.name for p in eligible),
                                          tuple(p.name for p in winners), payout.uncalled, shares))
        self._pot = 0
        return results

    def _uncalled_bet(self, in_hand: list[Player]):
        """How far the biggest bet still in the hand went past what anyone else put in. None of
        it when a folded player put in more."""
        top = max(in_hand, key=self._matched)
        others = max(self._matched(p) for p in self._seated if p is not top)
        return max(0, self._matched(top) - others)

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
