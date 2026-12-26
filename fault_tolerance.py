"""Fault tolerance test: no message may be lost while a component is restarted.

Push TEST_SIZE messages, each with a unique integer value, spread over KEY_SIZE keys.
Half-way through, pause so an operator can take down one component and wait for the
cluster to recover (skip the pause with --no-pause, e.g. in CI). After all pushes, wait until
TEST_SIZE distinct messages of this run have been received (or the timeout expires).

Isolation: every run gets a random run id. Keys and values carry it, and only messages with
this run id are counted. The queue is shared, so any message from another run (or another
test) that the subscribers pop is reported as a stray and fails the test, instead of hiding
a loss behind it.

  missing    -> data loss, exit 1
  stray      -> queue was not clean (messages from another run were consumed), exit 1
  duplicates -> reported only (retries are at-least-once, so duplicates can occur)

Exit 0 when nothing is missing and no strays were seen, 1 otherwise.
"""

import argparse
import random
import sys
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python-client"))

from client import QueueClient, QueueError  # noqa: E402


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=None, help="server URL (default: $QMS_URL or http://localhost:8000)")
    parser.add_argument("--test-size", type=int, default=1000, help="total messages to push")
    parser.add_argument("--key-size", type=int, default=8, help="number of keys to spread messages over")
    parser.add_argument("--subscribers", type=int, default=4, help="number of concurrent consumers")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds to wait for the queues to drain")
    parser.add_argument("--no-pause", action="store_true", help="do not wait for operator input mid-test")
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> int:
    client = QueueClient(url=args.url)
    run_id = uuid.uuid4().hex[:12]
    prefix = f"{run_id}:"
    received: Counter = Counter()  # this run's message number -> times seen
    strays = 0
    lock = threading.Lock()

    def store(key: str, value: bytes) -> None:
        nonlocal strays
        text = value.decode("utf-8", errors="replace")
        with lock:
            if not text.startswith(prefix) or not key.startswith(f"ft-{run_id}-"):
                strays += 1
                return
            try:
                number = int(text[len(prefix):])
            except ValueError:
                strays += 1
                return
            received[number] += 1

    for _ in range(args.subscribers):
        client.subscribe(store, poll_interval=0.05)

    keys = [random.randrange(args.key_size) for _ in range(args.test_size)]
    half = args.test_size // 2

    def key_for(i: int) -> str:
        return f"ft-{run_id}-key-{keys[i]}"

    try:
        for i in range(half):
            client.push(key_for(i), f"{prefix}{i}".encode("utf-8"))

        if not args.no_pause:
            print("manually fail one node and wait for the cluster to become healthy again")
            print("press enter when the cluster is healthy")
            input()

        for i in range(half, args.test_size):
            client.push(key_for(i), f"{prefix}{i}".encode("utf-8"))
    except QueueError as exc:
        print(f"push failed: {exc}")
        client.close()
        return 1

    print(f"run {run_id}: pushed {args.test_size} messages, waiting up to {args.timeout:.0f}s for the queues to drain")
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        with lock:
            if len(received) >= args.test_size:
                break
        time.sleep(0.2)
    client.close()

    with lock:
        got = Counter(received)
        stray_count = strays

    expected = Counter({i: 1 for i in range(args.test_size)})
    missing = sum((expected - got).values())
    duplicated = sum(got.values()) - len(got)
    print(f"unique {len(got)}/{args.test_size}: missing {missing}, duplicated {duplicated}, strays {stray_count}")

    failed = False
    if stray_count:
        print(f"ISOLATION: {stray_count} message(s) from other runs were consumed; queue was not clean")
        failed = True
    if missing:
        print(f"DATA loss: {missing} message(s) missing")
        failed = True
    if failed:
        return 1
    print("Fault tolerance test passed successfully!")
    return 0


def main(argv=None) -> int:
    return run(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
