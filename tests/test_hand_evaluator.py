import random
from itertools import combinations
import pytest
from card import Card
from deck import Deck
from hand_evaluator import (HandRank, VALUE_RANKS, best_five, card_code, evaluate, hand_name,
                            packed_score, score_codes, score_five)
from conftest import cards


@pytest.mark.parametrize("hand, expected", [
    ("AS KS QS JS 10S", (HandRank.STRAIGHT_FLUSH, 14)),
    ("5D 4D 3D 2D AD", (HandRank.STRAIGHT_FLUSH, 5)),
    ("9C 9D 9H 9S 2C", (HandRank.FOUR_OF_A_KIND, 9, 2)),
    ("3C 3D 3H KS KC", (HandRank.FULL_HOUSE, 3, 13)),
    ("AH 10H 7H 4H 2H", (HandRank.FLUSH, 14, 10, 7, 4, 2)),
    ("9C 8D 7H 6S 5C", (HandRank.STRAIGHT, 9)),
    ("AC 2D 3H 4S 5C", (HandRank.STRAIGHT, 5)),
    ("7C 7D 7H KS 2C", (HandRank.THREE_OF_A_KIND, 7, 13, 2)),
    ("JC JD 4H 4S AC", (HandRank.TWO_PAIR, 11, 4, 14)),
    ("QC QD 9H 4S 2C", (HandRank.PAIR, 12, 9, 4, 2)),
    ("AC QD 9H 4S 2C", (HandRank.HIGH_CARD, 14, 12, 9, 4, 2)),
    ("AC KD QH JS 9C", (HandRank.HIGH_CARD, 14, 13, 12, 11, 9)),
])
def test_score_five(hand, expected):
    assert score_five(cards(hand)) == expected


def test_higher_kicker_wins():
    assert score_five(cards("QC QD AH 4S 2C")) > score_five(cards("QH QS KH 4D 2D"))


def test_evaluate_picks_the_best_five_of_seven():
    score = evaluate(cards("2C 3D 4H 5S 6C KD KH"))
    assert score == (HandRank.STRAIGHT, 6)


@pytest.mark.parametrize("hand, expected", [
    # A flush and a straight in different cards aren't a straight flush.
    ("2H 5H 9H JH KH 10C QD", (HandRank.FLUSH, 13, 11, 9, 5, 2)),
    ("AH 2H 3H 4H 5H 6H KC", (HandRank.STRAIGHT_FLUSH, 6)),
    ("AD 2D 3D 4D 5D KC QC", (HandRank.STRAIGHT_FLUSH, 5)),
    # The best kicker for quads can come from a pair.
    ("9C 9D 9H 9S KC KD 2C", (HandRank.FOUR_OF_A_KIND, 9, 13)),
    # Two sets make a full house with the lower set as the pair.
    ("7C 7D 7H 4S 4C 4D AC", (HandRank.FULL_HOUSE, 7, 4)),
    ("7C 7D 7H 4S 4C KD KC", (HandRank.FULL_HOUSE, 7, 13)),
    # With three pairs, the third pair's rank can be the kicker.
    ("JC JD 8H 8S 5C 5D 2C", (HandRank.TWO_PAIR, 11, 8, 5)),
    ("AC KD QH JS 10C 9D 8H", (HandRank.STRAIGHT, 14)),
    ("AC 2D 3H 4S 5C KD KH", (HandRank.STRAIGHT, 5)),
    ("7C 7D 7H KS 2C 4D 9H", (HandRank.THREE_OF_A_KIND, 7, 13, 9)),
    ("QC QD 9H 4S 2C JD 3H", (HandRank.PAIR, 12, 11, 9, 4)),
    ("AC QD 9H 4S 2C 7D 3H", (HandRank.HIGH_CARD, 14, 12, 9, 7, 4)),
])
def test_evaluate_seven_cards(hand, expected):
    assert evaluate(cards(hand)) == expected


def test_evaluate_matches_scoring_every_five_card_combination():
    # Drawing from a few ranks and suits at a time makes rare hands like quads, straight
    # flushes and two sets common enough to check.
    rng = random.Random(0)
    for _ in range(3000):
        ranks = rng.sample(list(VALUE_RANKS), rng.randint(2, 13))
        suits = rng.sample("HDCS", rng.randint(1, 4))
        pool = [Card(value, suit) for value in ranks for suit in suits]
        if len(pool) < 5:
            continue
        hand = rng.sample(pool, rng.randint(5, min(7, len(pool))))
        best = max(score_five(list(combo)) for combo in combinations(hand, 5))
        assert evaluate(hand) == best


def names(hand: list[Card]) -> str:
    """The reverse of cards(): "AH KS 10D"."""
    return " ".join(card.value + card.suit for card in hand)


@pytest.mark.parametrize("hand, expected", [
    # The wheel, and a 6-high straight beating it by leaving the ace out.
    ("KC AH 2D 3C 4S 5H 9D", "AH 2D 3C 4S 5H"),
    ("AH 2D 3C 4S 5H 6D KC", "2D 3C 4S 5H 6D"),
    ("AD 2D 3D 4D 5D 6D KC", "2D 3D 4D 5D 6D"),
    # The board plays: neither hole card (listed first) beats it.
    ("2C 3D AS KS QS JS 10S", "AS KS QS JS 10S"),
    ("2C 3D 9H 8C 7D 6S 5H", "9H 8C 7D 6S 5H"),
    # Six and seven cards of one suit keep the top five.
    ("2H 9H KH 4H JH 7H AC", "9H KH 4H JH 7H"),
    ("2H 9H KH 4H JH 7H 3H", "9H KH 4H JH 7H"),
    # Two sets: the higher set and two of the lower one, the first two listed.
    ("4S 7C 4C 7D 4D 7H AC", "4S 7C 4C 7D 7H"),
    # Quads take the best kicker, even out of a pair.
    ("2C 9C KD 9D 9H 9S KC", "9C KD 9D 9H 9S"),
    ("9C 9D 9H 9S 2C 3D 4H", "9C 9D 9H 9S 4H"),
])
def test_best_five(hand, expected):
    assert names(best_five(cards(hand))) == expected


