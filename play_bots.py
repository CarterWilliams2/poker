import argparse
import random
from benchmarking import json_path_problem
from game import Action
from match import Match, MIN_PLAYERS, MAX_PLAYERS
from random_agent import RandomAgent
from saved_match import (SavedMatchError, read_saved_match, restore_match, save_match,
                         write_saved_match)

def main():
    parser = argparse.ArgumentParser(description="Watch random bots play each other.")
    parser.add_argument("-n", "--players", type=int, default=MAX_PLAYERS,
                        help=f"number of bots, {MIN_PLAYERS} to {MAX_PLAYERS} (default {MAX_PLAYERS})")
    parser.add_argument("--chips", type=int, default=100, help="starting chips (default 100)")
    parser.add_argument("--max-hands", type=int, default=None, help="stop after this many hands")
    parser.add_argument("--seed", type=int, default=None, help="seed for a repeatable match")
    parser.add_argument("-v", "--verbose", action="store_true", help="print every action")
    parser.add_argument("--stop-after", type=int, metavar="N",
                        help="stop once N hands in all have been played, and save the match "
                             "to --save")
    parser.add_argument("--save", metavar="FILE", help="where --stop-after saves the match")
    parser.add_argument("--resume", metavar="FILE",
                        help="carry on a match saved with --save, playing exactly as it would "
                             "have; --players, --chips, --max-hands and --seed are then the "
                             "saved match's")
    args = parser.parse_args()
    if not MIN_PLAYERS <= args.players <= MAX_PLAYERS:
        parser.error(f"--players must be {MIN_PLAYERS} to {MAX_PLAYERS}")
    if (args.stop_after is None) != (args.save is None):
        parser.error("--stop-after and --save go together")
    if args.stop_after is not None and args.stop_after < 1:
        parser.error("--stop-after must be at least 1")
    # Checked before playing, so a bad path doesn't throw the match away at the end.
    problem = args.save and json_path_problem(args.save)
    if problem:
        parser.error(f"can't save to --save: {problem}")
    saved = None
    if args.resume:
        try:
            with open(args.resume, encoding="utf-8") as file:
                saved = read_saved_match(file)
        except (OSError, SavedMatchError) as error:
            parser.error(f"can't resume {args.resume}: {error}")

    def on_action(player, action, amount, game):
        if match.hands_played not in headed:
            headed.add(match.hands_played)
            print(f"\nHand {match.hands_played + 1}:")
        if action == Action.RAISE:
            verb = "bets" if game.current_bet == 0 else "raises to"
            print(f"  [{game.street.value}] {player.name} {verb} {amount}")
        else:
            print(f"  [{game.street.value}] {player.name} {action.value}s")

    def on_hand(number, results):
        for amount, winners in results:
            print(f"Hand {number}: {amount} to {', '.join(p.name for p in winners)}")
        out = [p.name for p in match.eliminated if p.name not in reported]
        for name in out:
            print(f"  {name} is out.")
            reported.add(name)

    headed = set()
    on_action = on_action if args.verbose else None
    if saved is None:
        rng = random.Random(args.seed)
        seats = [(f"Bot {i + 1}", RandomAgent(random.Random(rng.random())))
                 for i in range(args.players)]
        match = Match(seats, args.chips, small_blind=1, big_blind=2, on_action=on_action,
                      rng=random.Random(rng.random()))
        max_hands = args.max_hands
    else:
        try:
            match = restore_match(saved, on_action=on_action)
        except SavedMatchError as error:
            parser.error(f"can't resume {args.resume}: {error}")
        max_hands = saved["max_hands"]
        print(f"Resuming {args.resume} after {match.hands_played} hands.")
    # Anyone out before a resume was reported before the save.
    reported = {player.name for player in match.eliminated}
    limit = args.stop_after if args.stop_after is not None else max_hands
    if max_hands is not None and limit is not None:
        limit = min(limit, max_hands)
    standings = match.run(limit, on_hand)
    if args.save and not (match.is_over() or match.hands_played == max_hands):
        # Every seat is a random bot, rebuilt by name when the match is resumed.
        bots = {player.name: "random" for player in match.players}
        with open(args.save, "w", encoding="utf-8", newline="\n") as file:
            write_saved_match(save_match(match, bots, max_hands), file)
        print(f"\nSaved after {match.hands_played} hands to {args.save}. Carry on with "
              f"--resume {args.save}.")
        return

    print(f"\nFinal standings after {match.hands_played} hands:")
    for place, player in enumerate(standings, start=1):
        print(f"{place}. {player.name}: {player.chips}")

if __name__ == "__main__":
    main()
