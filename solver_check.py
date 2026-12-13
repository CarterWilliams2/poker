import argparse
import time
from solver_checking import Mismatch, check_many

def main():
    parser = argparse.ArgumentParser(
        description="Check solver_game against Game on many random heads-up hands: the same "
                    "player to act and the same legal actions at every decision, and the same "
                    "winnings at the end. Stops at the first difference and names the seed "
                    "that replays it with solver_checking.check_hands.")
    parser.add_argument("--hands", type=int, default=1_000_000,
                        help="how many hands to check (default 1,000,000)")
    parser.add_argument("--workers", type=int, default=4,
                        help="processes checking at once (default 4); any number checks the "
                             "same hands")
    parser.add_argument("--seed", type=int, default=1, help="picks every hand (default 1)")
    args = parser.parse_args()
    if args.hands < 1:
        parser.error("--hands must be at least 1")
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    start = time.perf_counter()
    try:
        hands, decisions = check_many(args.hands, args.seed, args.workers)
    except Mismatch as error:
        print(f"Mismatch: {error}")
        raise SystemExit(1)
    print(f"Passed: {hands} hands, {decisions} decisions, in "
          f"{time.perf_counter() - start:.0f}s.")

if __name__ == "__main__":
    main()
