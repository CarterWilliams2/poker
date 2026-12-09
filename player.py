from card import Card
class Player:
    def __init__(self, name, chips):
        self.name = name
        self._chips = chips
        self._hand: list[Card] = []
        self._committed_this_round = 0
        self._committed_this_hand = 0
        self._ante_this_hand = 0
        self.folded = False

    @property
    def hand(self):
        return list(self._hand)

    @property
    def chips(self):
        return self._chips

    @property
    def committed_this_round(self):
        return self._committed_this_round

    @property
    def committed_this_hand(self):
        """Every chip the player put in this hand: their ante, blind and bets."""
        return self._committed_this_hand

    @property
    def ante_this_hand(self):
        """How much of committed_this_hand was an ante."""
        return self._ante_this_hand

    def _pay(self, amount):
        amount = min(amount, self._chips)
        self._chips -= amount
        self._committed_this_round += amount
        self._committed_this_hand += amount

        return amount

    def fold(self):
        self.folded = True
        self._hand = []

    def call(self, table_bet):
        difference = table_bet - self._committed_this_round
        return self._pay(difference)

    def raise_to(self, new_total):
        difference = max(0, new_total - self._committed_this_round)
        return self._pay(difference)

    def post_blind(self, amount):
        return self._pay(amount)

    def post_ante(self, amount):
        """Puts in an ante, or all the player has if that's less, and returns how much. An ante
        is in committed_this_hand but isn't a bet, so it's not in committed_this_round."""
        paid = self._pay(amount)
        self._committed_this_round -= paid
        self._ante_this_hand += paid
        return paid

    def collect(self, amount):
        self._chips += amount

    def add_card_to_hand(self, card: Card):
        self._hand.append(card)

    def start_new_round(self):
        self._committed_this_round = 0

    def start_new_hand(self):
        self.start_new_round()
        self._committed_this_hand = 0
        self._ante_this_hand = 0
        self.folded = False
        self._hand = []
