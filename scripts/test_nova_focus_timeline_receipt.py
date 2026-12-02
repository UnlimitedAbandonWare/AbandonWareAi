"""Synthetic control tests for nova_focus_timeline_receipt.

All rows are synthetic diagnostic packets of the shape emitted by
NovaFocusService.emitDiagnostic (hash-only identities, no raw text).
"""
import json
import unittest

from scripts import nova_focus_timeline_receipt as receipt


def base_row(stage, **kw):
    row = {
        "stage": stage,
        "outcome": kw.pop("outcome", "ok"),
        "reasonCode": kw.pop("reasonCode", "none"),
        "observedAtMs": kw.pop("observedAtMs", 1000),
        "ownerHash": "hash:own00000001",
        "sessionHash": "hash:ses00000001",
        "serverInstanceHash": "hash:srv00000001",
        "activationHash": "hash:act00000001",
        "requestHash": "hash:req00000001",
        "turnHash": "hash:trn00000001",
        "epoch": 1,
        "currentEpoch": 1,
        "answerVersion": 1,
        "latencyMs": None,
        "renderLatencyMs": None,
        "clockDomain": "server_monotonic",
        "hardwareRenderedObserved": False,
        "evidenceBoundary": "server_boundary",
    }
    row.update(kw)
    return row


def normal_rows():
    return [
        base_row("focus_question_confirmed", latencyMs=None, observedAtMs=1000),
        base_row(
            "focus_snapshot_accepted",
            outcome="accepted",
            captureHash="hash:cap00000001",
            sourceHint="phone",
            clientCaptureClock="browser_monotonic",
            clientCaptureMetrics={
                "cameraReadyMs": 10,
                "frameReadyMs": 5,
                "resizeMs": 3,
                "encodeMs": 20,
                # cameraHeldMs는 opened→release 전체 구간(display-snapshot.js:163)이라
                # frameReady/resize/blackCheck/encode/reencode를 이미 포함한다.
                "cameraHeldMs": 30,
                "encodedChars": 1000,
                "decodedBytes": 750,
            },
            latencyMs=None,
            activationHash=None,
            turnHash=None,
        ),
        base_row("focus_generation_started", outcome="attempted", latencyMs=50),
        base_row("focus_model_attempt", outcome="attempted", latencyMs=60, attempt=1),
        base_row(
            "focus_terminal",
            outcome="success",
            latencyMs=800,
            answerModel={"focus.snapshot.verdict": "parsed", "model": "fake"},
        ),
        base_row(
            "focus_first_visible",
            renderLatencyMs=120,
            latencyMs=920,
            evidenceBoundary="dom_callback_only",
        ),
        base_row(
            "focus_presentation_done",
            renderLatencyMs=180,
            latencyMs=980,
            evidenceBoundary="dom_callback_only",
        ),
    ]


