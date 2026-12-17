import sys
from pathlib import Path

# The UI reaches the engine only through this module, so if the engine is reorganized, this is the
# one file to change. The engine's modules sit at the repo root, two folders up from here, which
# isn't on the import path when the server runs from ui/.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agents import BOTS
from card import Card
from deck import Deck
from game import Action, PotAwarded, Showdown
from hand_evaluator import best_five, evaluate, hand_name
from hand_strength_agent import chen_score
from match import MAX_PLAYERS, MIN_PLAYERS, Match
from simulate import AGENTS
from table_view import TableView

# Everything the UI uses from the engine. Only public names, never ones starting with _.
__all__ = ["AGENTS", "Action", "BOTS", "Card", "Deck", "MAX_PLAYERS", "MIN_PLAYERS", "Match",
           "PotAwarded", "Showdown", "TableView", "best_five", "chen_score", "evaluate", "hand_name"]
