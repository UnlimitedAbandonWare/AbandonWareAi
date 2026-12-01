#!/usr/bin/env python3
"""Unit tests for scripts/mrbd_visual_gate.py (DEMO1-MRBD-VISUAL-GATE).

Covers apply_unified (normal, drifted offset, non-applying hunk) and the
build_cases contract (49 full / 13 quick, unique ids, receiver payload caps:
conversation <= 280 chars, hint <= 1180 chars).
"""
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mrbd_visual_gate as g  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FITCAPTION = os.path.join(ROOT, 'var', 'diagnostics', 'mrbd-visual', 'patches', 'FITCAPTION_PAD.patch')


class ApplyUnifiedTests(unittest.TestCase):
    def test_applies_in_place(self):
        src = 'l1\nl2\nl3\nl4\n'
        patch = '@@ -2,2 +2,2 @@\n l2\n-l3\n+L3\n'
        self.assertEqual(g.apply_unified(src, patch), 'l1\nl2\nL3\nl4\n')

    def test_applies_when_hunk_drifted_from_header_line(self):
        # header claims line 1, actual context sits at line 4: drift scan must find it
        src = 'x\ny\nz\nl2\nl3\nl4\n'
        patch = '@@ -1,2 +1,2 @@\n l2\n-l3\n+L3\n'
        self.assertEqual(g.apply_unified(src, patch), 'x\ny\nz\nl2\nL3\nl4\n')

    def test_non_matching_hunk_raises_valueerror(self):
        src = 'a\nb\nc\n'
        patch = '@@ -1,1 +1,1 @@\n-NOPE\n+X\n'
        with self.assertRaises(ValueError):
            g.apply_unified(src, patch)

    def test_ambiguous_duplicate_context_raises_valueerror(self):
        # identical context at equal distance around the header line: refuse to guess
        src = 'K\nm\nn\nm\nK\n'
        patch = '@@ -3,1 +3,1 @@\n-m\n+M\n'
        with self.assertRaises(ValueError) as cm:
            g.apply_unified(src, patch)
        self.assertIn('ambiguous', str(cm.exception))

    def test_two_matches_unique_nearest_applies(self):
        # duplicate context but one strictly closer to the header line: adopt nearest
        src = 'a\nm\nb\nc\nm\nz\n'
        patch = '@@ -3,1 +3,1 @@\n-m\n+M\n'
        self.assertEqual(g.apply_unified(src, patch), 'a\nM\nb\nc\nm\nz\n')

    @unittest.skipUnless(os.path.exists(FITCAPTION), 'FITCAPTION_PAD.patch absent')
    def test_real_fitcaption_patch_applies_to_tree_receiver(self):
        with open(g.RECEIVER, encoding='utf-8') as f:
            src = f.read()
        with open(FITCAPTION, encoding='utf-8') as f:
            patch_lines = f.read().split('\n')
        patched = g.apply_unified(src, '\n'.join(patch_lines))
        self.assertNotEqual(patched, src)
        self.assertEqual(patched.count('\n') - src.count('\n'),
                         sum(1 for l in patch_lines if l[:1] == '+')
                         - sum(1 for l in patch_lines if l[:1] == '-'))


class BuildCasesTests(unittest.TestCase):
    def test_full_matrix_is_49_cases(self):
        self.assertEqual(len(g.build_cases(False)), 49)

    def test_quick_matrix_is_13_cases(self):
        self.assertEqual(len(g.build_cases(True)), 13)

    def test_case_ids_unique(self):
        for quick in (False, True):
            ids = [c['id'] for c in g.build_cases(quick)]
            self.assertEqual(len(ids), len(set(ids)), 'duplicate case ids')

    def test_quick_is_subset_of_full(self):
        full = {c['id'] for c in g.build_cases(False)}
        quick = {c['id'] for c in g.build_cases(True)}
        self.assertTrue(quick <= full, quick - full)

    def test_payload_caps_conversation_280_hint_1180(self):
        for c in g.build_cases(False):
            p = c['payload']
            self.assertLessEqual(len(p.get('conversation') or ''), 280, c['id'])
            self.assertLessEqual(len(p.get('hint') or ''), 1180, c['id'])
            self.assertTrue(c['id'])
            self.assertIsInstance(p.get('display'), dict, c['id'])

    def test_expect_contract(self):
        for c in g.build_cases(False):
            conv = c['payload'].get('conversation') or ''
            hint = c['payload'].get('hint') or ''
            if conv:
                self.assertEqual(c['expect']['transcriptTail'], re.sub(r'\s+', ' ', conv).strip(), c['id'])
                self.assertEqual(c['expect']['minTranscriptLines'], 3, c['id'])
            else:
                self.assertNotIn('transcriptTail', c['expect'], c['id'])
            self.assertEqual(c['expect'].get('hint') is True, bool(hint), c['id'])
            self.assertEqual('hintId' in c['payload'], bool(hint), c['id'])


class StaticRootOverlayTests(unittest.TestCase):
    def test_static_root_drives_hash_source(self):
        # --static-root <dir>: verdict receiver_sha12/index_sha12 must come from
        # the copy tree's files, not the live STATIC tree (compose-binding defect).
        tmp = tempfile.mkdtemp()
        meta = os.path.join(tmp, 'assets', 'display', 'meta')
        os.makedirs(meta)
        copy_recv = os.path.join(meta, 'receiver.js')
        with open(copy_recv, 'w', encoding='utf-8') as f:
            f.write('// staged copy receiver\n')
        with open(os.path.join(meta, 'index.html'), 'w', encoding='utf-8') as f:
            f.write('<html></html>')
        rp, ip = g.hash_source_paths(tmp, None)
        self.assertEqual(os.path.normpath(rp), os.path.normpath(copy_recv))
        self.assertEqual(g.sha12(rp), g.sha12(copy_recv))
        self.assertNotEqual(g.sha12(rp), g.sha12(g.RECEIVER))
        self.assertEqual(os.path.normpath(ip), os.path.normpath(os.path.join(meta, 'index.html')))

    def test_overlays_flag_loads_overlay_cases(self):
        # --overlays runs the overlay case file; the Luna 2500-char body case must
        # be in it (reports HIGH body overflow on the live tree via driver judge).
        a = g.parse_args(['--overlays'])
        self.assertTrue(a.overlays)
        cases = g.load_cases(a)
        ids = {c['id'] for c in cases}
        self.assertIn('luna-body-2500-f36', ids)
        self.assertTrue(all(c.get('overlay') for c in cases))


if __name__ == '__main__':
    unittest.main()
