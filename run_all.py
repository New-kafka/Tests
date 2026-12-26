"""Run the non-interactive QMS checks against a live stack (CI entry point).

Runs order.py and fault_tolerance.py in sequence, each as its own process, and exits 1 if
any of them fails. fault_tolerance.py runs with --no-pause unless --pause is given.
scale.py is interactive and is not included.

    QMS_URL=http://qms.example:8000 python Tests/run_all.py --test-size 1000
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("QMS_URL", "http://localhost:8000"), help="server URL (default: $QMS_URL or http://localhost:8000)")
    parser.add_argument("--test-size", type=int, default=1000, help="messages per key (order) / total (fault tolerance)")
    parser.add_argument("--key-size", type=int, default=8, help="number of keys")
    parser.add_argument("--subscribers", type=int, default=4, help="concurrent consumers")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds to wait for queues to drain")
    parser.add_argument("--pause", action="store_true", help="allow the interactive pause in fault_tolerance.py")
    return parser.parse_args(argv)


def build_commands(args: argparse.Namespace) -> list:
    common = [
        "--url", args.url,
        "--test-size", str(args.test_size),
        "--key-size", str(args.key_size),
        "--subscribers", str(args.subscribers),
        "--timeout", str(args.timeout),
    ]
    ft_extra = [] if args.pause else ["--no-pause"]
    return [
        ("order", [sys.executable, str(HERE / "order.py"), *common]),
        ("fault_tolerance", [sys.executable, str(HERE / "fault_tolerance.py"), *common, *ft_extra]),
    ]


def main(argv=None) -> int:
    args = parse_args(argv)
    failed = []
    for name, cmd in build_commands(args):
        print(f"== {name}", flush=True)
        # stdin is inherited so --pause works interactively; in CI stdin is closed or unused.
        result = subprocess.run(cmd, check=False)
        if result.returncode != 0:
            print(f"== {name}: FAILED (exit {result.returncode})", flush=True)
            failed.append(name)
        else:
            print(f"== {name}: ok", flush=True)
    if failed:
        print(f"failed: {', '.join(failed)}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
