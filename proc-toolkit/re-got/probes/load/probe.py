"""Read-only machine load probe. Fixture mode uses only the Python stdlib."""
from __future__ import annotations

import argparse
import importlib
import json
import math
import sys
import time
from pathlib import Path


GB = 1024 ** 3
MAX_INPUT_BYTES = 1024 ** 2


class HandledError(Exception):
    def __init__(self, error_class, reason):
        self.error_class = error_class
        self.reason = reason
        super().__init__(reason)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse messages can contain private input values; retain no raw text.
        raise HandledError("schema", "invalid command-line arguments")


def number(value, label, maximum=None):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid or (maximum is not None and value > maximum):
        raise HandledError("schema", f"invalid {label}")
    return value


def read_object(path):
    path = Path(path)
    if any(part.lower().startswith(".env") or part.lower() in (".secrets", "auth.json")
           for part in path.resolve().parts):
        raise HandledError("permission", "restricted input path")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise HandledError("schema", "input exceeds size limit")
        doc = json.loads(raw.decode("utf-8-sig"))
    except PermissionError:
        raise HandledError("permission", "input is not readable") from None
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise HandledError("schema", "input is not a readable JSON object") from None
    if not isinstance(doc, dict):
        raise HandledError("schema", "input must be an object")
    return doc


def load_fixture(fixture, overlay=None):
    merged = read_object(fixture)
    if overlay is not None:
        extra = read_object(overlay)
        expected = merged.get("expected", {})
        if "expected" in extra:
            if not isinstance(expected, dict) or not isinstance(extra["expected"], dict):
                raise HandledError("schema", "expected must be an object")
            extra["expected"] = {**expected, **extra["expected"]}
        merged.update(extra)
    return merged


def check_deadline(deadline):
    if time.monotonic() >= deadline:
        raise HandledError("timeout", "load collection exceeded timeout")


def process_rows(records, deadline):
    if not isinstance(records, list):
        raise HandledError("schema", "processes must be a list")
    rows = []
    for record in records:
        check_deadline(deadline)
        if (not isinstance(record, dict)
                or any(type(record.get(key)) is not int or record[key] < 0 for key in ("pid", "ppid"))
                or not isinstance(record.get("name"), str)):
            raise HandledError("schema", "invalid process identity")
        row = {key: record[key] for key in ("pid", "ppid", "name")}
        for key in ("cpu_pct", "ram_gb"):
            value = record.get(key)
            row[key] = None if value is None else number(value, f"process {key}")
        rows.append(row)
    return rows


def live_load(deadline):
    try:
        psutil = importlib.import_module("psutil")
    except ImportError:
        raise HandledError("schema", "psutil unavailable; live mode requires existing psutil") from None
    if deadline - time.monotonic() < .5:
        raise HandledError("timeout", "timeout budget cannot fit 0.5s live sampling")
    primed, denied, incomplete = [], 0, False
    gone = (psutil.NoSuchProcess, psutil.ZombieProcess)
    # Reserve the host interval and final reads; expensive parent/name lookups
    # are needed only for the union of the two top-ten lists.
    prime_deadline = time.monotonic() + (deadline - time.monotonic() - .5) * .4
    try:
        for process in psutil.process_iter():
            if time.monotonic() >= prime_deadline:
                incomplete = True
                break
            try:
                process.cpu_percent(interval=None)
                primed.append(process)
            except gone:
                continue
            except psutil.AccessDenied:
                denied += 1
        cpu = psutil.cpu_percent(interval=.5)
        ram = psutil.virtual_memory().available / GB
    except psutil.AccessDenied:
        raise HandledError("permission", "host load read access denied") from None
    rows = []
    owners = {}
    for process in primed:
        if time.monotonic() >= deadline:
            incomplete = True
            break
        try:
            rows.append({
                "pid": process.pid, "ppid": None,
                "name": None, "cpu_pct": process.cpu_percent(interval=None),
                "ram_gb": process.memory_info().rss / GB,
            })
            owners[process.pid] = process
        except gone:
            continue
        except psutil.AccessDenied:
            denied += 1
    candidates = {}
    for key in ("cpu_pct", "ram_gb"):
        for row in sorted(rows, key=lambda item: (-item[key], item["pid"]))[:10]:
            candidates[row["pid"]] = row
    for pid, row in candidates.items():
        if time.monotonic() >= deadline:
            incomplete = True
            break
        try:
            row["name"] = owners[pid].name()
            row["ppid"] = owners[pid].ppid()
        except gone:
            incomplete = True
        except psutil.AccessDenied:
            denied += 1
    incomplete = incomplete or time.monotonic() >= deadline
    return {"cpu_pct": cpu, "ram_free_gb": ram, "processes": rows}, denied, incomplete


