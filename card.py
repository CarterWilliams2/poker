from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Card:
    """A playing card, equal to any other Card of the same rank and suit."""
    value: str
    suit: str

    def to_string(self):
        return self.value + " of " + self.suit
