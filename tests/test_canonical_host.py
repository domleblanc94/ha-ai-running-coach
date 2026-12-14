"""Offline native startup, ingress identity, fencing and migration regression tests."""
from contextlib import closing
import hashlib
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import sqlite3
import socket
import time
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ai_running_coach'))
# Final CI uses the pinned bundle; prefreeze source checks opt in explicitly.
CORE = Path(os.environ['COACH_TEST_CORE_DIR']) if os.environ.get('COACH_TEST_CORE_DIR') else Path(__file__).resolve().parents[1] / 'ai_running_coach' / 'core'
sys.path.insert(0, str(CORE))
from app.canonical_host import NativeHost, NativeServer, INGRESS_PEER, source_action_notice
from app.storage import file_lock, LockBusy
from multisport_coach.storage import StorageError

class NativeHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.host = NativeHost(self.data, verify_core=False, start_workers=False, bridge_port=0)
        self.addCleanup(self.host.close)
        self.headers = {'Host': 'ha.example:8123', 'X-Remote-User-Id': 'known-administrator', 'X-Ingress-Path': '/api/hassio_ingress/synthetic', 'X-Forwarded-Proto': 'https'}

    def request(self, method, path, payload=None, headers=None, peer=INGRESS_PEER):
        result = self.host.handle(method, path, headers or self.headers, json.dumps(payload).encode() if payload is not None else b'', peer=peer)
        try:
            value = json.loads(result.body)
        except ValueError:
            value = None
        return result, value

    def session(self):
        result, value = self.request('GET', '/api/setup/status')
        self.assertEqual(result.status, 200)
        return dict(self.headers, Cookie=result.headers['Set-Cookie'].split(';')[0], Origin='https://ha.example:8123', **{'X-CSRF-Token': value['csrf'], 'Content-Type': 'application/json'})

    def fresh(self):
        headers = self.session()
        result, value = self.request('POST', '/api/setup/fresh', {'timezone': 'Europe/London'}, headers)
        self.assertEqual(result.status, 200, value)
        self.assertEqual(value['stage'], 'ready')
        return headers

    def test_failed_runtime_is_unhealthy_without_disclosing_workspace_details(self):
        self.fresh()
        for peer in ('127.0.0.1', INGRESS_PEER):
            self.assertEqual(self.request('GET', '/healthz', peer=peer)[0].status, 200)
        self.host.runtime._mark_failed('lease_check', StorageError('busy', {'lease_state': 'expired', 'secret': 'SYNTHETIC-SECRET'}))
        for peer in ('127.0.0.1', INGRESS_PEER):
            result, value = self.request('GET', '/healthz', peer=peer)
            self.assertEqual(result.status, 503)
            self.assertEqual(value, {'ok': False, 'canonical': True})
        self.assertEqual(self.host.status()['stage'], 'failed')
        self.assertNotIn('SYNTHETIC-SECRET', str(self.host.status()))
        self.assertNotEqual(self.request('GET', '/healthz', peer='192.0.2.1')[0].status, 200)

    def legacy(self):
        workspace = self.data / 'workspace'
        workspace.mkdir()
        with closing(sqlite3.connect(workspace / 'ai_coach_master.sqlite')) as connection:
            connection.execute('CREATE TABLE activities(id INTEGER,type TEXT,source TEXT,distance_m REAL)')
            connection.execute("INSERT INTO activities VALUES(1,'running','garmin_personal',0)")
            connection.execute('CREATE TABLE coach_api_requests(started_at TEXT,status TEXT)')
            connection.executemany('INSERT INTO coach_api_requests VALUES(?,?)', [(datetime.now(timezone.utc).isoformat(), 'complete'), (datetime.now(timezone.utc).isoformat(), 'submitted')])
            connection.execute('CREATE TABLE unknown_history(value BLOB)')
            connection.execute('INSERT INTO unknown_history VALUES(?)', (b'\x00\xff',))
            connection.commit()
        (workspace / 'athlete.md').write_text('# Synthetic athlete\n**Training Mode:** running\n**Timezone:** Europe/London\n**Heart Rate Zones:** Unknown\n')
        (workspace / 'training_plan.json').write_text(json.dumps({'sessions': []}))
        (workspace / '.env').write_text('COACH_PLANNING_MODE=economical\nCOACH_MAX_DAILY_REQUESTS=2\nCOACH_PROVIDER=openai\nCOACH_MODELS=gpt-synthetic\nOPENAI_API_KEY=synthetic-never-resolved\n')
        return workspace

    def test_source_action_log_never_includes_notice_fields(self):
        with self.assertLogs('app.canonical_host', level='WARNING') as captured:
            source_action_notice({'component': 'sync', 'code': 'authentication_rejected',
                                  'message': 'synthetic-private-key https://private.example/secret'})
        self.assertEqual(captured.output, ['WARNING:app.canonical_host:Input required: check/update Garmin key in Connections'])

    def test_peer_identity_origin_and_prefix_gate(self):
        for peer in ('127.0.0.1', '192.168.1.1'):
            self.assertEqual(self.request('GET', '/', peer=peer)[0].status, 400)
        self.assertEqual(self.request('GET', '/healthz', peer='127.0.0.1')[0].status, 200)
        missing = dict(self.headers)
        del missing['X-Remote-User-Id']
        result, value = self.request('GET', '/api/setup/status', headers=missing)
        self.assertEqual(value['identity'], 'unknown')
        self.assertIsNone(value['csrf'])
        self.assertNotIn('Set-Cookie', result.headers)
        self.assertEqual(self.request('POST', '/api/setup/fresh', {'timezone': 'UTC'}, missing)[0].status, 401)
        for extra in ({'Origin': 'https://evil.example'}, {'Host': 'ha.example/path'}, {'X-Forwarded-Prefix': '/other'}):
            self.assertEqual(self.request('GET', '/api/setup/status', headers=dict(self.headers, **extra))[0].status, 400)
        result, value = self.request('GET', '/api/hassio_ingress/synthetic/api/setup/status')
        self.assertEqual(value['stage'], 'fresh')
        self.assertIn('Path=/api/hassio_ingress/synthetic/', result.headers['Set-Cookie'])
        self.assertIn('HttpOnly; SameSite=Strict', result.headers['Set-Cookie'])

    def test_sessions_bind_actual_user_prefix_and_csrf(self):
        headers = self.session()
        variants = [dict(headers, **{'X-Remote-User-Id': 'different-user'}), dict(headers, **{'X-Ingress-Path': '/different'}), dict(headers, **{'X-CSRF-Token': 'forged'}), {key: value for key, value in headers.items() if key != 'Origin'}]
        for altered in variants:
            self.assertIn(self.request('POST', '/api/setup/fresh', {'timezone': 'UTC'}, altered)[0].status, {401, 403})
        self.assertFalse((self.data / 'canonical').exists())

    def test_fresh_starts_canonical_only_and_restart_reads_same_database(self):
        with patch('requests.Session', side_effect=AssertionError('No network during setup')):
            headers = self.fresh()
            result, value = self.request('GET', '/api/session', headers=headers)
            self.assertEqual(result.status, 200)
            self.assertEqual(value['csrf_token'], headers['X-CSRF-Token'])
            self.assertEqual(self.request('GET', '/', headers=headers)[0].status, 200)
            result, value = self.request('POST', '/api/host/render', {'request_id': 'native-render'}, headers)
            self.assertEqual(result.status, 202, value)
            self.assertIsNone(self.host.worker)
        with self.host.runtime.database.read() as tx:
            self.assertEqual(tx.list('profile')[0]['payload']['mode'], 'advanced')
            self.assertEqual(tx.count('host_effect_job'), 1)
        self.host.close()
        self.host = NativeHost(self.data, verify_core=False, start_workers=False, bridge_port=0)
        self.addCleanup(self.host.close)
        self.assertEqual(self.host.status()['stage'], 'ready')
        with self.host.runtime.database.read() as tx:
            self.assertEqual(tx.count('host_effect_job'), 1)

    def test_migration_preserves_old_bytes_and_requires_human_receipt(self):
        workspace = self.legacy()
        originals = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in workspace.iterdir()}
        headers = self.session()
        self.assertEqual(self.request('GET', '/api/setup/status', headers=headers)[1]['stage'], 'legacy')
        self.assertNotEqual(self.request('POST', '/api/setup/prepare', {'source_stopped': False}, headers)[0].status, 200)
        with patch('requests.Session', side_effect=AssertionError('No network during migration')):
            result, value = self.request('POST', '/api/setup/prepare', {'source_stopped': True}, headers)
            self.assertEqual(result.status, 202, value)
            self.assertEqual(value['stage'], 'preparing')
            self.host.preparation_thread.join(timeout=10)
            self.assertFalse(self.host.preparation_thread.is_alive())
            value = self.request('GET', '/api/setup/status', headers=headers)[1]
            self.assertEqual(value['stage'], 'review', value)
            self.assertTrue(self.host.runtime._offline())
            review = value['review']
            self.assertEqual(review['budget_reconciliation']['known_request_count'], 2)
            self.assertEqual(review['budget_reconciliation']['uncertain_request_count'], 1)
            self.assertEqual(review['legacy_configuration']['settings']['COACH_MAX_DAILY_REQUESTS'], '2')
            self.assertNotIn('synthetic-never-resolved', json.dumps(review))
            decisions = {item['id']: item['payload']['allowed_dispositions'][0] for item in review['blockers']}
            self.assertEqual(review['credential_import']['allowed_names'], ['OPENAI_API_KEY'])
            rejected, _ = self.request('POST', '/api/setup/import-credentials', {'checkpoint': 'stale', 'allow_names': ['OPENAI_API_KEY']}, headers)
            self.assertEqual(rejected.status, 409)
            imported, imported_status = self.request('POST', '/api/setup/import-credentials', {'checkpoint': review['checkpoint'], 'allow_names': ['OPENAI_API_KEY']}, headers)
            self.assertEqual(imported.status, 200, imported_status)
            self.assertTrue(imported_status['credentials']['provider.openai']['configured'])
            self.assertEqual(imported_status['review']['checkpoint'], review['checkpoint'])
            self.assertNotIn('synthetic-never-resolved', imported.body.decode())
            payload = {'checkpoint': review['checkpoint'], 'decisions': decisions, 'old_scheduler_disabled': True, 'mode': 'low_token'}
            self.assertEqual(self.request('POST', '/api/setup/activate', dict(payload, checkpoint='stale'), headers)[0].status, 409)
            result, value = self.request('POST', '/api/setup/activate', payload, headers)
            self.assertEqual(result.status, 200, value)
            self.assertEqual(value['stage'], 'ready')
        for path in workspace.iterdir():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), originals[path.name])
        self.assertFalse(self.host.runtime._offline())  # Source and elevation work are independent.
        with self.host.runtime.database.read() as tx:
            budget = tx.get('migration_budget', 'legacy-budget-handoff')['payload']
            self.assertEqual(tx.connection.execute('SELECT daily_limit FROM coaching_policy').fetchone()[0], 2)
            from multisport_coach.storage.coaching_repository import CoachingRepository
            status = CoachingRepository(self.host.runtime.database).budget_status(tx, run_id='new-native-run')
            self.assertEqual(status['used'], 2)
            self.assertEqual(status['run_used'], 0)
            self.assertEqual(status['extra_allowance'], 0)
        with patch.object(self.host.runtime, 'clock', return_value=budget['hold_until_epoch'] + 1):
            self.assertFalse(self.host.runtime._offline())
        receipt = self.data / 'canonical' / 'canonical-activation.json'
        receipt.unlink()
        self.assertTrue(self.host.runtime._offline())
        self.assertEqual(self.host.status(self.host.identity.session({key.lower(): value for key,value in headers.items()}, '/api/hassio_ingress/synthetic', 'known-administrator')[0].principal)['stage'], 'review')

    def test_legacy_lock_and_single_canonical_writer_remain_held(self):
        self.fresh()
        with self.assertRaises(LockBusy):
            with file_lock(self.data / '.run.lock', blocking=False):
                self.fail('Old worker must be fenced')
        another = NativeHost(self.data, verify_core=False, start_workers=False, bridge_port=0)
        self.addCleanup(another.close)
        self.assertEqual(another.status()['stage'], 'failed')
        self.assertIsNone(another.runtime)

    def test_no_arbitrary_paths_or_browser_bridge(self):
        headers = self.fresh()
        self.assertNotEqual(self.request('POST', '/api/setup/prepare', {'source_stopped': True, 'source_database': '/private'}, headers)[0].status, 200)
        self.assertEqual(self.request('POST', '/coach-chat/v2', {}, headers)[0].status, 404)
        self.assertEqual(self.request('GET', '/.env', headers=headers)[0].status, 404)
        self.assertEqual(self.request('GET', '/core/production.sqlite', headers=headers)[0].status, 404)

    def test_preparation_quick_admission_duplicate_and_interrupted_retry(self):
        self.legacy()
        headers = self.session()
        entered, release = threading.Event(), threading.Event()
        from multisport_coach.production_migration import create_preservation
        def bounded_capture(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return create_preservation(*args, **kwargs)
        with patch('multisport_coach.production_migration.create_preservation', side_effect=bounded_capture):
            result, value = self.request('POST', '/api/setup/prepare', {'source_stopped': True}, headers)
            self.assertEqual(result.status, 202)
            self.assertTrue(entered.wait(2))
            attempt = self.host.preparation['attempt_id']
            result, duplicate = self.request('POST', '/api/setup/prepare', {'source_stopped': True}, headers)
            self.assertEqual(result.status, 202)
            self.assertEqual(duplicate['preparation']['attempt_id'], attempt)
            self.assertEqual(self.request('GET', '/api/setup/status', headers=headers)[1]['stage'], 'preparing')
            release.set()
            self.host.preparation_thread.join(timeout=10)
        self.assertEqual(self.host.status(self.host.identity.session({key.lower(): value for key,value in headers.items()}, '/api/hassio_ingress/synthetic', 'known-administrator')[0].principal)['stage'], 'review')

    def test_interrupted_attempt_is_retained_and_new_attempt_uses_new_path(self):
        self.legacy()
        old = self.data / 'migration-attempts' / 'old-attempt'
        old.mkdir(parents=True)
        (old / 'partial').write_bytes(b'partial-private-evidence')
        self.host.close()
        (self.data / 'canonical-preparation.json').write_text(json.dumps({'state': 'running', 'attempt_id': 'old-attempt'}))
        self.host = NativeHost(self.data, verify_core=False, start_workers=False, bridge_port=0)
        self.addCleanup(self.host.close)
        self.assertEqual(self.host.status()['stage'], 'interrupted')
        headers = self.session()
        self.assertEqual(self.request('POST', '/api/setup/prepare', {'source_stopped': True}, headers)[0].status, 202)
        self.host.preparation_thread.join(timeout=10)
        self.assertNotEqual(self.host.preparation['attempt_id'], 'old-attempt')
        self.assertEqual((old / 'partial').read_bytes(), b'partial-private-evidence')
        self.assertEqual(self.host.preparation['state'], 'completed')

    def test_bridge_ui_enable_rotate_revoke_and_secret_free_status(self):
        headers = self.fresh()
        config = {'allowed_origins': ['http://127.0.0.1:8100'], 'peer_networks': ['127.0.0.0/8']}
        self.assertEqual(self.request('POST', '/api/native/bridge/enable', config, dict(headers, **{'X-CSRF-Token': 'invalid'}))[0].status, 403)
        result, enabled = self.request('POST', '/api/native/bridge/enable', config, headers)
        self.assertEqual(result.status, 200, enabled)
        token = enabled['token']
        self.assertTrue(enabled['enabled'])
        def bridge(key, target='/coach-chat/v2'):
            connection = http.client.HTTPConnection('127.0.0.1', self.host.bridge_server.server_port, timeout=3)
            connection.request('POST', target, json.dumps({'kind': 'protocol', 'operation': 'negotiate', 'data': {'version': 2}}), {'Host': '127.0.0.1:8100', 'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
            response = connection.getresponse()
            status = response.status
            response.read()
            connection.close()
            return status
        self.assertEqual(bridge(token), 200)
        self.assertEqual(bridge(token, '/'), 404)
        result, status = self.request('GET', '/api/native/bridge/status', headers=headers)
        self.assertNotIn('token', status)
        self.assertNotIn(token, result.body.decode())
        _, rotated = self.request('POST', '/api/native/bridge/rotate', {}, headers)
        self.assertNotEqual(rotated['token'], token)
        self.assertEqual(rotated['revision'], enabled['revision'] + 1)
        self.assertEqual(bridge(token), 401)
        self.assertEqual(bridge(rotated['token']), 200)
        _, revoked = self.request('POST', '/api/native/bridge/revoke', {}, headers)
        self.assertFalse(revoked['enabled'])
        self.assertEqual(revoked['revision'], rotated['revision'] + 1)
        self.assertNotIn('token', revoked)
        self.assertEqual(bridge(rotated['token']), 401)
        with self.host.runtime.database.read() as tx:
            self.assertNotIn(token, json.dumps(tx.vector()))
        self.assertEqual(self.request('GET', '/', headers=headers)[0].status, 200)

    def test_bridge_settings_preserve_key_and_update_live_narrow_policy(self):
        headers = self.fresh()
        original = {'allowed_origins': ['http://192.168.1.10:8100'], 'peer_networks': ['192.168.1.20/32']}
        _, enabled = self.request('POST', '/api/native/bridge/enable', original, headers)
        token_path = self.data / 'canonical-bridge.token'
        token_bytes, token_stat = token_path.read_bytes(), token_path.stat()
        listener, thread = self.host.bridge_server, self.host.bridge_thread
        payload = dict(original, peer_networks=['192.168.1.21/32'], expected_revision=enabled['revision'])
        result, saved = self.request('POST', '/api/native/bridge/settings', payload, headers)
        self.assertEqual(result.status, 200, saved)
        self.assertEqual(saved['revision'], enabled['revision'] + 1)
        self.assertTrue(saved['enabled'])
        self.assertNotIn('token', saved)
        self.assertNotIn(enabled['token'], result.body.decode())
        self.assertEqual(token_path.read_bytes(), token_bytes)
        self.assertEqual(token_path.stat().st_mtime_ns, token_stat.st_mtime_ns)
        self.assertIs(self.host.bridge_server, listener)
        self.assertIs(self.host.bridge_thread, thread)
        request_headers = {'Host': '192.168.1.10:8100', 'Authorization': 'Bearer ' + enabled['token'], 'Content-Type': 'application/json'}
        body = json.dumps({'kind': 'protocol', 'operation': 'negotiate', 'data': {'version': 2}}).encode()
        self.assertEqual(self.host.bridge_router.handle('POST', '/coach-chat/v2', request_headers, body, peer='192.168.1.20').status, 403)
        self.assertEqual(self.host.bridge_router.handle('POST', '/coach-chat/v2', request_headers, body, peer='192.168.1.21').status, 200)
        self.assertEqual(self.host.bridge_router.handle('POST', '/api/native/bridge/settings', request_headers, body, peer='192.168.1.21').status, 404)
        with self.host.runtime.database.read() as tx:
            audits = tx.list('host_bridge_settings_audit', 'ha-athlete')
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]['payload']['actor'], 'ha-user:known-administrator')
        self.assertTrue(audits[0]['payload']['key_preserved'])
        self.assertNotIn(enabled['token'], json.dumps(audits))
        self.assertEqual(json.loads((self.data / 'canonical-bridge.json').read_text())['revision'], saved['revision'])
        # Rejected replay leaves the complete policy and credential untouched.
        snapshot = (self.data / 'canonical-bridge.json').read_bytes()
        self.assertEqual(self.request('POST', '/api/native/bridge/settings', payload, headers)[0].status, 409)
        self.assertEqual((self.data / 'canonical-bridge.json').read_bytes(), snapshot)
        self.assertEqual(token_path.read_bytes(), token_bytes)
        self.assertEqual(token_path.stat().st_mtime_ns, token_stat.st_mtime_ns)

    def test_bridge_settings_reject_invalid_scope_authority_and_activation(self):
        from dataclasses import replace
        headers = self.fresh()
        config = {'allowed_origins': ['http://127.0.0.1:8100'], 'peer_networks': ['127.0.0.1/32']}
        _, enabled = self.request('POST', '/api/native/bridge/enable', config, headers)
        payload = dict(config, expected_revision=enabled['revision'])
        snapshot = (self.data / 'canonical-bridge.json').read_bytes()
        token_path = self.data / 'canonical-bridge.token'
        token, stamp = token_path.read_bytes(), token_path.stat().st_mtime_ns
        for changes in ({'peer_networks': ['0.0.0.0/0']}, {'peer_networks': ['8.8.8.8/32']},
                        {'peer_networks': ['192.168.1.20/24']}, {'peer_networks': []},
                        {'allowed_origins': ['http://example.com:8100/path']}, {'enabled': True},
                        {'token': 'synthetic-unaccepted-key'}, {'expected_revision': True}):
            result, _ = self.request('POST', '/api/native/bridge/settings', dict(payload, **changes), headers)
            self.assertEqual(result.status, 400, changes)
        for unsafe in (dict(headers, **{'X-CSRF-Token': 'invalid'}), dict(headers, Origin='https://foreign.example'),
                       {key: value for key, value in headers.items() if key != 'Cookie'}):
            self.assertIn(self.request('POST', '/api/native/bridge/settings', payload, unsafe)[0].status, (400, 401, 403))
        principal = self.host.identity.session({key.lower(): value for key, value in headers.items()}, '/api/hassio_ingress/synthetic', 'known-administrator')[0].principal
        with self.assertRaises(StorageError) as denied:
            self.host.bridge_action('settings', payload, replace(principal, role='mcp'))
        self.assertEqual(denied.exception.code, 'forbidden')
        self.assertEqual((self.data / 'canonical-bridge.json').read_bytes(), snapshot)
        self.assertEqual((token_path.read_bytes(), token_path.stat().st_mtime_ns), (token, stamp))
        _, revoked = self.request('POST', '/api/native/bridge/revoke', {}, headers)
        self.assertEqual(self.request('POST', '/api/native/bridge/settings', dict(payload, expected_revision=revoked['revision']), headers)[0].status, 409)
        self.assertFalse(self.host.bridge_enabled)
        self.assertEqual(token_path.read_bytes(), b'')

    def test_bridge_legacy_revision_and_settings_failure_leave_old_policy(self):
        headers = self.fresh()
        config = {'allowed_origins': ['http://127.0.0.1:8100'], 'peer_networks': ['127.0.0.1/32']}
        self.request('POST', '/api/native/bridge/enable', config, headers)
        # Existing releases stored these three fields with no revision.
        legacy = dict(config, enabled=True)
        (self.data / 'canonical-bridge.json').write_text(json.dumps(legacy))
        self.host._load_bridge()
        self.assertEqual(self.host.bridge_status()['revision'], 0)
        token_path = self.data / 'canonical-bridge.token'
        token, stamp = token_path.read_bytes(), token_path.stat().st_mtime_ns
        router = self.host.bridge_router
        payload = dict(config, expected_revision=0)
        with patch('multisport_coach.storage.database.Transaction.put', side_effect=StorageError('unavailable')):
            self.assertEqual(self.request('POST', '/api/native/bridge/settings', payload, headers)[0].status, 409)
        self.assertIs(self.host.bridge_router, router)
        self.assertEqual(json.loads((self.data / 'canonical-bridge.json').read_text()), legacy)
        with patch('app.canonical_host.atomic_json', side_effect=OSError('synthetic write failure')):
            self.assertEqual(self.request('POST', '/api/native/bridge/settings', payload, headers)[0].status, 409)
        self.assertIs(self.host.bridge_router, router)
        self.assertEqual(json.loads((self.data / 'canonical-bridge.json').read_text()), legacy)
        self.assertEqual((token_path.read_bytes(), token_path.stat().st_mtime_ns), (token, stamp))
        result, saved = self.request('POST', '/api/native/bridge/settings', payload, headers)
        self.assertEqual(result.status, 200, saved)
        self.assertEqual(saved['revision'], 1)

    def test_failed_runtime_prevents_settings_publish_after_audit(self):
        from multisport_coach.storage.database import Transaction
        headers = self.fresh()
        config = {'allowed_origins': ['http://127.0.0.1:8100'], 'peer_networks': ['127.0.0.1/32']}
        _, enabled = self.request('POST', '/api/native/bridge/enable', config, headers)
        policy_path, token_path = self.data / 'canonical-bridge.json', self.data / 'canonical-bridge.token'
        policy, token = policy_path.read_bytes(), token_path.read_bytes()
        router = self.host.bridge_router
        original_put = Transaction.put
        def fail_after_audit(tx, *args, **kwargs):
            result = original_put(tx, *args, **kwargs)
            if args[0] == 'host_bridge_settings_audit':
                self.host.runtime._mark_failed('synthetic_failure', StorageError('unavailable'))
            return result
        with patch.object(Transaction, 'put', fail_after_audit):
            self.assertEqual(self.request('POST', '/api/native/bridge/settings', dict(config, expected_revision=enabled['revision']), headers)[0].status, 409)
        self.assertEqual(policy_path.read_bytes(), policy)
        self.assertEqual(token_path.read_bytes(), token)
        self.assertIs(self.host.bridge_router, router)

    def test_malformed_optional_bridge_does_not_prevent_ingress(self):
        self.fresh()
        self.host.close()
        (self.data / 'canonical-bridge.json').write_text('{bad-private-config')
        self.host = NativeHost(self.data, verify_core=False, start_workers=False, bridge_port=0)
        self.addCleanup(self.host.close)
        self.assertEqual(self.host.status()['stage'], 'ready')
        headers = self.session()
        _, status = self.request('GET', '/api/native/bridge/status', headers=headers)
        self.assertEqual(status['code'], 'connector_configuration_needs_review')
        self.assertFalse(status['enabled'])
        self.assertEqual(self.request('GET', '/', headers=headers)[0].status, 200)

    def test_native_socket_bounds_early_deny_headers_and_absolute_body_deadline(self):
        def run_server(development=False):
            self.host.identity.development = development
            server = NativeServer(('127.0.0.1', 0), self.host)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            return server
        server = run_server()
        with socket.create_connection(('127.0.0.1', server.server_port), timeout=2) as connection:
            started = time.monotonic()
            connection.sendall(b'POST /api/setup/fresh HTTP/1.1\r\nHost: ha.example\r\nContent-Length: 100000\r\n\r\n')
            response = connection.recv(4096)
            self.assertIn(b' 403 ', response)
            self.assertLess(time.monotonic() - started, 1)
        with socket.create_connection(('127.0.0.1', server.server_port), timeout=2) as connection:
            connection.sendall(b'GET /healthz HTTP/1.1\r\nHost: ha.example\r\nX-Large: ' + b'a' * 17000 + b'\r\n\r\n')
            self.assertIn(b' 431 ', connection.recv(4096))
        self.host.identity.development = True
        with socket.create_connection(('127.0.0.1', server.server_port), timeout=2) as connection:
            connection.sendall(b'POST /api/setup/fresh HTTP/1.1\r\nHost: localhost\r\nContent-Length: 100\r\n\r\n{}')
            connection.shutdown(socket.SHUT_WR)
            self.assertIn(b' 400 ', connection.recv(4096))
        with patch('app.canonical_host.REQUEST_SECONDS', .25):
            with socket.create_connection(('127.0.0.1', server.server_port), timeout=2) as connection:
                connection.sendall(b'POST /api/setup/fresh HTTP/1.1\r\nHost: localhost\r\nContent-Length: 100\r\n\r\n')
                started = time.monotonic()
                for _ in range(10):
                    try:
                        connection.sendall(b' ')
                    except OSError:
                        break
                    time.sleep(.06)
                try:
                    received = connection.recv(4096)
                except OSError:
                    received = b''
                self.assertLess(time.monotonic() - started, 1)
                self.assertTrue(not received or b' 400 ' in received)

    def test_native_server_dev_only_loopback_and_health(self):
        with self.assertRaises(ValueError):
            development = NativeHost(self.data / 'dev', development=True, verify_core=False, start_workers=False, bridge_port=0)
            self.addCleanup(development.close)
            NativeServer(('0.0.0.0', 0), development)
        with NativeServer(('127.0.0.1', 0), self.host) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
                connection.request('GET', '/healthz')
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertTrue(json.loads(response.read())['canonical'])
                connection.close()
            finally:
                server.shutdown()
                worker.join(timeout=5)

if __name__ == '__main__':
    unittest.main()