class ReceiptTest(unittest.TestCase):
    def test_normal_turn_full_stages(self):
        result = receipt.build_receipts(normal_rows())
        self.assertEqual(1, len(result["receipts"]))
        r = result["receipts"][0]
        self.assertEqual("hash:req00000001", r["requestHash"])
        self.assertEqual(1, r["epoch"])
        # capture: per-key metrics preserved + ms-only sum (bytes excluded)
        self.assertEqual("browser_monotonic", r["capture"]["clockDomain"])
        self.assertEqual(10 + 30, r["capture"]["captureMs"])
        self.assertEqual("ready_plus_held", r["capture"]["captureMsBasis"])
        self.assertEqual(20, r["capture"]["metrics"]["encodeMs"])
        self.assertNotIn("encodedChars", r["capture"]["metricsMs"])
        # upload: absent in current pipeline -> explicit null + reason
        self.assertIsNone(r["upload"]["ms"])
        self.assertEqual("client_dom_only", r["upload"]["reason"])
        # server generate: terminal minus generation-start boundary
        self.assertEqual("server_monotonic", r["serverGenerate"]["clockDomain"])
        self.assertEqual(800 - 50, r["serverGenerate"]["ms"])
        self.assertEqual(800, r["terminalElapsedMs"])
        self.assertEqual("success", r["serverGenerate"]["outcome"])
        # render: both landmarks, dom-callback evidence boundary kept
        self.assertEqual(120, r["render"]["firstVisibleMs"])
        self.assertEqual(180, r["render"]["presentationDoneMs"])
        self.assertEqual("dom_callback_only", r["render"]["evidenceBoundary"])
        # bytes + answerModel
        self.assertEqual({"encodedChars": 1000, "decodedBytes": 750}, r["bytes"])
        self.assertEqual("parsed", r["answerModel"]["focus.snapshot.verdict"])
        # same-domain server span is allowed; cross-domain total is never summed
        self.assertEqual(750 + 180, r["serverSpanMs"])
        self.assertIsNone(r["e2eMs"])
        self.assertEqual("mixed_clock_domains_no_sum", r["e2eReason"])

    def test_capture_missing_marks_null_with_reason(self):
        rows = [r for r in normal_rows() if r["stage"] != "focus_snapshot_accepted"]
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertIsNone(r["capture"]["captureMs"])
        self.assertEqual("not_reported", r["capture"]["reason"])
        self.assertEqual({"encodedChars": None, "decodedBytes": None}, r["bytes"])
        self.assertIsNone(r["upload"]["ms"])

    def test_duplicate_snapshot_rows_not_double_counted(self):
        rows = normal_rows()
        dup = dict(rows[1])
        dup["observedAtMs"] = 1100
        rows.insert(2, dup)
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual(10 + 30, r["capture"]["captureMs"])
        self.assertEqual(2, r["snapshotRowCount"])
        self.assertIn("duplicate_snapshot_rows", r["warnings"])

    def test_stale_epoch_rows_never_mix_into_current_receipt(self):
        rows = normal_rows()
        stale = base_row("focus_model_attempt", outcome="attempted", latencyMs=9999,
                         epoch=2, currentEpoch=2, attempt=9)
        rows.append(stale)
        result = receipt.build_receipts(rows)
        self.assertEqual(2, len(result["receipts"]))
        cur = next(r for r in result["receipts"] if r["epoch"] == 1)
        old = next(r for r in result["receipts"] if r["epoch"] == 2)
        self.assertEqual(750, cur["serverGenerate"]["ms"])
        self.assertIsNone(old["serverGenerate"]["ms"])
        self.assertEqual("no_terminal", old["serverGenerate"]["reason"])
        self.assertIn("same_request_multiple_epochs", result["warnings"])

    def test_cancelled_terminal_preserves_outcome(self):
        rows = [r for r in normal_rows()
                if r["stage"] not in ("focus_first_visible", "focus_presentation_done")]
        for row in rows:
            if row["stage"] == "focus_terminal":
                row.update(outcome="cancelled", reasonCode="focus_request_stale",
                           latencyMs=130, answerModel=None)
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual("cancelled", r["serverGenerate"]["outcome"])
        self.assertEqual("focus_request_stale", r["serverGenerate"]["reasonCode"])
        self.assertEqual(130 - 50, r["serverGenerate"]["ms"])
        self.assertEqual(130, r["terminalElapsedMs"])
        self.assertIsNone(r["render"]["firstVisibleMs"])
        self.assertEqual("not_reported", r["render"]["reason"])
        self.assertIsNone(r["answerModel"])

    def test_upload_round_trip_linked_when_metric_present(self):
        rows = normal_rows()
        rows[1]["clientCaptureMetrics"]["uploadRoundTripMs"] = 240
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual(240, r["upload"]["ms"])
        self.assertEqual("linked", r["upload"]["reason"])
        self.assertEqual("browser_monotonic", r["upload"]["clockDomain"])
        # upload ms is client-domain and never enters serverSpanMs
        self.assertEqual(750 + 180, r["serverSpanMs"])

    def test_capture_ms_uses_ready_plus_held_not_stage_sum(self):
        # cameraHeldMs(opened→release)는 내부 단계를 이미 포함 — 이중 합산 금지
        rows = normal_rows()
        rows[1]["clientCaptureMetrics"] = {
            "cameraReadyMs": 100, "frameReadyMs": 50, "resizeMs": 10,
            "blackCheckMs": 5, "encodeMs": 30, "cameraHeldMs": 120,
        }
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual(220, r["capture"]["captureMs"])
        self.assertEqual("ready_plus_held", r["capture"]["captureMsBasis"])
        # per-stage 값은 breakdown으로만 유지
        self.assertEqual(50, r["capture"]["metricsMs"]["frameReadyMs"])
        self.assertEqual(120, r["capture"]["metricsMs"]["cameraHeldMs"])

    def test_capture_ms_falls_back_to_stage_sum_without_held(self):
        # cameraHeldMs 부재 시 cameraReadyMs + 내부 단계 합으로 폴백
        rows = normal_rows()
        rows[1]["clientCaptureMetrics"] = {
            "cameraReadyMs": 100, "frameReadyMs": 50, "resizeMs": 10,
            "blackCheckMs": 5, "encodeMs": 30,
        }
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual(100 + 50 + 10 + 5 + 30, r["capture"]["captureMs"])
        self.assertEqual("stage_sum_fallback", r["capture"]["captureMsBasis"])

    def test_dual_source_snapshots_preserved_not_duplicate(self):
        # DUAL(phone+watch)은 정상 2 source — duplicate로 묶이면 안 된다
        rows = normal_rows()
        watch = dict(rows[1])
        watch["sourceHint"] = "watch"
        watch["captureHash"] = "hash:cap00000002"
        watch["clientCaptureMetrics"] = {
            "cameraReadyMs": 40, "frameReadyMs": 20, "encodeMs": 15,
            "cameraHeldMs": 60, "encodedChars": 500, "decodedBytes": 375,
        }
        rows.insert(2, watch)
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual(2, r["snapshotRowCount"])
        self.assertNotIn("duplicate_snapshot_rows", r["warnings"])
        by_src = r["captureBySource"]
        self.assertEqual({"phone", "watch"}, set(by_src))
        self.assertEqual(10 + 30, by_src["phone"]["captureMs"])
        self.assertEqual(40 + 60, by_src["watch"]["captureMs"])
        self.assertEqual({"encodedChars": 500, "decodedBytes": 375},
                         by_src["watch"]["bytes"])
        self.assertEqual("hash:cap00000002", by_src["watch"]["captureHash"])

    def test_true_duplicate_same_source_and_hash_still_warns(self):
        rows = normal_rows()
        dup = dict(rows[1])  # 같은 sourceHint + 같은 captureHash = 진짜 중복
        dup["observedAtMs"] = 1100
        rows.insert(2, dup)
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual(2, r["snapshotRowCount"])
        self.assertIn("duplicate_snapshot_rows", r["warnings"])
        self.assertEqual(["phone"], list(r["captureBySource"]))

    def test_server_generate_needs_generation_start_boundary(self):
        # 경계 row 있음: terminal - focus_generation_started
        r = receipt.build_receipts(normal_rows())["receipts"][0]
        self.assertEqual(750, r["serverGenerate"]["ms"])
        self.assertIsNone(r["serverGenerate"]["reason"])
        # 경계 row 없음: 생성시간은 null + reason, 누적값은 terminalElapsedMs로만
        rows = [x for x in normal_rows()
                if x["stage"] != "focus_generation_started"]
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertIsNone(r["serverGenerate"]["ms"])
        self.assertEqual("no_generate_start_boundary",
                         r["serverGenerate"]["reason"])
        self.assertEqual(800, r["terminalElapsedMs"])
        self.assertEqual("success", r["serverGenerate"]["outcome"])
        # serverSpanMs는 생성시간이 없으면 합산하지 않는다
        self.assertIsNone(r["serverSpanMs"])


