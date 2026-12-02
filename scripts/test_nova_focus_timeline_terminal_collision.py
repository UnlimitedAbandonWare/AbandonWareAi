"""F1 terminal collision counterexamples; all input is synthetic."""
from copy import deepcopy
import json
import random
import unittest
from scripts import nova_focus_timeline_receipt as receipt


def turn(name='hash:turn-a', version=3, start=100, terminal=300, first=40, done=80):
    common = dict(requestHash='hash:shared-request', epoch=1, currentEpoch=1,
                  ownerHash='hash:synthetic-owner', sessionHash='hash:synthetic-session',
                  serverInstanceHash='hash:synthetic-server', activationHash='hash:synthetic-activation',
                  turnHash=name, answerVersion=version, clockDomain='server_monotonic',
                  hardwareRenderedObserved=False)
    return [dict(common, stage='focus_generation_started', latencyMs=start),
            dict(common, stage='focus_terminal', latencyMs=terminal, outcome='success'),
            dict(common, stage='focus_first_visible', renderLatencyMs=first, evidenceBoundary='dom_callback_only'),
            dict(common, stage='focus_presentation_done', renderLatencyMs=done, evidenceBoundary='dom_callback_only')]


def result(rows):
    payload = receipt.build_receipts(rows)
    assert payload['requestCount'] == 1
    return payload['receipts'][0]


class TerminalCollisionTest(unittest.TestCase):
    def assert_unknown(self, observed, reason='terminal_identity_conflict'):
        for key in ['turnHash', 'answerModel', 'terminalElapsedMs', 'serverSpanMs', 'e2eMs']:
            self.assertIsNone(observed[key], key)
        self.assertIsNone(observed['serverGenerate']['ms'])
        self.assertIsNone(observed['serverGenerate']['outcome'])
        self.assertEqual(reason, observed['serverGenerate']['reason'])
        self.assertIsNone(observed['render']['firstVisibleMs'])
        self.assertIsNone(observed['render']['presentationDoneMs'])
        self.assertEqual(reason, observed['render']['reason'])
        self.assertIn(reason, observed['warnings'])

    def test_F1_A_first_and_B_first_have_one_explicit_unknown_receipt(self):
        a = turn()
        b = turn('hash:turn-b', 4, 200, 250, 10, 20)
        observed = [result(a+b), result(b+a)]
        for row in observed:
            self.assert_unknown(row)
        self.assertEqual(observed[0], observed[1])

    def test_each_terminal_identity_dimension_cannot_pick_a_winner(self):
        for field, value in [('ownerHash','hash:other'),('sessionHash','hash:other'),
                             ('serverInstanceHash','hash:other'),('activationHash','hash:other'),
                             ('turnHash','hash:other'),('answerVersion',4),('currentEpoch',2)]:
            with self.subTest(field=field):
                rows = turn()
                extra = dict(rows[1], **{field:value})
                for ordered in [rows+[extra], [extra]+rows]:
                    self.assert_unknown(result(ordered))

    def test_same_terminal_duplicate_keeps_normal_280_span(self):
        rows = turn()
        duplicate = dict(rows[1], observedAtMs=999)
        for ordered in [rows+[duplicate], [duplicate]+rows]:
            r = result(ordered)
            self.assertEqual('hash:turn-a', r['turnHash'])
            self.assertEqual(200, r['serverGenerate']['ms'])
            self.assertEqual(280, r['serverSpanMs'])
            self.assertNotIn('terminal_identity_conflict', r['warnings'])

    def test_same_identity_conflicting_outcome_or_duration_is_unknown(self):
        for patch in [dict(outcome='error'),dict(reasonCode='focus_failed'),dict(latencyMs=310),
                      dict(answerModel={'model':'other'}),dict(clockDomain='browser_monotonic')]:
            with self.subTest(patch=patch):
                rows = turn()
                duplicate = dict(rows[1], **patch)
                for ordered in [rows+[duplicate], [duplicate]+rows]:
                    self.assert_unknown(result(ordered), 'terminal_observation_conflict')

    def test_duplicate_model_map_order_is_not_a_conflict(self):
        rows = turn()
        rows[1]['answerModel'] = {'model':'fixture','status':'ok'}
        duplicate = dict(rows[1], answerModel={'status':'ok','model':'fixture'})
        self.assertEqual(280, result(rows+[duplicate])['serverSpanMs'])

    def test_conflict_stays_unknown_across_deterministic_row_permutations(self):
        rows = turn()+turn('hash:turn-b',4,200,250,10,20)
        rng = random.Random(611)
        for _ in range(20):
            shuffled = deepcopy(rows)
            rng.shuffle(shuffled)
            self.assert_unknown(result(shuffled))

    def test_conflict_does_not_select_a_snapshot_as_its_terminal_evidence(self):
        rows = turn()+turn('hash:turn-b',4,200,250,10,20)
        rows.append(dict(rows[0],stage='focus_snapshot_accepted',sourceHint='phone',captureHash='hash:synthetic',
                         clientCaptureMetrics={'cameraReadyMs':10,'cameraHeldMs':20}))
        r = result(rows)
        self.assert_unknown(r)
        self.assertEqual(1, r['snapshotRowCount'])
        self.assertIsNone(r['capture']['captureMs'])
        self.assertEqual({}, r['captureBySource'])

    def test_conflict_is_strict_json_and_tsv_has_no_success_span(self):
        payload = receipt.build_receipts(turn()+turn('hash:turn-b',4,200,250,10,20))
        json.dumps(payload, allow_nan=False)
        cells = receipt.to_tsv(payload).splitlines()
        row = dict(zip(cells[0].split('\t'), cells[1].split('\t')))
        self.assertEqual('', row['serverSpanMs'])
        self.assertEqual('', row['outcome'])


if __name__ == '__main__':
    unittest.main()
