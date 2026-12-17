import argparse
import itertools
import os
import sys
import time
from stress_testing import HANDS_A_CHUNK, STRESS_BOTS, StressFailure, random_chunks, run_stress
from referee import SPOTS

def main():
    parser = argparse.ArgumentParser(
        description="Play many seeded hands between every bot and a fuzz agent that makes any "
                    "legal move, at random tables of 2 to 8 seats, as tournaments and duplicate "
                    "cash, and check every hand: no illegal move, no chips made or lost, every "
                    "action legal when it was made, and a hand history that reads back. Stops "
                    "at the first problem and says how to play it again.")
    parser.add_argument("--hands", type=int, default=1_000_000,
                        help="about how many hands to play (default 1,000,000)")
    parser.add_argument("--workers", type=int, default=os.cpu_count(),
                        help=f"processes playing at once (default {os.cpu_count()}, this "
                             f"machine's cores); any number checks the same hands")
    parser.add_argument("--seed", type=int, default=1,
                        help="picks the tables and every deal (default 1)")
    parser.add_argument("--start-chunk", type=int, default=1,
                        help="first chunk of the seeded sequence to play (counting from 1); "
                             "--hands still sets how much to play")
    args = parser.parse_args()
    if args.hands < 1:
        parser.error("--hands must be at least 1")
    if args.workers < 1:
        parser.error("--workers must be at least 1")

    chunks = -(-args.hands // HANDS_A_CHUNK)
    offset = args.start_chunk - 1
    if offset < 0 or offset + chunks > sys.maxsize:
        parser.error(f"chunk numbers must be from 1 to {sys.maxsize}")
    selected = itertools.islice(random_chunks(args.seed), offset, offset + chunks)
    print(f"Stress test, seed {args.seed}, starting at chunk {args.start_chunk}: "
          f"about {args.hands} hands in {chunks} chunk{'s' if chunks != 1 else ''}, "
          f"{args.workers} worker{'s' if args.workers > 1 else ''}, bots "
          f"{', '.join(STRESS_BOTS)}", flush=True)
    start = time.perf_counter()
    played = {"hands": 0, "chunks": 0}

    def on_chunk(chunk, seen):
        played["hands"] += seen["hands"]
        played["chunks"] += 1
        if played["chunks"] % max(1, chunks // 20) == 0 or played["chunks"] == chunks:
            elapsed = time.perf_counter() - start
            print(f"  {played['chunks']}/{chunks} chunks, {played['hands']} hands, "
                  f"{played['hands'] / elapsed:.0f} hands/s", flush=True)

    try:
        seen = run_stress(selected, args.workers, on_chunk)
    except StressFailure as failure:
        print(f"\nFAILED after {played['hands']} hands:\n{failure}", file=sys.stderr)
        sys.exit(1)
    elapsed = time.perf_counter() - start
    print(f"\nPassed: {seen['hands']} hands in {elapsed:.0f}s "
          f"({seen['hands'] / elapsed:.0f} hands/s), every one checked.\n")
    width = max(len(spot) for spot in SPOTS)
    print("Odd spots reached:")
    for spot in SPOTS:
        print(f"  {spot:<{width}}  {seen[spot]:>10}")

if __name__ == "__main__":
    main()