@pytest.mark.parametrize("hand, expected", [
    # A hole card that ties a board card is the one shown, wherever it's listed.
    ("9C 2D 9H 8C 7D 6S 5H", "9C 8C 7D 6S 5H"),
    ("2D 9C 9H 8C 7D 6S 5H", "9C 8C 7D 6S 5H"),
    # Listing the board first shows the board instead.
    ("9H 8C 7D 6S 5H 9C 2D", "9H 8C 7D 6S 5H"),
    # Either ace can be the kicker for the quads: the first one listed plays.
    ("AC AD 3H 3S 3C 3D 2H", "AC 3H 3S 3C 3D"),
])
def test_best_five_breaks_ties_by_list_order(hand, expected):
    assert names(best_five(cards(hand))) == expected


def test_best_five_returns_the_callers_cards_and_leaves_the_list_alone():
    hand = cards("AH KH QH JH 10H 2C 3D")
    before = list(hand)
    best = best_five(hand)
    assert all(any(card is mine for mine in hand) for card in best)
    assert hand == before


def test_best_five_of_exactly_five_is_all_of_them():
    hand = cards("7C 2D QH 4S 9C")
    assert best_five(hand) == hand


def test_best_five_needs_five_cards():
    with pytest.raises(ValueError, match="at least five cards, got 4"):
        best_five(cards("AH KH QH JH"))


def test_best_five_scores_the_same_as_evaluate():
    # The same draw as above, so rare hands come up often.
    rng = random.Random(1)
    for _ in range(3000):
        ranks = rng.sample(list(VALUE_RANKS), rng.randint(2, 13))
        suits = rng.sample("HDCS", rng.randint(1, 4))
        pool = [Card(value, suit) for value in ranks for suit in suits]
        if len(pool) < 5:
            continue
        hand = rng.sample(pool, rng.randint(5, min(7, len(pool))))
        best = best_five(hand)
        assert len(best) == 5
        assert len({id(card) for card in best}) == 5
        assert all(any(card is mine for mine in hand) for card in best)
        assert score_five(best) == evaluate(hand)


@pytest.mark.parametrize("rank, name", [
    (HandRank.STRAIGHT_FLUSH, "Straight Flush"),
    (HandRank.HIGH_CARD, "High Card"),
])
def test_hand_name(rank, name):
    assert hand_name((rank, 14)) == name


# score_codes, the faster scorer equity uses.

def codes(text):
    return [card_code(card) for card in cards(text)]


def test_card_codes_follow_a_fresh_decks_order():
    assert [card_code(card) for card in Deck()._cards] == list(range(52))
    assert card_code(Card("2", "H")) == 0 and card_code(Card("A", "S")) == 51


@pytest.mark.parametrize("text", [
    "AS KS QS JS 10S 2D 3C",    # royal flush
    "AH 2H 3H 4H 5H KD KC",     # the wheel as a straight flush beats the trips beside it
    "9C 9D 9H 9S KD KC 2H",     # quads, with the best kicker from a pair
    "7C 7D 7H 4S 4D 4C 2H",     # two sets of trips make a full house
    "QC QD QH 9S 9D 5C 5H",     # trips and two pairs
    "2H 5H 9H JH KH AH 3D",     # six hearts: the top five count
    "AS 2D 3C 4H 5S KD QC",     # the wheel
    "6S 7D 8C 9H 10S JD 2C",    # a seven-card run: the top straight
    "8S 8D 8C AH KS 4D 2C",     # trips
    "JS JD 4C 4H 2S 2D AC",     # three pairs: the third pair's rank can kick
    "JS JD 4C 4H 2S 3D 9C",     # two pair
    "10S 10D AC 7H 5S 3D 2C",   # a pair
    "AS QD 9C 7H 5S 3D 2C",     # high card
    "AS KS QS JS 9D",           # five cards
    "AS KS QS JS 9S 9D",        # six cards
])
def test_score_codes_packs_the_same_score_as_evaluate(text):
    assert score_codes(codes(text)) == packed_score(evaluate(cards(text)))


def test_score_codes_orders_random_hands_exactly_like_evaluate():
    rng = random.Random(0)
    deck = Deck()._cards
    hands = [rng.sample(range(52), rng.choice([5, 6, 7])) for _ in range(20000)]
    scores = [evaluate([deck[code] for code in hand]) for hand in hands]
    packed = [score_codes(hand) for hand in hands]
    assert packed == [packed_score(score) for score in scores]
    # Packing keeps the order and the ties, which is all equity relies on.
    pairs = list(zip(scores, packed))
    for (a, x), (b, y) in zip(pairs, pairs[1:]):
        assert (a > b, a == b) == (x > y, x == y)
    assert len({score[0] for score in scores}) == len(HandRank)
