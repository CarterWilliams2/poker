import argparse
import os
import random
import secrets
import sys
from contextlib import nullcontext
# The UI imports AGENTS from this module, so keep it importable from here.
from agents import AGENTS
from blinds import BlindSchedule, parse_levels
from hand_history import HandHistoryWriter
from match import MIN_PLAYERS, MAX_PLAYERS
from output_files import output_path_problem, replacing
from simulation import SEATINGS, CashSimulation, Simulation

def main():
    parser = argparse.ArgumentParser(
        description="Play many games between bots and count the wins, or with --hands, play "
                    "single hands from fresh stacks and measure big blinds won per 100 hands.")
    parser.add_argument("-g", "--games", type=int, default=100, help="games to play (default 100)")
    parser.add_argument("--hands", type=int, default=None,
                        help="measure chips won over this many deals instead of counting wins")
    duplicates = parser.add_mutually_exclusive_group()
    duplicates.add_argument("--no-duplicate", action="store_true",
                        help="with --hands, play each deal once instead of once from every seat")
    duplicates.add_argument("--duplicate", action="store_true",
                        help="without --hands, play games in rounds of one from every seat, each "
                             "round starting every game with the same shuffle; --games must then be a "
                             "multiple of the number of players")
    parser.add_argument("--seating", choices=SEATINGS, default="rotate",
                        help="rotate: keep the seats in order, moving everyone one seat round "
                             "each game or deal, so each bot always has the same neighbours. "
                             "mixed: shuffle the order each round to reduce the effect of fixed "
                             "neighbours (default rotate)")
    parser.add_argument("-n", "--players", type=int, default=MAX_PLAYERS,
                        help=f"number of random bots, {MIN_PLAYERS} to {MAX_PLAYERS} "
                             f"(default {MAX_PLAYERS}); ignored with --agents")
    parser.add_argument("--agents", nargs="+", choices=sorted(AGENTS), metavar="AGENT",
                        help=f"the agent in each seat, e.g. --agents random random "
                             f"(choices: {', '.join(sorted(AGENTS))})")
    parser.add_argument("--chips", type=int, default=100, help="starting chips (default 100)")
    parser.add_argument("--max-hands", type=int, default=1000,
                        help="hands before a game goes to the chip leader (default 1000)")
    parser.add_argument("--levels", default="1/2",
                        help="the blinds as small/big, or small/big/ante with each player "
                             "posting an ante; several levels separated by commas go up every "
                             "--hands-per-level hands, as in 1/2,2/4/1,3/6/2 (default 1/2; one "
                             "level only with --hands)")
    parser.add_argument("--hands-per-level", type=int, default=10,
                        help="hands at each level with more than one in --levels (default 10)")
    parser.add_argument("--big-blind-ante", action="store_true",
                        help="the big blind posts each level's ante for the whole table, "
                             "instead of each player posting one")
    parser.add_argument("--seed", type=int, default=None, help="seed for repeatable results (otherwise generated and printed)")
    parser.add_argument("--workers", type=int, default=None,
                        help=f"play games or deals in this many processes, each with its own "
                             f"seed, so any count gives the same results, though not the same as "
                             f"without --workers (this machine has {os.cpu_count()} cores)")
    parser.add_argument("--history", metavar="FILE",
                        help="save every hand to FILE as JSON lines (format in hand_history.py)")
    args = parser.parse_args()

    kinds = args.agents or ["random"] * args.players
    if not MIN_PLAYERS <= len(kinds) <= MAX_PLAYERS:
        parser.error(f"need {MIN_PLAYERS} to {MAX_PLAYERS} agents, got {len(kinds)}")
    if args.games < 1:
        parser.error("--games must be at least 1")
    if args.hands is not None and args.hands < 1:
        parser.error("--hands must be at least 1")
    if args.workers is not None and args.workers < 1:
        parser.error("--workers must be at least 1")
    if args.chips < 1:
        parser.error("--chips must be at least 1")
    if args.max_hands < 1:
        parser.error("--max-hands must be at least 1")
    if args.duplicate and args.hands is not None:
        parser.error("--duplicate is for games; --hands replays every deal from every seat "
                     "already, unless --no-duplicate")
    if args.duplicate and args.games % len(kinds):
        parser.error(f"--duplicate plays games in rounds of {len(kinds)}, one from every seat, "
                     f"so --games must be a multiple of {len(kinds)}")
    try:
        levels = parse_levels(args.levels, args.big_blind_ante)
        args.schedule = BlindSchedule(levels, args.hands_per_level if len(levels) > 1 else None)
    except ValueError as error:
        parser.error(str(error))
    if args.big_blind_ante and not any(level.ante for level in levels):
        parser.error("--big-blind-ante needs a level with an ante, like --levels 1/2/2")
    if args.hands is not None and len(levels) > 1:
        parser.error("--hands plays every hand from fresh stacks, so --levels can only have one")
    # Every setting is checked before the history is touched. Then it's written to a new file
    # that only takes the old one's place once the run is over, so a run that fails or is
    # stopped part way leaves the old history as it was.
    problem = args.history is not None and output_path_problem(args.history)
    if problem:
        parser.error(f"can't save --history: {problem}")

    if args.seed is None:
        args.seed = secrets.randbits(64)
        print(f"To repeat this run, add --seed {args.seed}", file=sys.stderr, flush=True)
    rng = random.Random(args.seed)
    # With workers, seats hold each bot's builder, so every game or deal builds its own.
    seats = [(f"{kind.capitalize()} {i + 1}",
              AGENTS[kind] if args.workers else AGENTS[kind](random.Random(rng.random())))
             for i, kind in enumerate(kinds)]
    deck_rng = random.Random(rng.random())
    history_file = replacing(args.history) if args.history is not None else nullcontext()
    with history_file as file:
        history = HandHistoryWriter(file) if args.history is not None else None
        if args.hands is not None:
            measure_chips(seats, args, deck_rng, history)
        else:
            count_wins(seats, args, deck_rng, history)
    if args.history is not None:
        print(f"Hand histories saved to {args.history}")

