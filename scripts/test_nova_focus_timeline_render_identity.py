"""Counterexamples: render timing must belong to the completed answer."""
import math
import unittest
from scripts import nova_focus_timeline_receipt as receipt


def row(stage, **overrides):
    result = dict(stage=stage, requestHash='hash:request', epoch=1, currentEpoch=1,
                  ownerHash='hash:owner', sessionHash='hash:session',
                  serverInstanceHash='hash:server', activationHash='hash:activation',
                  turnHash='hash:turn', answerVersion=3,
                  clockDomain='server_monotonic', evidenceBoundary='server_boundary',
                  hardwareRenderedObserved=False)
    result.update(overrides)
    return result


def rows():
    return [row('focus_generation_started', latencyMs=100),
            row('focus_terminal', latencyMs=300, outcome='success'),
            row('focus_first_visible', renderLatencyMs=40, evidenceBoundary='dom_callback_only'),
            row('focus_presentation_done', renderLatencyMs=80, evidenceBoundary='dom_callback_only')]


class RenderIdentityTest(unittest.TestCase):
    def test_old_turn_cannot_supply_first_visible_or_done(self):
        events = rows()
        for event in events[2:]:
            event['turnHash'] = 'hash:old-turn'
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertIsNone(result['render']['firstVisibleMs'])
        self.assertIsNone(result['render']['presentationDoneMs'])
        self.assertIsNone(result['serverSpanMs'])
        self.assertIn('render_identity_mismatch', result['warnings'])

    def test_all_terminal_identity_fields_are_required_to_match(self):
        for field, stale in [('ownerHash','hash:other'), ('sessionHash','hash:other'),
                             ('serverInstanceHash','hash:old'), ('activationHash','hash:old'),
                             ('answerVersion',2), ('currentEpoch',2)]:
            with self.subTest(field=field):
                events = rows()
                events[2][field] = stale
                result = receipt.build_receipts(events)['receipts'][0]
                self.assertIsNone(result['render']['firstVisibleMs'])
                self.assertEqual(80, result['render']['presentationDoneMs'])

    def test_missing_render_identity_cannot_be_inferred(self):
        events = rows()
        del events[2]['answerVersion']
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertIsNone(result['render']['firstVisibleMs'])
        self.assertIn('render_identity_missing', result['warnings'])

    def test_stale_rows_do_not_hide_a_later_matching_landmark(self):
        events = rows()
        events.insert(2, row('focus_first_visible', turnHash='hash:old', renderLatencyMs=1,
                             evidenceBoundary='dom_callback_only'))
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertEqual(40, result['render']['firstVisibleMs'])
        self.assertEqual(280, result['serverSpanMs'])

    def test_browser_clock_cannot_be_summed_as_server_span(self):
        events = rows()
        events[3]['clockDomain'] = 'browser_monotonic'
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertIsNone(result['render']['presentationDoneMs'])
        self.assertIsNone(result['serverSpanMs'])
        self.assertIn('render_clock_domain_mismatch', result['warnings'])

    def test_render_without_terminal_keeps_its_own_identity_without_total(self):
        result = receipt.build_receipts(rows()[2:])['receipts'][0]
        self.assertEqual(40, result['render']['firstVisibleMs'])
        self.assertEqual(80, result['render']['presentationDoneMs'])
        self.assertEqual('terminal_not_reported', result['render']['reason'])
        self.assertIsNone(result['serverSpanMs'])
        self.assertIsNone(result['e2eMs'])

    def test_nonfinite_negative_or_boolean_render_latency_is_unknown(self):
        for value in [-1, math.inf, math.nan, True, 10**400]:
            with self.subTest(value=value):
                events = rows()
                events[3]['renderLatencyMs'] = value
                result = receipt.build_receipts(events)['receipts'][0]
                self.assertIsNone(result['render']['presentationDoneMs'])
                self.assertIsNone(result['serverSpanMs'])

    def test_old_answer_version_terminal_does_not_invent_new_useful_receipt(self):
        result = receipt.build_receipts(rows())['receipts'][0]
        self.assertNotIn('firstUsefulVisibleMs', result['render'])
        self.assertEqual('dom_callback_only', result['render']['evidenceBoundary'])
        self.assertIsNone(result['e2eMs'])

    def test_stale_generation_start_does_not_supply_current_span(self):
        events = rows()
        events.insert(0, row('focus_generation_started', activationHash='hash:old', latencyMs=10))
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertEqual(200, result['serverGenerate']['ms'])
        self.assertEqual(280, result['serverSpanMs'])
        self.assertIn('generation_identity_mismatch', result['warnings'])

    def test_only_stale_generation_start_leaves_span_unknown(self):
        events = rows()
        events[0]['turnHash'] = 'hash:old'
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertIsNone(result['serverGenerate']['ms'])
        self.assertIsNone(result['serverSpanMs'])
        self.assertEqual('generation_identity_unconfirmed', result['serverGenerate']['reason'])

    def test_generation_start_in_browser_clock_cannot_supply_server_duration(self):
        events = rows()
        events[0]['clockDomain'] = 'browser_monotonic'
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertIsNone(result['serverGenerate']['ms'])
        self.assertIsNone(result['serverSpanMs'])

    def test_generation_latency_cannot_be_negative_or_reverse_order(self):
        for terminal_ms in [-1, math.inf, math.nan, True, 10**400, 50]:
            with self.subTest(terminal_ms=terminal_ms):
                events = rows()
                events[1]['latencyMs'] = terminal_ms
                result = receipt.build_receipts(events)['receipts'][0]
                self.assertIsNone(result['serverGenerate']['ms'])
                self.assertIsNone(result['serverSpanMs'])

    def test_incomplete_partial_row_does_not_hide_later_valid_observation(self):
        events = rows()[2:]
        incomplete = dict(events[0])
        del incomplete['answerVersion']
        events.insert(0, incomplete)
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertEqual(40, result['render']['firstVisibleMs'])
        self.assertEqual(80, result['render']['presentationDoneMs'])
        self.assertEqual('terminal_not_reported', result['render']['reason'])
        self.assertIsNone(result['serverSpanMs'])

    def test_finite_duration_sum_cannot_emit_infinity(self):
        events = rows()
        events[0]['latencyMs'] = 0
        events[1]['latencyMs'] = 1e308
        events[3]['renderLatencyMs'] = 1e308
        result = receipt.build_receipts(events)['receipts'][0]
        self.assertIsNone(result['serverSpanMs'])
        self.assertIn('server_span_invalid', result['warnings'])


if __name__ == '__main__':
    unittest.main()
