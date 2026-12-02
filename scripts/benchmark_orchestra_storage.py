"""Compare local orchestra JSON receipts with an embedded SQLite receipt store."""

import argparse
import json
import platform
import sqlite3
import sys
from contextlib import closing
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from orchestra_signal import iter_signals, load_signal, write_signal


def percentile(values, p):
    return round(sorted(values)[ceil(len(values) * p) - 1] / 1_000, 2)


def measure(operation, operation_args, samples):
    start = perf_counter_ns()
    result = operation(*operation_args)
    samples.append(perf_counter_ns() - start)
    return result


def sqlite_operations(writer, reader):
    if writer.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
        raise RuntimeError("could not enable SQLite WAL")
    writer.execute("PRAGMA synchronous = NORMAL")
    writer.execute("CREATE TABLE receipt (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")

    def publish(record):
        writer.execute(
            "INSERT INTO receipt VALUES (?, ?)",
            (record["id"], json.dumps(record, ensure_ascii=False)),
        )

    def read(record_id):
        return json.loads(reader.execute(
            "SELECT payload FROM receipt WHERE id = ?", (record_id,),
        ).fetchone()[0])

    def scan():
        return [json.loads(payload) for (payload,) in reader.execute(
            "SELECT payload FROM receipt ORDER BY id",
        )]

    return publish, read, scan


def benchmark(root, count, warmups, scan_repeats):
    store = root / "signals"
    database = root / "receipts.sqlite3"
    expected = []
    samples = {
        backend: {step: [] for step in ("publish", "read_by_id", "scan")}
        for backend in ("json", "sqlite")
    }
    with (
        closing(sqlite3.connect(database, isolation_level=None)) as writer,
        closing(sqlite3.connect(database, isolation_level=None)) as reader,
    ):
        operations = {
            "json": (
                lambda record: write_signal(store, "inbox", "codex", record),
                lambda record_id: load_signal(store, record_id)[0],
                lambda: [record for record, _ in iter_signals(store)],
            ),
            "sqlite": sqlite_operations(writer, reader),
        }
        for index in range(warmups + count):
            # Fixed-width IDs preserve identical ordered scan results in both stores.
            record = {"id": f"{index:012x}", "status": "new", "summary": "x" * 512}
            record_id = record["id"]
            for name in ("json", "sqlite") if index % 2 == 0 else ("sqlite", "json"):
                publish, read, _ = operations[name]
                if index < warmups:
                    publish(record)
                    actual = read(record_id)
                else:
                    measure(publish, (record,), samples[name]["publish"])
                    actual = measure(read, (record_id,), samples[name]["read_by_id"])
                if actual != record:
                    raise RuntimeError(f"{name} point read returned an unexpected record")
            expected.append(record)

        for index in range(scan_repeats + 1):
            for name in ("json", "sqlite") if index % 2 == 0 else ("sqlite", "json"):
                scan = operations[name][2]
                actual = scan() if index == 0 else measure(scan, (), samples[name]["scan"])
                if actual != expected:
                    raise RuntimeError(f"{name} scan did not return the expected ordered records")

    return {
        "records_at_scan": len(expected),
        "latency_us": {
            name: {
                step: {"n": len(values), "p50": percentile(values, 0.5),
                       "p95": percentile(values, 0.95)}
                for step, values in timings.items()
            }
            for name, timings in samples.items()
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--counts", type=int, nargs="+", default=[100, 2000])
    parser.add_argument("--warmups", type=int, default=20)
    parser.add_argument("--scan-repeats", type=int, default=21)
    args = parser.parse_args()
    if any(count < 1 for count in args.counts) or args.warmups < 0 or args.scan_repeats < 1:
        parser.error("counts and scan repetitions must be positive, and warmups nonnegative")

    with TemporaryDirectory(prefix="orchestra-storage-") as temp:
        results = []
        for index, count in enumerate(args.counts):
            root = Path(temp) / str(index)
            root.mkdir()
            results.append(benchmark(root, count, args.warmups, args.scan_repeats))
    print(json.dumps({
        "platform": platform.system(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "sqlite_mode": "WAL, synchronous=NORMAL, one autocommit per record",
        "fixture": {"writers": 1, "readers": 1, "summary_bytes": 512,
                    "warmup_records": args.warmups},
        "results": results,
    }, indent=2))


if __name__ == "__main__":
    sys.exit(main())
