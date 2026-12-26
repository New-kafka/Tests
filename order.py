"""Order guarantee test (per key, per consumer).

For each of KEY_SIZE keys, push TEST_SIZE messages whose value is the per-key sequence
number 0..TEST_SIZE-1, in order. Every subscriber must see strictly increasing sequence
numbers for each key, because a single consumer pops a key's queue in FIFO order.

Global order across several consumers is not asserted: two consumers can hand their
messages to the collector in a different order than they were popped, so that check would
produce false positives.

Isolation: keys carry a random run id. The queue is shared, so any message whose key is not
from this run is reported as a stray and fails the test.

A repeated sequence number (same subscriber, same key, same seq) is a duplicate from a
retried push: it is counted and reported, not treated as an order violation. A sequence
number that goes backwards is a violation.

All callbacks feed one queue.Queue that a single collector thread drains, so validation
state is never touched by more than one thread.

Exit 0 when there are no order violations, strays or missing messages, 1 otherwise.
"""

import argparse
import queue
import sys
import threading
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python-client"))

from client import QueueClient, QueueError  # noqa: E402


def key_name(run_id: str, index: int) -> str:
    return f"order-{run_id}-key-{index}"


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=None, help="server URL (default: $QMS_URL or http://localhost:8000)")
    parser.add_argument("--test-size", type=int, default=1000, help="messages pushed per key")
    parser.add_argument("--key-size", type=int, default=8, help="number of keys")
    parser.add_argument("--subscribers", type=int, default=4, help="number of concurrent consumers")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds to wait for all messages to drain")
    return parser.parse_args(argv)


def run(args: argparse.Namespace) -> int:
    client = QueueClient(url=args.url)
    run_id = uuid.uuid4().hex[:12]
    our_keys = {key_name(run_id, k) for k in range(args.key_size)}
    expected_total = args.key_size * args.test_size

    events: "queue.Queue[tuple[int, str, bytes]]" = queue.Queue()
    received: Counter = Counter()  # (key, seq) -> times seen, this run only
    last_seq: dict = {}  # (subscriber, key) -> last seq seen by that subscriber
    violations: list = []
    strays: list = []
    duplicates = 0
    total = 0
    drained = threading.Event()

    def collector() -> None:
        nonlocal total, duplicates
        while not drained.is_set():
            try:
                sub_id, key, value = events.get(timeout=0.2)
            except queue.Empty:
                continue
            total += 1
            if key not in our_keys:
                strays.append(key)
                continue
            try:
                seq = int(value.decode("utf-8"))
            except ValueError:
                violations.append(f"unparseable value {value!r} for key {key}")
                continue
            prev = last_seq.get((sub_id, key))
            if prev is not None and seq == prev:
                duplicates += 1
                continue
            if prev is not None and seq < prev:
                violations.append(f"subscriber {sub_id}, key {key}: seq {prev} then {seq}")
            last_seq[(sub_id, key)] = seq
            received[(key, seq)] += 1
            if len(received) >= expected_total:
                drained.set()

    def make_callback(sub_id: int):
        def callback(key: str, value: bytes) -> None:
            events.put((sub_id, key, value))

        return callback

    collector_thread = threading.Thread(target=collector, name="collector", daemon=True)
    collector_thread.start()
    for sub_id in range(args.subscribers):
        client.subscribe(make_callback(sub_id), poll_interval=0.05)

    try:
        for seq in range(args.test_size):
            for k in range(args.key_size):
                client.push(key_name(run_id, k), str(seq).encode("utf-8"))
    except QueueError as exc:
        print(f"push failed: {exc}")
        client.close()
        drained.set()
        collector_thread.join()
        return 1

    print(f"run {run_id}: pushed {expected_total} messages, waiting up to {args.timeout:.0f}s for consumers to drain")
    finished = drained.wait(args.timeout)
    client.close()
    drained.set()
    # The collector loop exits within one get() timeout (0.2s) once drained is set.
    collector_thread.join()

    unique = len(received)
    missing = expected_total - unique
    print(
        f"received {total} (unique {unique}/{expected_total}, duplicates {duplicates}, "
        f"missing {missing}, strays {len(strays)})"
    )
    for line in violations[:20]:
        print(f"order violation: {line}")
    if len(violations) > 20:
        print(f"... {len(violations) - 20} more violations")
    if strays:
        stray_keys = Counter(strays)
        print(f"ISOLATION: {len(strays)} message(s) from other runs consumed, keys: {dict(stray_keys.most_common(5))}")
    if not finished:
        print(f"timed out after {args.timeout:.0f}s")

    if violations or missing or strays or not finished:
        print("order test FAILED")
        return 1
    print("order test passed successfully!")
    return 0


def main(argv=None) -> int:
    return run(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
