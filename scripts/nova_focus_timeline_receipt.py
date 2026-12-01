"""Nova Focus stage-ms receipt: join one request's diagnostic rows into a
per-segment ms receipt (capture / upload / server generate / render).

Input: JSON or JSONL file of NovaFocusService diagnostic packets (the map
passed to DebugEventStore.emit — hash-only identities, never raw text).
Accepted shapes: a top-level list of rows, JSONL (one row per line), or an
envelope {"events": [...]} / {"rows": [...]} where each element is either the
row itself or {"packet": row}.

Output: JSON receipt document + optional TSV table. clockDomain values
(browser_monotonic vs server_monotonic) are kept per segment and are never
summed together; only the same-domain server span is added.

Usage:
    python -B scripts/nova_focus_timeline_receipt.py <rows.jsonl|rows.json>
        [--out receipt.json] [--tsv receipt.tsv]
"""
import hashlib
import json
import math
import sys
from datetime import datetime, timezone

SCHEMA = "awx.nova-focus-timeline-receipt.v1"

CAPTURE_MS_KEYS = (
    "cameraReadyMs", "frameReadyMs", "resizeMs", "blackCheckMs",
    "encodeMs", "reencodeMs", "cameraHeldMs",
)
BYTE_KEYS = ("encodedChars", "decodedBytes")
UPLOAD_MS_KEY = "uploadRoundTripMs"  # reserved seam; currently client_dom_only


def _unwrap(element):
    """Extract the diagnostic packet from common envelopes.

    Real `logs/debug-events.ndjson` lines are serialized DebugEvent records:
    the packet lives under ``data`` (message="[AWX][nova-focus] <stage>").
    Synthetic fixtures may use ``{"packet": row}`` or the row itself.
    """
    if isinstance(element, dict):
        for key in ("packet", "data"):
            inner = element.get(key)
            if isinstance(inner, dict) and "stage" in inner:
                return inner
    return element


def load_rows(path):
    """Load diagnostic rows from JSON (list/envelope) or JSONL text."""
    with open(path, "rb") as fh:
        raw = fh.read()
    text = raw.decode("utf-8-sig")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        doc = None
    if doc is None:
        rows = []
        for line in text.splitlines():
            line = line.strip()
            if line:
                rows.append(_unwrap(json.loads(line)))
        return rows
    if isinstance(doc, list):
        return [_unwrap(e) for e in doc]
    if isinstance(doc, dict):
        for key in ("rows", "events", "packets"):
            if isinstance(doc.get(key), list):
                return [_unwrap(e) for e in doc[key]]
        if "stage" in doc:
            return [doc]
    raise ValueError("unrecognized input shape")


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _duration(value):
    value = _num(value)
    try:
        return value if value is not None and value >= 0 and math.isfinite(value) else None
    except OverflowError:
        return None


def _identity_key(value):
    """Keep masked JSON identities opaque, stable and usable as mapping keys."""
    if isinstance(value, (dict, list)):
        raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return "masked:" + hashlib.sha256(raw).hexdigest()[:16]
    return value


def _first(rows, stage):
    return next((r for r in rows if r.get("stage") == stage), None)


def _terminal_conflict(rows):
    """Repeated copies may agree; competing terminals have no first winner."""
    terminals = [r for r in rows if r.get("stage") == "focus_terminal"]
    if len(terminals) < 2:
        return None
    identity = ("ownerHash", "sessionHash", "serverInstanceHash", "activationHash",
                "turnHash", "answerVersion", "epoch", "currentEpoch")
    observation = ("latencyMs", "outcome", "reasonCode", "answerModel", "clockDomain",
                   "evidenceBoundary", "hardwareRenderedObserved")
    def signatures(keys):
        return {json.dumps([r.get(k) for k in keys], sort_keys=True,
                           separators=(",", ":"), default=str) for r in terminals}
    if len(signatures(identity)) > 1:
        return "terminal_identity_conflict"
    if len(signatures(observation)) > 1:
        return "terminal_observation_conflict"
    return None


