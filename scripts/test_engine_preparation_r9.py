"""R9 synthetic dispatcher preview; never executes a dispatcher."""
import copy
import io
import json
import unittest
from unittest.mock import patch

import engine_preparation as engine
from test_engine_preparation import fixture, NOW, route


def dispatch_item():
    item = fixture()
    item['request']['tool'] = 'devin-dispatch'
    item['request']['generation'] = 'd' * 64
    item['evidence']['binding'] = copy.deepcopy(item['request'])
    return item


def dispatch_route(_):
    return {'intent': 'devin-dispatch', 'verifiedExisting': True,
            'generation': 'd' * 64, 'primaryCommand': 'SYNTHETIC_DO_NOT_EXECUTE'}


class DispatchDryRunTest(unittest.TestCase):
    def setUp(self):
        self.no_network = patch('socket.socket', side_effect=AssertionError('no network'))
        self.no_process = patch('subprocess.run', side_effect=AssertionError('no process'))
        self.no_network.start()
        self.no_process.start()
        self.addCleanup(self.no_network.stop)
        self.addCleanup(self.no_process.stop)

    def preview(self, items, lookup=dispatch_route, now=NOW):
        self.assertTrue(callable(getattr(engine, 'prepare_dispatch_dry_run', None)),
                        'R9 explicit dispatcher dry-run API missing')
        return engine.prepare_dispatch_dry_run(items, now, lookup)

    def test_only_fresh_bound_dispatch_metadata_enters_preview(self):
        items = [dispatch_item() for _ in range(7)]
        for item, status in zip(items[1:4], (401, 403, 429)):
            item['evidence']['httpStatus'] = status
        items[4]['evidence']['status'] = 'needs_consent'
        items[5]['evidence']['expiresAt'] = NOW
        items[6]['evidence'] = None
        got = self.preview(items)
        plan = got['dispatchDryRun']
        self.assertEqual(plan['metadataReadyIndices'], [0])
        self.assertEqual(plan['heldIndices'], [1, 2, 3, 4, 5, 6])
        self.assertFalse(plan['executionAuthorized'])
        self.assertEqual(plan['executionStatus'], 'NOT_RUN')
        self.assertEqual(plan['runtimeState'], 'UNKNOWN')
        self.assertEqual(plan['readinessScope'], 'SUPPLIED_METADATA_ONLY')
        self.assertTrue(all(d['executionAuthorized'] is False for d in got['decisions']))
        self.assertNotIn('SYNTHETIC_DO_NOT_EXECUTE', json.dumps(got))

    def test_existing_dispatcher_generation_remains_unproven(self):
        with patch.object(engine.dot_tool_pick, 'pick', return_value=dispatch_route(None)):
            got = self.preview([dispatch_item()], engine.existing_route)
        self.assertEqual(got['decisions'][0]['reason'], 'route_generation_mismatch')
        self.assertEqual(got['dispatchDryRun']['metadataReadyIndices'], [])
        self.assertEqual(got['dispatchDryRun']['heldIndices'], [0])

    def test_ready_oauth_item_is_never_a_dispatch_target(self):
        def mixed(tool):
            return dispatch_route(tool) if tool == 'devin-dispatch' else route()
        got = self.preview([fixture(), dispatch_item()], mixed)
        self.assertEqual(got['dispatchDryRun']['metadataReadyIndices'], [1])
        self.assertEqual(got['dispatchDryRun']['nonDispatchIndices'], [0])

    def test_malformed_metadata_is_held_without_echo(self):
        item = {'request': {'tool': 'devin-dispatch', 'authorization': 'SYNTHETIC_PRIVATE_MARKER'},
                'evidence': None}
        got = self.preview([item, None])
        self.assertEqual(got['dispatchDryRun']['heldIndices'], [0])
        self.assertEqual(got['dispatchDryRun']['nonDispatchIndices'], [1])
        self.assertNotIn('SYNTHETIC_PRIVATE_MARKER', json.dumps(got))

    def test_repeated_items_keep_order_and_prepare_once(self):
        calls = []
        def counted(tool):
            calls.append(tool)
            return dispatch_route(tool)
        got = self.preview([dispatch_item(), dispatch_item()], counted)
        self.assertEqual(calls, ['devin-dispatch'])
        self.assertEqual(got['dispatchDryRun']['metadataReadyIndices'], [0, 1])
        self.assertEqual(got['reusedDecisions'], 1)

    def test_next_preview_rechecks_expiry(self):
        item = dispatch_item()
        self.assertEqual(self.preview([item])['dispatchDryRun']['metadataReadyIndices'], [0])
        self.assertEqual(self.preview([item], now=NOW + 3600)['dispatchDryRun']['metadataReadyIndices'], [])

    def test_cli_preview_flag_is_explicit_and_no_execution_occurs(self):
        with patch('sys.stdin', io.StringIO(json.dumps({'items': [dispatch_item()]}))), \
             patch('sys.stdout', new_callable=io.StringIO) as out, \
             patch('sys.stderr', new_callable=io.StringIO) as err, \
             patch.object(engine.dot_tool_pick, 'pick', return_value=dispatch_route(None)):
            try:
                code = engine.main(['--dispatch-dry-run', '--now', str(NOW)])
            except SystemExit as exc:
                self.fail('R9 dry-run CLI flag missing: ' + str(exc.code))
        self.assertEqual(code, 3)
        self.assertEqual(err.getvalue(), '')
        self.assertEqual(json.loads(out.getvalue())['dispatchDryRun']['heldIndices'], [0])

    def test_default_preparation_contract_is_unchanged(self):
        self.assertNotIn('dispatchDryRun', engine.prepare_many([dispatch_item()], NOW, dispatch_route))


if __name__ == '__main__':
    unittest.main()
