import argparse
import os
import sys
import time
from agents import AGENTS
from benchmarking import SUITE, SUITE_VERSION, run_benchmark
from output_files import output_path_problem, replacing

def main():
    parser = argparse.ArgumentParser(
        description="Score a bot on the fixed benchmark suite: seeded duplicate cash deals "
                    "heads-up against every opponent and at a six-handed table, in big blinds "
                    "won per 100 hands. The same bot always gets the same score.")
    parser.add_argument("--bot", choices=sorted(AGENTS), default="tuned",
                        help="the bot to score (default tuned)")
    parser.add_argument("--baseline", choices=sorted(AGENTS),
                        help="replay the same deals with this bot and report paired differences "
                             "(--bot minus --baseline), with hands counted per bot")
    parser.add_argument("--matchup", action="append", choices=[m.name for m in SUITE],
                        help="run only this matchup (repeat to select more, in suite order)")
    parser.add_argument("--workers", type=int, default=1,
                        help=f"processes playing deals at once; any number gives the same score "
                             f"(default 1; this machine has {os.cpu_count()} cores)")
    parser.add_argument("--json", metavar="FILE",
                        help="also write the result to FILE as JSON, to compare across commits")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    # Checked before playing, so a bad path doesn't throw the whole run away at the end.
    problem = args.json is not None and output_path_problem(args.json)
    if problem:
        parser.error(f"can't save --json: {problem}")

    suite = tuple(m for m in SUITE if not args.matchup or m.name in args.matchup)
    title = f"Benchmark suite {SUITE_VERSION}" if suite == SUITE else "Custom benchmark"
    hands = sum(m.deals * (len(m.opponents) + 1) for m in suite)
    label = args.bot if args.baseline is None else f"{args.bot} minus {args.baseline}"
    if args.baseline is not None:
        hands *= 2
    print(f"{title}: {label}, {len(suite)} matchups, {hands} hands, "
          f"{args.workers} worker{'s' if args.workers > 1 else ''}", file=sys.stderr, flush=True)
    start = time.perf_counter()

    def on_matchup(result):
        print(f"  {result.matchup.name}: {result.bb_per_100:+.1f} bb/100 "
              f"({time.perf_counter() - start:.0f}s)", file=sys.stderr, flush=True)

    result = run_benchmark(AGENTS[args.bot], args.bot, args.workers, suite=suite,
                           on_matchup=on_matchup, baseline=args.baseline)
    print(f"Done in {time.perf_counter() - start:.1f}s\n", file=sys.stderr)
    print(result.report(), end="")
    if args.json is not None:
        # Made before the file is touched, and written all at once, so a failure leaves it as
        # it was.
        text = result.to_json()
        with replacing(args.json) as file:
            file.write(text)
        print(f"\nSaved to {args.json}", file=sys.stderr)

if __name__ == "__main__":
    main()
