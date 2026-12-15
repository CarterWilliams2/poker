from card import Card


def test_card_exposes_value_and_suit():
    card = Card("Q", "H")
    assert card.value == "Q"
    assert card.suit == "H"


def test_to_string():
    assert Card("10", "S").to_string() == "10 of S"


def test_cards_are_values_across_decks_and_history():
    from deck import Deck
    from hand_history import card_text, parse_card

    deck = Deck()
    original = {deck.get_a_card() for _ in range(52)}
    assert len(original) == 52
    deck.reset_cards()
    assert {deck.get_a_card() for _ in range(52)} == original
    assert {parse_card(card_text(card)) for card in original} == original
    assert Card("Q", "H") != ("Q", "H")


def test_a_card_cannot_change_after_it_is_dealt():
    import pytest

    card = Card("Q", "H")
    with pytest.raises(AttributeError):
        card.value = "K"
    with pytest.raises(AttributeError):
        card.suit = "C"
