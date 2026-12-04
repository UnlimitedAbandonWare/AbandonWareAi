import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import vibe_browser_session as session


class BrowserSessionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / 'var' / 'profiles'
        self.allowlist = self.home / '.gemini' / 'antigravity' / 'browserAllowlist.txt'
        self.allowlist.parent.mkdir(parents=True)
        self.allowlist.write_text('localhost\nhttps://abandonwareai.kro.kr\n', encoding='utf-8')
        for name, value in [('PROFILE_ROOT', self.root), ('ALLOWLIST_PATH', self.allowlist)]:
            replacement = patch.object(session, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)

    def cli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = session.main(list(args))
        return code, json.loads(output.getvalue()), output.getvalue()

    def test_url_classes_and_read_only_allowlist(self):
        before = self.allowlist.read_bytes(), self.allowlist.stat().st_mtime_ns
        for port in (3000, 5173, 8080, 18180, 18190):
            for host in ('localhost', '127.0.0.1', '[::1]'):
                with self.subTest(port=port, host=host):
                    result = session.classify_url(f'http://{host}:{port}/dashboard')
                    self.assertEqual(result['classification'], 'LOOPBACK_DEV_AUTO')
                    self.assertEqual(result['antigravity_eligible'], host == 'localhost')
                    self.assertEqual(result['missing_allowlist_hosts'],
                                     [] if host == 'localhost' else [host.strip('[]')])
        result = session.classify_url('https://abandonwareai.kro.kr/chat')
        self.assertEqual(result['classification'], 'APPROVED_PUBLIC_SURFACE')
        self.assertTrue(result['antigravity_eligible'])
        for url in ('https://example.test/', 'http://localhost/', 'http://127.0.0.2:3000/',
                    'https://abandonwareai.kro.kr:8443/', 'https://abandonwareai.kro.kr.evil.test/',
                    'http://localhost:0/', 'http://localhost.:3000/'):
            with self.subTest(url=url):
                self.assertEqual(session.classify_url(url)['classification'],
                                 'EXTERNAL_APPROVAL_REQUIRED')
        self.assertEqual(before, (self.allowlist.read_bytes(), self.allowlist.stat().st_mtime_ns))

    def test_credential_urls_and_secret_output(self):
        for url in ('http://name:private-url-secret@localhost:3000/',
                    'https://@abandonwareai.kro.kr/', 'http://localhost:3000\\@example.test/'):
            code, result, raw = self.cli('check-url', url)
            self.assertEqual(code, 2)
            self.assertEqual(result['status'], 'URL_REJECTED')
            self.assertNotIn('private-url-secret', raw)
        code, _, raw = self.cli('check-url', 'http://localhost:3000/?token=query-private#fragment-private')
        self.assertEqual(code, 0)
        self.assertNotIn('query-private', raw)
        self.assertNotIn('fragment-private', raw)
        _, _, raw = self.cli('--unexpected', 'Authorization: Bearer private-arg')
        self.assertNotIn('private-arg', raw)
        with patch.object(session.subprocess, 'run', side_effect=subprocess.TimeoutExpired(
                ['Authorization: Bearer private-browser-error'], 1)):
            self.assertEqual(session.run_browser(self.root, 'http://localhost:3000/', 'chrome',
                                                 self.home)['status'], 'BROWSER_TIMEOUT')

    def test_storage_state_receipt_contains_only_metadata(self):
        profile = session.profile_path('default', create=True)
        state = profile / 'storageState.json'
        payload = b'{"cookies":[{"value":"private-cookie"}],"origins":[{"token":"private-token"}]}'
        state.write_bytes(payload)
        code, result, raw = self.cli('status')
        self.assertEqual(code, 0)
        self.assertEqual(set(result['storageState']), {'exists', 'mtime_ns', 'sha256'})
        self.assertTrue(result['storageState']['exists'])
        self.assertEqual(result['storageState']['sha256'], hashlib.sha256(payload).hexdigest())
        self.assertNotIn('private-cookie', raw)
        self.assertNotIn('private-token', raw)

    def test_profile_lock_live_dead_foreign_and_release(self):
        child = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(30)'])
        try:
            self.assertEqual(session.acquire_profile('default', pid=child.pid)['status'], 'ACQUIRED')
            lock = self.root / 'default' / session.LOCK_NAME
            initial = json.loads(lock.read_text(encoding='utf-8'))
            self.assertEqual(set(initial), {'pid', 'host', 'owner', 'purpose', 'acquiredUtc'})
            self.assertEqual(session.acquire_profile('default')['status'], 'PROFILE_LOCKED')
            self.assertEqual(session.release_profile('default')['status'], 'PROFILE_LOCKED')
            child.terminate()
            child.wait(timeout=10)
            initial['host'] = socket.gethostname() + '.foreign'
            lock.write_text(json.dumps(initial), encoding='utf-8')
            self.assertEqual(session.acquire_profile('default')['status'], 'PROFILE_LOCKED')
            initial['host'] = socket.gethostname()
            lock.write_text(json.dumps(initial), encoding='utf-8')
            recovered = session.acquire_profile('default')
            self.assertEqual(recovered, {'status': 'ACQUIRED', 'recovered_stale': True})
            self.assertEqual(session.release_profile('default')['status'], 'RELEASED')
            self.assertFalse(lock.exists())
            lock.write_text('{}', encoding='utf-8')
            self.assertEqual(session.acquire_profile('default')['status'], 'PROFILE_LOCKED')
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=10)

    def test_traversal_and_unsafe_paths(self):
        for name in ('../secret', '.env', '.secrets', 'auth.json', 'a/b', 'a\\b', 'a:stream',
                     'con.json', 'trailing.', 'UPPER', 'a' * 50):
            code, result, raw = self.cli('prepare-profile', '--profile', name)
            self.assertEqual((code, result['status']), (2, 'INVALID_PROFILE'))
            self.assertNotIn(name, raw)
        outside = self.home / 'outside'
        outside.mkdir()
        junction = self.root / 'linked'
        self.root.mkdir(parents=True)
        if os.name == 'nt':
            result = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(outside)],
                                    capture_output=True, check=False)
            self.assertEqual(result.returncode, 0)
            self.addCleanup(os.rmdir, junction)
        else:
            junction.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.cli('prepare-profile', '--profile', 'linked')[1]['status'], 'UNSAFE_PATH')
        self.assertEqual(list(outside.iterdir()), [])

    def test_auth_state_transitions(self):
        self.assertEqual(session.evaluate_auth_state(status_code=200, final_url='/dashboard'), 'SESSION_UNVERIFIED')
        self.assertEqual(session.evaluate_auth_state(status_code=200, final_url='/dashboard', loopback=True), 'ANONYMOUS_LOOPBACK')
        self.assertEqual(session.evaluate_auth_state(status_code=200, final_url='/dashboard', session_mode='persistent-profile'), 'SESSION_UNVERIFIED')
        self.assertEqual(session.evaluate_auth_state(status_code=200, final_url='/dashboard', session_mode='persistent-profile', session_evidence_present=True), 'REUSE_VALID')
        self.assertEqual(session.evaluate_auth_state(status_code=200, final_url='/dashboard', loopback=True, auth_required=True), 'SESSION_UNVERIFIED')
        self.assertEqual(session.evaluate_auth_state(status_code=429), 'AUTH_HOLD')
        for status in (401, 403):
            self.assertEqual(session.evaluate_auth_state(status_code=status), 'REAUTH_REQUIRED')
        for url in ('/login', '/signin/', '/auth/login?next=/dashboard'):
            self.assertEqual(session.evaluate_auth_state(status_code=200, final_url=url), 'REAUTH_REQUIRED')
        self.assertEqual(session.evaluate_auth_state(permission_required=True), 'PERMISSION_REQUIRED')
        self.assertEqual(session.evaluate_auth_state(status_code=500), 'SESSION_UNVERIFIED')
        for action in ('payment', 'password-change', 'CAPTCHA', 'delete', 'external-sensitive-transfer'):
            self.assertEqual(session.evaluate_auth_state(action=action), 'USER_CONFIRM_REQUIRED')
        self.assertEqual(session.evaluate_auth_state(profile_locked=True), 'PROFILE_LOCKED')

    def test_cdp_is_loopback_only_and_antigravity_stays_manual(self):
        with patch.object(session, 'is_admin', return_value=False), \
                patch.object(session, 'playwright_core', return_value=self.home), \
                patch.object(session, 'installed_browsers', return_value={'chrome': []}), \
                patch.object(session.socket, 'create_connection') as connect:
            result = session.select_runtime('http://localhost:3000/', cdp_url='http://example.test:9222/')
            self.assertEqual(result['cdp'], 'REJECTED')
            connect.assert_not_called()
            result = session.select_runtime('http://localhost:3000/', client='antigravity',
                                            cdp_url='http://127.0.0.1:9222/')
            self.assertEqual(result['cdp'], 'PORT_OPEN')
            self.assertEqual(result['runtime'], 'ANTIGRAVITY_MANUAL')
            self.assertEqual(result['persistent_runtime'], 'PLAYWRIGHT_CHROME')

    def test_surface_contract_and_truthful_session_classification(self):
        surface = session.get_surface_contract('debug-studio')
        selectors = {sel: {'attached': True, 'visible': True} for sel in surface['requiredSelectors']}
        base = {
            'status': 'OK', 'channel': 'chrome', 'httpStatus': 200,
            'finalOrigin': 'http://127.0.0.1:18180', 'finalPath': '/debug/studio',
            'domVisible': True, 'expectedTextFound': None,
            'consoleErrors': 0, 'pageErrors': 0,
            'selectorResults': selectors,
            'ready': {'selector': '#question-form', 'met': True},
            'forbiddenFinalPathMatched': False,
            'sessionEvidence': {'cookieCount': 0, 'localStorageCount': 0, 'sessionStorageCount': 0},
        }
        with patch.object(session, 'run_browser', return_value=dict(base)):
            res = session.verify_session('http://127.0.0.1:18180/debug/studio', profile='default', surface='debug-studio')
        self.assertEqual(res['authState'], 'ANONYMOUS_LOOPBACK')
        self.assertEqual(res['verdict'], 'PASS')
        self.assertTrue(res['contractChecks']['pass'])

        admin = session.get_surface_contract('admin-dashboard')
        admin_fake = dict(base)
        admin_fake['finalPath'] = '/admin/dashboard'
        admin_fake['selectorResults'] = {sel: {'attached': True, 'visible': True} for sel in admin['requiredSelectors']}
        admin_fake['ready'] = {'selector': '#diagnosticBadge', 'met': True}
        with patch.object(session, 'run_browser', return_value=dict(admin_fake)):
            res2 = session.verify_session('http://127.0.0.1:18180/admin/dashboard', profile='default', surface='admin-dashboard')
        self.assertEqual(res2['authState'], 'SESSION_UNVERIFIED')
        self.assertEqual(res2['verdict'], 'FAIL')
        admin_fake['sessionEvidence'] = {'cookieCount': 1, 'authCookieCount': 1, 'localStorageCount': 0, 'sessionStorageCount': 0}
        with patch.object(session, 'run_browser', return_value=dict(admin_fake)):
            res_cookie_only = session.verify_session('http://127.0.0.1:18180/admin/dashboard', profile='default', surface='admin-dashboard')
        self.assertEqual(res_cookie_only['authState'], 'SESSION_UNVERIFIED')
        self.assertFalse(res_cookie_only['profileReused'])
        self.assertEqual(res_cookie_only['verdict'], 'FAIL')

        admin_fake['sessionEvidence'] = {'cookieCount': 1, 'authCookieCount': 1, 'serverOperatorObserved': True, 'localStorageCount': 0, 'sessionStorageCount': 0}
        with patch.object(session, 'run_browser', return_value=dict(admin_fake)):
            res3 = session.verify_session('http://127.0.0.1:18180/admin/dashboard', profile='default', surface='admin-dashboard')
        self.assertEqual(res3['authState'], 'REUSE_VALID')
        self.assertTrue(res3['profileReused'])
        self.assertEqual(res3['verdict'], 'PASS')

    def test_surface_and_cdp_reject_out_of_scope_inputs(self):
        with self.assertRaises(session.SessionError) as mismatch:
            session.resolve_surface_for_url(session.classify_url('http://127.0.0.1:18180/index'), 'admin-dashboard')
        self.assertEqual(mismatch.exception.status, 'SURFACE_URL_MISMATCH')
        for cdp in ('http://example.test:9222/', 'http://127.0.0.1:9222/devtools', 'https://127.0.0.1:9222/'):
            with self.subTest(cdp=cdp):
                with self.assertRaises(session.SessionError):
                    session.validate_cdp_loopback_url(cdp)
        self.assertEqual(session.validate_cdp_loopback_url('http://127.0.0.1:9222/'), 'http://127.0.0.1:9222')

    def test_cross_origin_redirect_is_rejected_even_with_http_200(self):
        fake = {
            'status': 'OK',
            'channel': 'chrome',
            'httpStatus': 200,
            'finalOrigin': 'https://evil.example.test',
            'finalPath': '/dashboard',
            'domVisible': True,
            'expectedTextFound': True,
            'consoleErrors': 0,
            'pageErrors': 0,
        }
        with patch.object(session, 'run_browser', return_value=fake):
            res = session.verify_session('http://localhost:3000/dashboard', profile='default')
        self.assertEqual(res['authState'], 'PERMISSION_REQUIRED')
        self.assertFalse(res['originMatched'])

    def test_local_storage_does_not_forge_reuse_vibe_open_preserved_and_receipt_failure_fails_verdict(self):
        admin = session.get_surface_contract('admin-dashboard')
        selectors = {sel: {'attached': True, 'visible': True} for sel in admin['requiredSelectors']}
        ls_only = {
            'status': 'OK', 'channel': 'chrome', 'httpStatus': 200,
            'finalOrigin': 'http://127.0.0.1:18190', 'finalPath': '/admin/dashboard',
            'domVisible': True, 'expectedTextFound': None,
            'consoleErrors': 0, 'pageErrors': 0,
            'selectorResults': selectors,
            'ready': {'selector': '#diagnosticBadge', 'met': True},
            'forbiddenFinalPathMatched': False,
            'sessionEvidence': {'cookieCount': 0, 'authCookieCount': 0, 'localStorageCount': 3, 'sessionStorageCount': 1},
        }
        with patch.object(session, 'run_browser', return_value=dict(ls_only)):
            res_ls = session.verify_session('http://127.0.0.1:18190/admin/dashboard', profile='default', surface='admin-dashboard')
        self.assertEqual(res_ls['authState'], 'SESSION_UNVERIFIED')
        self.assertFalse(res_ls['profileReused'])
        self.assertEqual(res_ls['verdict'], 'FAIL')

        vibe_open_fake = dict(ls_only)
        vibe_open_fake['sessionEvidence'] = {'cookieCount': 1, 'authCookieCount': 1, 'serverOperatorObserved': True, 'localStorageCount': 1, 'sessionStorageCount': 0}
        with patch.object(session, 'run_browser', return_value=dict(vibe_open_fake)):
            res_vo = session.verify_session('http://127.0.0.1:18190/admin/dashboard', profile='default', surface='admin-dashboard', proto_open_observe=True)
        self.assertEqual(res_vo['authState'], 'PROTO_OPEN_OBSERVE')
        self.assertFalse(res_vo['profileReused'])
        self.assertEqual(res_vo['verdict'], 'PASS')

        with patch.object(session, 'run_browser', return_value=dict(vibe_open_fake)), \
                patch.object(session, '_record_verification_receipt', return_value={
                    'record': {'verdict': 'PASS'},
                    'validation': {'verdict': 'FAIL', 'reasons': ['artifact-hash-mismatch']},
                }):
            res_bad_rec = session.verify_session(
                'http://127.0.0.1:18190/admin/dashboard', profile='default', surface='admin-dashboard',
                receipt_run_id='fixture-bad-receipt')
        self.assertEqual(res_bad_rec['verdict'], 'FAIL')
        self.assertIn('receipt-validation-failed', res_bad_rec['failureReasons'])

    def test_verify_persistence_stops_on_first_401_403_429_without_second_run(self):
        admin = session.get_surface_contract('admin-dashboard')
        selectors = {sel: {'attached': True, 'visible': True} for sel in admin['requiredSelectors']}
        authed_200 = {
            'status': 'OK', 'channel': 'chrome', 'httpStatus': 200,
            'finalOrigin': 'http://127.0.0.1:18190', 'finalPath': '/admin/dashboard',
            'domVisible': True, 'expectedTextFound': None,
            'consoleErrors': 0, 'pageErrors': 0,
            'selectorResults': selectors,
            'ready': {'selector': '#diagnosticBadge', 'met': True},
            'forbiddenFinalPathMatched': False,
            'sessionEvidence': {'cookieCount': 1, 'authCookieCount': 1, 'serverOperatorObserved': True, 'localStorageCount': 0, 'sessionStorageCount': 0},
        }
        for code, expected_auth in ((401, 'REAUTH_REQUIRED'), (403, 'REAUTH_REQUIRED'), (429, 'AUTH_HOLD')):
            first_terminal = dict(authed_200, httpStatus=code)
            with patch.object(session, 'run_browser', side_effect=[first_terminal, dict(authed_200)]) as mocked:
                res = session.verify_session(
                    'http://127.0.0.1:18190/admin/dashboard',
                    profile='default', surface='admin-dashboard', verify_persistence=True,
                )
            self.assertEqual(mocked.call_count, 1)
            self.assertEqual(res['verdict'], 'FAIL')
            self.assertEqual(res['authState'], expected_auth)
            self.assertFalse(res['profileReused'])
            self.assertFalse(res['persistence']['verified'])


if __name__ == '__main__':
    unittest.main()
