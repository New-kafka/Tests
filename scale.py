"""Scalability probe: add one producer process per step, each pushing to its own key.

Watch throughput in the cluster monitoring. By default the test waits for operator input
after every step (press enter to add the next producer, e.g. after scaling the cluster up).
With --no-pause the steps run back to back, separated by --step-interval seconds.
The producers are stopped at the end of the run.
"""

import argparse
import multiprocessing
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python-client"))

from client import QueueClient, QueueError  # noqa: E402

REPORT_EVERY = 1000


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=None, help="server URL (default: $QMS_URL or http://localhost:8000)")
    parser.add_argument("--steps", type=int, default=5, help="number of producer processes to add")
    parser.add_argument("--subscribers", type=int, default=4, help="consumers draining the queues")
    parser.add_argument("--step-interval", type=float, default=10.0, help="seconds between steps with --no-pause")
    parser.add_argument("--no-pause", action="store_true", help="do not wait for operator input between steps")
    return parser.parse_args(argv)


def discard(_key: str, _value: bytes) -> None:
    """Consumer callback: the scale test only measures the producer side."""


def push_forever(url: str, key: str) -> None:
    """Runs in a child process. Pushes sequential values to one key until terminated."""
    client = QueueClient(url=url)
    index = 0
    while True:
        try:
            client.push(key, str(index).encode("utf-8"))
        except QueueError as exc:
            print(f"{key}: push failed: {exc}", flush=True)
            time.sleep(1)
            continue
        index += 1
        if index % REPORT_EVERY == 0:
            print(f"{key}: {index} pushed", flush=True)


def run(args: argparse.Namespace) -> int:
    url = args.url or os.environ.get("QMS_URL") or "http://localhost:8000"
    # spawn (not fork) so children start clean regardless of platform defaults.
    ctx = multiprocessing.get_context("spawn")
    client = QueueClient(url=url)
    for _ in range(args.subscribers):
        client.subscribe(discard, poll_interval=0.05)

    workers = []
    try:
        for step in range(1, args.steps + 1):
            worker = ctx.Process(target=push_forever, args=(url, f"scale-key-{step}"), daemon=True)
            worker.start()
            workers.append(worker)
            print(f"step {step}: {len(workers)} producer(s) running")
            if args.no_pause:
                time.sleep(args.step_interval)
            else:
                print("if throughput is capped, scale the cluster up, then press enter for the next step")
                input()
    except KeyboardInterrupt:
        print("interrupted")
    finally:
        for worker in workers:
            worker.terminate()
        for worker in workers:
            worker.join(5)
        client.close()
    return 0


def main(argv=None) -> int:
    return run(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
