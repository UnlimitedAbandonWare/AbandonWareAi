"""Synthetic contracts only: no devices, servers or provider calls."""
import hashlib
from pathlib import Path
import sys
import unittest

# [WHY 2026-10-25] `python -B -m unittest <path>` from the repo root imports
# [WHY 2026-10-25] this file as a namespace-package member, so the test's own
# [WHY 2026-10-25] directory never lands on sys.path; insert it and the repo
# [WHY 2026-10-25] root from __file__ so the imports below work under every
# [WHY 2026-10-25] documented invocation (04a006d9 wave5 convention).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))      # sibling modules

import audit


def row(stage, **values):
    result = dict(stage=stage, serverInstanceHash='hash:s', ownerHash='hash:o',
                  sessionHash='hash:sess', requestHash='hash:r', epoch=1,
                  clockDomain='server_monotonic', outcome='success')
    result.update(values)
    return result


def entries(rows):
    return [('synthetic.ndjson', i, r) for i, r in enumerate(rows, 1)]


class AuditTest(unittest.TestCase):
    def test_generation_excludes_pre_generation_offset(self):
        r = audit.analyze(entries([row('focus_generation_started', latencyMs=400),
                                  row('focus_terminal', latencyMs=1400)]))['turns'][0]
        self.assertEqual(1000, r['generationMs'])
        self.assertEqual(400, r['confirmedToGenerationMs'])
        self.assertIsNone(r['e2eMs'])

    def test_missing_is_null_not_zero(self):
        r = audit.analyze(entries([row('focus_terminal', latencyMs=1400)]))['turns'][0]
        self.assertIsNone(r['generationMs'])
        self.assertIsNone(r['captureMs'])
        self.assertIsNone(r['uploadMs'])

    def test_redacted_known_clock_and_source_objects(self):
        clock = dict(present=True, len=16,
                     hash12=hashlib.sha256(b'server_monotonic').hexdigest()[:12])
        r = audit.analyze(entries([row('focus_generation_started', latencyMs=1, clockDomain=clock),
            row('focus_terminal', latencyMs=11, clockDomain=clock),
            row('focus_snapshot_accepted', sourceHint=dict(hash12='opaque'),
                clientCaptureClock='browser_monotonic',
                clientCaptureMetrics=dict(cameraReadyMs=20, cameraHeldMs=50, encodeMs=30))]))['turns'][0]
        self.assertEqual(10, r['generationMs'])
        self.assertEqual(70, r['captureMs'])

    def test_epoch_and_server_never_mix(self):
        r = audit.analyze(entries([row('focus_generation_started', latencyMs=1),
            row('focus_terminal', latencyMs=100, epoch=2),
            row('focus_terminal', latencyMs=200, serverInstanceHash='hash:other')]))
        self.assertEqual(3, len(r['turns']))
        self.assertTrue(all(t['generationMs'] is None for t in r['turns']))

    def test_negative_or_mixed_clocks_are_rejected(self):
        for end, clock in [(9, 'server_monotonic'), (20, 'browser_monotonic')]:
            r = audit.analyze(entries([row('focus_generation_started', latencyMs=10),
                row('focus_terminal', latencyMs=end, clockDomain=clock)]))['turns'][0]
            self.assertIsNone(r['generationMs'])

    def test_duplicate_terminal_is_ambiguous(self):
        r = audit.analyze(entries([row('focus_generation_started', latencyMs=1),
            row('focus_terminal', latencyMs=10), row('focus_terminal', latencyMs=15)]))['turns'][0]
        self.assertIsNone(r['generationMs'])
        self.assertIn('duplicate_focus_terminal', r['warnings'])

    def test_dom_receipt_never_proves_hardware(self):
        r = audit.analyze(entries([row('focus_first_visible', renderLatencyMs=500),
            row('focus_presentation_done', renderLatencyMs=12000)]))['turns'][0]
        self.assertEqual(11500, r['firstVisibleToDoneMs'])
        self.assertEqual('NOT_RUN', r['physicalDevice'])

    def test_missing_epoch_stays_unjoined(self):
        r = audit.analyze(entries([row('focus_snapshot_accepted', epoch=None),
                                  row('focus_terminal', latencyMs=1)]))
        self.assertEqual(1, r['unjoinedRows'])

    def test_no_sensitive_fields_in_output(self):
        r = str(audit.analyze(entries([row('focus_terminal', transcript='PRIVATE_FIXTURE',
                     answerModel={'raw': 'PRIVATE_FIXTURE'})])))
        self.assertNotIn('PRIVATE_FIXTURE', r)

    def test_missing_clock_is_distinct_from_missing_elapsed(self):
        r = audit.analyze(entries([row('focus_generation_started', latencyMs=10,
                                      clockDomain='browser_monotonic'),
                                  row('focus_terminal')]))['turns'][0]
        self.assertEqual('clock_not_established', r['unavailable']['focus_generation_started'])
        self.assertEqual('elapsed_not_observed', r['unavailable']['focus_terminal'])


if __name__ == '__main__':
    unittest.main()