def envelope(source, started, error_class=None, evidence=None, suspects=None, ok=True):
    return {
        "probe": "load", "ok": ok, "error_class": error_class,
        "suspects": suspects or [], "evidence": evidence or [],
        "meta": {"elapsed_ms": max(0, int((time.monotonic() - started) * 1000)), "source": source},
    }


def collect(source, fixture, overlay, timeout_ms):
    started = time.monotonic()
    deadline = started + timeout_ms / 1000
    try:
        denied, hang_ms, incomplete = 0, 0, False
        if source == "live":
            load, denied, incomplete = live_load(deadline)
            records = load["processes"]
        else:
            doc = load_fixture(fixture, overlay)
            load = doc.get("load")
            if not isinstance(load, dict):
                raise HandledError("schema", "load must be an object")
            records = load.get("processes", doc.get("processes", []))
            hang_ms = number(doc.get("hang_ms", 0), "hang_ms")
        cpu = number(load.get("cpu_pct"), "cpu_pct", maximum=100)
        ram = number(load.get("ram_free_gb"), "ram_free_gb")
        rows = records if source == "live" else process_rows(records, deadline)
        top = lambda key: sorted(rows, key=lambda row: (
            row[key] is None, -(row[key] or 0), row["pid"], row["name"] or ""))[:10]
        compact = lambda value: json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        evidence = [f"cpu_pct={cpu:g}", f"ram_free_gb={ram:g}",
                    "top_cpu=" + compact(top("cpu_pct")), "top_ram=" + compact(top("ram_gb"))]
        reasons = []
        if cpu >= 90 or ram < 5:
            reasons.append("machine load pressure: cpu_pct>=90 or ram_free_gb<5")
        if hang_ms > timeout_ms:
            reasons.append("fixture hang_ms exceeds timeout_ms; no sleep performed")
        if incomplete:
            reasons.append("live process sampling exceeded timeout; rankings are partial")
            evidence.append("process_coverage=partial")
        suspects = [{"pid": None, "port": None, "name": None, "score": .5,
                     "reason": "; ".join(reasons)}] if reasons else []
        error_class = "timeout" if reasons else None
        if denied:
            evidence.append(f"processes_access_denied={denied}")
            error_class = "permission"
        if source == "fixture":
            check_deadline(deadline)
        return envelope(source, started, error_class, evidence, suspects)
    except HandledError as exc:
        return envelope(source, started, exc.error_class, [exc.reason])
    except PermissionError:
        return envelope(source, started, "permission", ["load read access denied"])


def arguments(argv):
    parser = Parser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixture", type=Path)
    mode.add_argument("--live", action="store_true")
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--timeout-ms", type=int, default=800)
    parser.add_argument("--watch", type=int, help="write 1..120 samples to load.jsonl")
    parser.add_argument("--every", type=float, default=1, help="seconds between sample starts")
    args = parser.parse_args(argv)
    if (args.timeout_ms <= 0 or not math.isfinite(args.every) or args.every <= 0
            or (args.watch is not None and not 1 <= args.watch <= 120)
            or (args.overlay is not None and args.live)):
        raise HandledError("schema", "invalid timeout, watch interval/count, or overlay mode")
    return args


def write_probe(out, result):
    out.mkdir(parents=True, exist_ok=True)
    (out / "probe.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    source = "live" if "--live" in argv else "fixture"
    # Recover --out even after a handled argparse/schema failure.
    out = None
    for index, token in enumerate(argv):
        if token == "--out" and index + 1 < len(argv):
            out = Path(argv[index + 1])
        elif token.startswith("--out="):
            out = Path(token.split("=", 1)[1])
    started, stream = time.monotonic(), None
    try:
        args = arguments(argv)
        out = args.out
        out.mkdir(parents=True, exist_ok=True)
        if args.watch is not None:
            stream = (out / "load.jsonl").open("w", encoding="utf-8")
        for index in range(args.watch or 1):
            sample_start = time.monotonic()
            result = collect(source, args.fixture, args.overlay, args.timeout_ms)
            write_probe(out, result)
            if stream is not None:
                stream.write(json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n")
                stream.flush()
            if index + 1 < (args.watch or 1):
                time.sleep(max(0, args.every - (time.monotonic() - sample_start)))
        code = 0
    except HandledError as exc:
        result = envelope(source, started, exc.error_class, [exc.reason])
        code = 0
    except Exception:
        result = envelope(source, started, "crash", ["probe internal failure"], ok=False)
        code = 1
    finally:
        if stream is not None:
            try:
                stream.close()
            except OSError:
                result = envelope(source, started, "crash", ["probe output close failure"], ok=False)
                code = 1
    try:
        if out is not None:
            write_probe(out, result)
        else:
            print(json.dumps(result, allow_nan=False))
    except OSError:
        print("load probe could not write output", file=sys.stderr)
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