def _render_landmark(rows, stage, terminal, warnings):
    """A DOM callback is timing evidence only for that terminal output.

    requestHash/epoch grouping alone cannot distinguish retired activations,
    turns or answer revisions. Missing identity is unknown, never a wildcard.
    first_useful_visible remains browser-only: the server receipt API does not
    accept it, so it must not be inferred from first_visible or done.
    """
    keys = ("ownerHash", "sessionHash", "serverInstanceHash", "activationHash",
            "turnHash", "answerVersion", "currentEpoch")
    for row in rows:
        if row.get("stage") != stage:
            continue
        reason = None
        if any(row.get(k) is None or terminal.get(k) is None for k in keys):
            reason = "render_identity_missing"
        elif any(type(row[k]) is not type(terminal[k]) or row[k] != terminal[k]
                 for k in keys):
            reason = "render_identity_mismatch"
        elif row.get("currentEpoch") != row.get("epoch"):
            reason = "render_identity_mismatch"
        elif row.get("clockDomain") != "server_monotonic" or terminal.get("clockDomain") != "server_monotonic":
            reason = "render_clock_domain_mismatch"
        elif row.get("evidenceBoundary") != "dom_callback_only":
            reason = "render_boundary_unconfirmed"
        else:
            if _duration(row.get("renderLatencyMs")) is None:
                reason = "render_latency_invalid"
        if reason is None:
            return row
        if reason not in warnings:
            warnings.append(reason)
    return None


def _capture_entry(row):
    """Per-source capture segment. cameraHeldMs(display-snapshot.js:163)는
    opened→release 전체 구간이라 frameReady~reencode를 이미 포함한다 — 내부
    단계와 이중 합산하지 않고 ready+held만 더한다. held 부재 시 단계 합 폴백."""
    metrics = row.get("clientCaptureMetrics") or {}
    ms = {k: _num(metrics.get(k)) for k in CAPTURE_MS_KEYS
          if _num(metrics.get(k)) is not None}
    held = _num(metrics.get("cameraHeldMs"))
    if held is not None:
        ready = _num(metrics.get("cameraReadyMs"))
        capture_ms = ready + held if ready is not None else None
        basis = "ready_plus_held" if ready is not None else "missing_camera_ready"
    elif ms:
        capture_ms = sum(ms.values())
        basis = "stage_sum_fallback"
    else:
        capture_ms, basis = None, None
    return {
        "captureHash": row.get("captureHash"),
        "metrics": dict(metrics),
        "metricsMs": ms,
        "captureMs": capture_ms,
        "captureMsBasis": basis,
        "bytes": {k: _num(metrics.get(k)) for k in BYTE_KEYS},
        "uploadMs": _num(metrics.get(UPLOAD_MS_KEY)),
    }