class MaskedInputTest(unittest.TestCase):
    def test_masked_source_and_capture_identity_are_hashable_stable(self):
        rows = normal_rows()
        rows[1]["sourceHint"] = {"present": True, "hash12": "source-one"}
        rows[1]["captureHash"] = {"present": True, "hash12": "capture-one"}
        duplicate = dict(rows[1], sourceHint={"hash12": "source-one", "present": True})
        rows.insert(2, duplicate)
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual(1, len(r["captureBySource"]))
        self.assertIn("duplicate_snapshot_rows", r["warnings"])
        self.assertEqual(40, r["capture"]["captureMs"])
        self.assertIsNone(r["upload"]["ms"])
        self.assertIsNone(r["e2eMs"])
        self.assertTrue(next(iter(r["captureBySource"])).startswith("masked:"))

    def test_distinct_masked_sources_remain_separate(self):
        rows = normal_rows()
        rows[1]["sourceHint"] = {"present": True, "hash12": "source-one"}
        other = dict(rows[1], sourceHint={"present": True, "hash12": "source-two"})
        rows.insert(2, other)
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertEqual(2, len(r["captureBySource"]))
        self.assertNotIn("duplicate_snapshot_rows", r["warnings"])

    def test_missing_camera_ready_is_not_imputed_zero(self):
        rows = normal_rows()
        del rows[1]["clientCaptureMetrics"]["cameraReadyMs"]
        r = receipt.build_receipts(rows)["receipts"][0]
        self.assertIsNone(r["capture"]["captureMs"])
        self.assertEqual("missing_camera_ready", r["capture"]["captureMsBasis"])
        self.assertEqual(30, r["capture"]["metricsMs"]["cameraHeldMs"])


class IoTest(unittest.TestCase):
    def test_jsonl_and_json_inputs_and_no_raw_text(self):
        import io
        import tempfile
        import pathlib
        rows = normal_rows()
        with tempfile.TemporaryDirectory() as tmp:
            jl = pathlib.Path(tmp) / "rows.jsonl"
            jl.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            via_jsonl = receipt.load_rows(str(jl))
            js = pathlib.Path(tmp) / "rows.json"
            js.write_text(json.dumps(rows), encoding="utf-8")
            via_json = receipt.load_rows(str(js))
            env = pathlib.Path(tmp) / "env.json"
            env.write_text(json.dumps({"events": [{"packet": r} for r in rows]}),
                           encoding="utf-8")
            via_env = receipt.load_rows(str(env))
        self.assertEqual(len(rows), len(via_jsonl))
        self.assertEqual(len(rows), len(via_json))
        self.assertEqual(len(rows), len(via_env))
        result = receipt.build_receipts(via_jsonl)
        self.assertIsNotNone(result["runId"])
        self.assertEqual(len(rows), result["inputRowCount"])


if __name__ == "__main__":
    unittest.main()