def count_wins(seats, args, rng, history):
    def on_game(number, match):
        if number % max(1, args.games // 10) == 0 or number == args.games:
            print(f"  {number}/{args.games} games played", flush=True)

    simulation = Simulation(seats, args.chips, max_hands=args.max_hands, rng=rng,
                            history=history, workers=args.workers, schedule=args.schedule,
                            seating=args.seating, duplicate=args.duplicate)
    results = simulation.run(args.games, on_game)

    print(f"\n{results.games} games, {results.hands} hands, {results.draws} draws\n")
    width = max(len(name) for name in results.records)
    print(f"{'Agent':<{width}}  {'Wins':>6}  {'Win %':>6}  {'Avg place':>9}")
    for name, record in results.ranked():
        print(f"{name:<{width}}  {record.wins:>6}  {record.win_rate:>6.1%}  {record.average_place:>9.2f}")

def measure_chips(seats, args, rng, history):
    def on_deal(number):
        if number % max(1, args.hands // 10) == 0 or number == args.hands:
            print(f"  {number}/{args.hands} deals played", flush=True)

    simulation = CashSimulation(seats, args.chips, duplicate=not args.no_duplicate, rng=rng,
                                history=history, workers=args.workers, schedule=args.schedule,
                                seating=args.seating)
    results = simulation.run(args.hands, on_deal)

    print(f"\n{args.hands} deals, {results.hands} hands, stacks of {args.chips} reset every hand\n")
    width = max(len(name) for name in results.records)
    print(f"{'Agent':<{width}}  {'bb/100':>8}  {'95% interval':>18}")
    for name, record in results.ranked():
        low, high = record.bb_per_100 - record.margin, record.bb_per_100 + record.margin
        print(f"{name:<{width}}  {record.bb_per_100:>8.1f}  {f'{low:.1f} to {high:.1f}':>18}")

if __name__ == "__main__":
    main()