def _receipt(request_hash, epoch, group, warnings):
    receipt = {
        "requestHash": request_hash,
        "epoch": epoch,
        "stages": [r.get("stage") for r in group],
        "capture": {"clockDomain": "browser_monotonic", "captureMs": None,
                    "captureMsBasis": None,
                    "metrics": {}, "metricsMs": {}, "reason": "not_reported"},
        "captureBySource": {},
        "upload": {"clockDomain": "browser_monotonic", "ms": None,
                   "reason": "client_dom_only"},
        "serverGenerate": {"clockDomain": "server_monotonic", "ms": None,
                           "outcome": None, "reasonCode": None,
                           "reason": "no_terminal"},
        "render": {"clockDomain": "server_monotonic",
                   "evidenceBoundary": "dom_callback_only",
                   "firstVisibleMs": None, "presentationDoneMs": None,
                   "reason": "not_reported"},
        "bytes": {"encodedChars": None, "decodedBytes": None},
        "answerModel": None,
        "captureHash": None,
        "snapshotRowCount": 0,
        "turnHash": None,
        "terminalElapsedMs": None,
        "serverSpanMs": None,
        "e2eMs": None,
        "e2eReason": "mixed_clock_domains_no_sum",
        "warnings": warnings,
    }

    conflict = _terminal_conflict(group)
    if conflict is not None:
        # A requestHash/epoch collision cannot choose a turn, outcome, model or
        # timing by input order. Keep the group explicitly unknown, even when
        # each competing terminal has internally consistent start/render rows.
        receipt["warnings"].append(conflict)
        for segment in ("capture", "upload", "serverGenerate", "render"):
            receipt[segment]["reason"] = conflict
        receipt["e2eReason"] = conflict
        receipt["snapshotRowCount"] = sum(r.get("stage") == "focus_snapshot_accepted" for r in group)
        return receipt

    snapshots = [r for r in group if r.get("stage") == "focus_snapshot_accepted"]
    receipt["snapshotRowCount"] = len(snapshots)
    # 진짜 중복은 같은 sourceHint+같은 captureHash뿐(NovaFocusState.java:402-405
    # captureId:slot+content digest) — DUAL phone/watch는 정상 2 source다.
    seen_keys = set()
    for row in snapshots:
        key = (_identity_key(row.get("sourceHint")) or "unknown",
               _identity_key(row.get("captureHash")))
        if key in seen_keys:
            receipt["warnings"].append("duplicate_snapshot_rows")
            break
        seen_keys.add(key)
    by_source = {}
    for row in snapshots:
        src = _identity_key(row.get("sourceHint")) or "unknown"
        prev = by_source.get(src)
        if prev is None or len(row.get("clientCaptureMetrics") or {}) > \
                len(prev.get("clientCaptureMetrics") or {}):
            by_source[src] = row
    if snapshots:
        best = max(snapshots, key=lambda r: len(r.get("clientCaptureMetrics") or {}))
        receipt["captureHash"] = best.get("captureHash")
        receipt["captureBySource"] = {
            src: _capture_entry(row) for src, row in by_source.items()}
        metrics = best.get("clientCaptureMetrics") or {}
        if metrics:
            entry = _capture_entry(best)
            receipt["capture"]["reason"] = None
            receipt["capture"]["metrics"] = entry["metrics"]
            receipt["capture"]["metricsMs"] = entry["metricsMs"]
            receipt["capture"]["captureMs"] = entry["captureMs"]
            receipt["capture"]["captureMsBasis"] = entry["captureMsBasis"]
            for key in BYTE_KEYS:
                receipt["bytes"][key] = entry["bytes"][key]
            if entry["uploadMs"] is not None:
                receipt["upload"]["ms"] = entry["uploadMs"]
                receipt["upload"]["reason"] = "linked"

    terminal = _first(group, "focus_terminal")
    if terminal is not None:
        # latencyMs는 질문확정→해당 row 누적(NovaFocusService.java:63,87)이라
        # 생성시간은 focus_generation_started(:606) 경계와의 차이로만 계산한다.
        elapsed = _duration(terminal.get("latencyMs"))
        receipt["terminalElapsedMs"] = elapsed
        # Generation begins before the answer revision exists. Bind its stable
        # request/turn scope, while render landmarks additionally bind revision.
        scope_keys = ("ownerHash", "sessionHash", "serverInstanceHash", "activationHash", "turnHash")
        starts = [r for r in group if r.get("stage") == "focus_generation_started"]
        valid_starts = [r for r in starts if all(r.get(k) is not None and type(r[k]) is type(terminal.get(k)) and r[k] == terminal[k] for k in scope_keys)
                        and r.get("currentEpoch") == r.get("epoch") == terminal.get("currentEpoch") == terminal.get("epoch")
                        and r.get("clockDomain") == terminal.get("clockDomain") == "server_monotonic"]
        if len(valid_starts) != len(starts):
            receipt["warnings"].append("generation_identity_mismatch")
        gen_started = valid_starts[0] if valid_starts else None
        boundary = (_duration(gen_started.get("latencyMs"))
                    if gen_started is not None else None)
        ms = (elapsed - boundary
              if elapsed is not None and boundary is not None and elapsed >= boundary else None)
        if ms is not None:
            reason = None
        elif starts and gen_started is None:
            reason = "generation_identity_unconfirmed"
        elif gen_started is None:
            reason = "no_generate_start_boundary"
        elif elapsed is not None and boundary is not None and elapsed < boundary:
            reason = "invalid_latency_order"
        else:
            reason = "missing_latency_ms"
        receipt["serverGenerate"].update(
            ms=ms,
            outcome=terminal.get("outcome"),
            reasonCode=terminal.get("reasonCode"),
            reason=reason)
        receipt["answerModel"] = terminal.get("answerModel")
        receipt["turnHash"] = terminal.get("turnHash")

    first_visible = done = None
    if terminal is not None:
        first_visible = _render_landmark(group, "focus_first_visible", terminal, receipt["warnings"])
        done = _render_landmark(group, "focus_presentation_done", terminal, receipt["warnings"])
    else:
        # A streaming/partial capture can contain a valid DOM observation before
        # its terminal row arrives. Preserve that observation under its own full
        # identity; it still cannot produce a server span or end-to-end success.
        render_rows = [r for r in group if r.get("stage") in ("focus_first_visible", "focus_presentation_done")]
        anchor = next((r for r in render_rows
                       if _render_landmark([r], r["stage"], r, receipt["warnings"]) is not None), None)
        if render_rows:
            receipt["render"]["reason"] = "terminal_not_reported"
        if anchor is not None:
            first_visible = _render_landmark(group, "focus_first_visible", anchor, receipt["warnings"])
            done = _render_landmark(group, "focus_presentation_done", anchor, receipt["warnings"])
    if first_visible is not None or done is not None:
        if terminal is not None:
            receipt["render"]["reason"] = None
        if first_visible is not None:
            receipt["render"]["firstVisibleMs"] = _num(first_visible.get("renderLatencyMs"))
            receipt["render"]["evidenceBoundary"] = first_visible.get("evidenceBoundary")
        if done is not None:
            receipt["render"]["presentationDoneMs"] = _num(done.get("renderLatencyMs"))
            receipt["render"]["evidenceBoundary"] = done.get("evidenceBoundary")

    # Only same-domain (server_monotonic) segments may be summed.
    gen = receipt["serverGenerate"]["ms"]
    render = receipt["render"]["presentationDoneMs"]
    if gen is not None and render is not None:
        receipt["serverSpanMs"] = _duration(gen + render)
        if receipt["serverSpanMs"] is None:
            receipt["warnings"].append("server_span_invalid")
    return receipt


def build_receipts(rows):
    """Group request-scoped rows by (requestHash, epoch) and build receipts."""
    groups = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        request_hash = row.get("requestHash")
        if request_hash is None:
            continue  # session-level rows (e.g. focus_started) join no request
        groups.setdefault((request_hash, row.get("epoch")), []).append(row)

    warnings = []
    epochs_by_request = {}
    for request_hash, epoch in groups:
        epochs_by_request.setdefault(request_hash, set()).add(epoch)
    if any(len(v) > 1 for v in epochs_by_request.values()):
        warnings.append("same_request_multiple_epochs")

    receipts = [
        _receipt(request_hash, epoch, group, [])
        for (request_hash, epoch), group in groups.items()
    ]
    receipts.sort(key=lambda r: (str(r["requestHash"]), str(r["epoch"])))
    payload = json.dumps(rows, sort_keys=True, default=str).encode("utf-8")
    return {
        "schema": SCHEMA,
        "runId": "%s-%s" % (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
            hashlib.sha256(payload).hexdigest()[:8]),
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "inputRowCount": len(rows),
        "requestCount": len(receipts),
        "warnings": warnings,
        "receipts": receipts,
    }


def _cell(value):
    return "" if value is None else str(value)


def to_tsv(result):
    head = ["requestHash", "epoch", "captureMs", "uploadMs", "serverMs",
            "firstVisibleMs", "presentationDoneMs", "serverSpanMs",
            "decodedBytes", "encodedChars", "outcome", "reasonCode"]
    lines = ["\t".join(head)]
    for r in result["receipts"]:
        lines.append("\t".join([
            _cell(r["requestHash"]), _cell(r["epoch"]),
            _cell(r["capture"]["captureMs"]), _cell(r["upload"]["ms"]),
            _cell(r["serverGenerate"]["ms"]),
            _cell(r["render"]["firstVisibleMs"]),
            _cell(r["render"]["presentationDoneMs"]),
            _cell(r["serverSpanMs"]),
            _cell(r["bytes"]["decodedBytes"]), _cell(r["bytes"]["encodedChars"]),
            _cell(r["serverGenerate"]["outcome"]),
            _cell(r["serverGenerate"]["reasonCode"]),
        ]))
    return "\n".join(lines) + "\n"


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    path = argv[0]
    out = tsv_path = None
    it = iter(argv[1:])
    for arg in it:
        if arg == "--out":
            out = next(it)
        elif arg == "--tsv":
            tsv_path = next(it)
    result = build_receipts(load_rows(path))
    text = json.dumps(result, indent=2, ensure_ascii=False, default=str)
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)
    if tsv_path:
        with open(tsv_path, "w", encoding="utf-8") as fh:
            fh.write(to_tsv(result))
    print("runId=%s requests=%d rows=%d warnings=%s" % (
        result["runId"], result["requestCount"], result["inputRowCount"],
        result["warnings"] or "none"), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
