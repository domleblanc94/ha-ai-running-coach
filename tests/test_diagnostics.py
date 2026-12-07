from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sqlite3
from fixture_cleanup import SharingRetryTemporaryDirectory
import unittest
from unittest.mock import patch

from ai_running_coach.app import diagnostics, hr_learning
from ai_running_coach.app.runtime import Runtime
from ai_running_coach.app.storage import atomic_json


PROFILE = '# Athlete\n**Heart Rate Zones:** Not configured\n**Weekly Availability:** 3 days\n'
PRIVATE = 'private-athlete-note-and-key-must-not-be-logged'


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temporary = SharingRetryTemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name) / 'data'
        self.app = Runtime(self.data)
        self.app.save_config({'gemini_api_key': 'synthetic-not-a-real-key', 'source': 'offline'})
        self.app.save_profile(PROFILE)

    def ledger(self, rows):
        path = self.app.workspace / 'ai_coach_master.sqlite'
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS coach_api_requests (
                id INTEGER PRIMARY KEY, started_at TEXT, status TEXT, error TEXT, request_kind TEXT)''')
            conn.executemany('INSERT INTO coach_api_requests VALUES (?, ?, ?, ?, ?)', rows)
        return path

    def test_existing_failure_recovers_only_matching_request_without_writes_or_network(self):
        started = datetime.now(timezone.utc) - timedelta(minutes=4)
        finished = started + timedelta(minutes=1)
        ledger = self.ledger([
            (1, (started - timedelta(seconds=1)).isoformat(), 'failed', 'gemini API HTTP 401: old', 'daily'),
            (2, (started + timedelta(seconds=1)).isoformat(), 'failed', 'gemini API HTTP 429: ' + PRIVATE, 'daily'),
            (3, (finished + timedelta(seconds=1)).isoformat(), 'failed', 'gemini API HTTP 404: later', 'daily'),
        ])
        state = self.app._state()
        state['last_run'] = {'action': 'new_plan', 'status': 'failed', 'code': 'pipeline_failed',
                             'message': 'Coach run did not complete.', 'started_at': started.isoformat(),
                             'finished_at': finished.isoformat()}
        atomic_json(self.app.state_file, state)
        files = [ledger, self.app.state_file, self.app.workspace / 'athlete.md', self.app.workspace / '.env']
        before = {path: path.read_bytes() for path in files}
        log = io.StringIO()
        with patch.object(Runtime, '_command', side_effect=AssertionError('No subprocess permitted')), redirect_stdout(log):
            recovered = Runtime(self.data)
            run = recovered.status()['last_run']
            self.assertEqual(recovered.health()['status'], 'error')
        self.assertEqual(run['code'], 'provider_quota')
        self.assertEqual(run['stage'], 'coaching')
        self.assertEqual(run['request_attempts'], 1)
        self.assertIn('not been published yet', run['message'])
        self.assertIn('[coaching/provider_quota]', log.getvalue())
        self.assertNotIn(PRIVATE, json.dumps(run) + log.getvalue())
        self.assertEqual(before, {path: path.read_bytes() for path in files})

    def test_current_pipeline_and_request_take_precedence_over_later_stderr(self):
        started = datetime.now(timezone.utc)
        stamp = started.isoformat()
        report = self.app.workspace / 'pipeline_status.json'
        old_auth = {'code': 'key_rejected', 'state': 'action_required',
                    'checked_at': (started - timedelta(days=1)).isoformat()}
        atomic_json(report, {'attempted_at': stamp, 'errors': ['Activity sync failed; showing saved data'],
                             'garmin_auth': old_auth})
        code, _ = self.app._failure(started, None, command_failure='workspace_permissions')
        self.assertEqual(code, 'activity_sync_failed')
        old_auth['checked_at'] = stamp
        atomic_json(report, {'attempted_at': stamp, 'errors': ['Activity sync failed; showing saved data'],
                             'garmin_auth': old_auth})
        self.assertEqual(self.app._failure(started, None)[0], 'garmin_auth')
        atomic_json(report, {'attempted_at': stamp, 'errors': [
            'Coach review pending; previous review retained', 'Dashboard generation failed; previous HTML retained']})
        request = (stamp, 'failed', 'gemini API HTTP 400: Daily coaching API request budget exhausted;')
        self.assertEqual(self.app._failure(started, request, command_failure='workspace_permissions')[0], 'provider_request')
        self.assertIsNone(diagnostics.command_failure('ERROR:root:ai_coach.py failed: ' + request[2]))
        for envelope in ('response was not JSON', 'unexpected response envelope', 'text response was missing'):
            with self.subTest(envelope=envelope):
                self.assertEqual(diagnostics.request_failure('failed', 'gemini API: ' + envelope), 'response_invalid')
        self.assertEqual(diagnostics.request_failure('invalid', 'Multiple-running-session conflict: synthetic date'), 'multiple_runs_conflict')
        self.assertEqual(diagnostics.failure_stage('multiple_runs_conflict'), 'coaching')

    def test_new_plan_operation_diagnostic_matches_only_fixed_invalid_error(self):
        for error, code in {
            'A new plan requires added sessions with new unique IDs.': 'new_plan_operations',
            'Added session ID already exists or was retired.': 'session_id_conflict',
            'Pool workout length must match the explicitly configured athlete pool length.': 'pool_workout_conflict',
        }.items():
            with self.subTest(code=code):
                self.assertEqual(diagnostics.request_failure('invalid', error), code)
                self.assertEqual(diagnostics.failure_stage(code), 'coaching')
                self.assertIsNone(diagnostics.request_failure('failed', error))
                self.assertEqual(diagnostics.request_failure('invalid', error + ' ' + PRIVATE), 'response_invalid')
        self.assertEqual(diagnostics.request_failure('invalid', 'Race-day session conflict: ' + PRIVATE), 'race_day_conflict')
        self.assertEqual(diagnostics.failure_stage('race_day_conflict'), 'coaching')
        self.assertNotIn(PRIVATE, diagnostics.MESSAGES['race_day_conflict'])

    def test_saved_generic_new_plan_failure_gets_safe_readonly_diagnostic(self):
        started = datetime.now(timezone.utc) - timedelta(minutes=4)
        finished = started + timedelta(minutes=1)
        ledger = self.ledger([
            (1, (started + timedelta(seconds=1)).isoformat(), 'invalid',
             'A new plan requires added sessions with new unique IDs.', 'daily'),
            (2, (finished + timedelta(seconds=1)).isoformat(), 'invalid', PRIVATE, 'daily'),
        ])
        last = {'action': 'new_plan', 'status': 'failed', 'code': 'response_invalid', 'stage': 'coaching',
                'message': diagnostics.MESSAGES['response_invalid'], 'started_at': started.isoformat(),
                'finished_at': finished.isoformat(), 'request_attempts': 1}
        state = self.app._state()
        state['last_run'] = last
        atomic_json(self.app.state_file, state)
        files = [ledger, self.app.state_file, self.app.workspace / 'athlete.md', self.app.workspace / '.env']
        before = {path: path.read_bytes() for path in files}
        with patch.object(self.app, '_command', side_effect=AssertionError('Status must not run the coach')):
            recovered = self.app.status()['last_run']
        self.assertEqual(recovered['code'], 'new_plan_operations')
        self.assertEqual(recovered['request_attempts'], 1)
        self.assertEqual(recovered['stage'], 'coaching')
        self.assertNotIn(PRIVATE, json.dumps(recovered))
        self.assertEqual(before, {path: path.read_bytes() for path in files})
        state['last_run'] = dict(last, started_at=(finished + timedelta(seconds=1)).isoformat(),
                                 finished_at=(finished + timedelta(seconds=2)).isoformat())
        atomic_json(self.app.state_file, state)
        self.assertEqual(self.app.status()['last_run']['code'], 'response_invalid')

    def fixture_provider(self, mode):
        # Modify only this test's installed workspace. The pinned source remains
        # untouched. The exact isolated adapter/engine/rendering code still runs.
        module = self.app.workspace / 'model_provider.py'
        module.write_text(module.read_text(encoding='utf-8') + '''

# Synthetic test transport: any accidental real socket use fails closed.
import json as _fixture_json
import socket as _fixture_socket
from pathlib import Path as _FixturePath
from datetime import date as _FixtureDate, timedelta as _FixtureDelta
def _fixture_no_network(*args, **kwargs):
    raise AssertionError('External network forbidden in diagnostic test')
_fixture_socket.socket.connect = _fixture_no_network
_fixture_socket.create_connection = _fixture_no_network
def _fixture_post(self, path, payload, headers):
    mode = _FixturePath(__file__).with_name('provider_fixture.json').read_text()
    if mode == 'quota':
        raise ProviderError(self.provider, 'request rejected or service unavailable', 429)
    if mode == 'transport':
        raise ProviderError(self.provider, 'transport failure')
    today = _FixtureDate.today().isoformat()
    review = {
        'summary': 'Synthetic review: private-athlete-note-and-key-must-not-be-logged',
        'trajectory': 'insufficient_evidence', 'reviews': [],
        'plan_changes': [{'op': 'add', 'session_id': 'synthetic-easy-run',
            'session': {'id': 'synthetic-easy-run', 'date': today, 'sport': 'running', 'workout_type': 'Easy run',
                        'amount': '20 minutes', 'target': 'Comfortable conversational effort'},
            'reason': 'Synthetic starter run'}],
    }
    if mode == 'review':
        review['plan_changes'] = []
    if mode == 'multisport':
        sessions = [
            {'id': 'z-bike', 'date': today, 'sport': 'cycling', 'workout_type': 'Easy', 'amount': '45 min', 'target': 'Steady', 'brick': {'id': 'linked', 'order': 1}},
            {'id': 'a-run', 'date': today, 'sport': 'running', 'workout_type': 'Easy', 'amount': '20 min', 'target': 'Conversational', 'brick': {'id': 'linked', 'order': 2}},
            {'id': 'pool', 'date': (_FixtureDate.today()+_FixtureDelta(days=1)).isoformat(), 'sport': 'swimming', 'sub_sport': 'lap_swimming', 'workout_type': 'Technique', 'amount': '1000 m', 'target': 'Relaxed'},
        ]
        review['plan_changes'] = [{'op': 'add', 'session_id': s['id'], 'session': s, 'reason': 'Synthetic joint plan'} for s in sessions]
    if mode == 'replace':
        addition = review['plan_changes'][0]
        addition['session_id'] = addition['session']['id'] = 'synthetic-replacement-run'
        review['plan_changes'] = [
            {'op': 'delete', 'session_id': 'synthetic-easy-run', 'session': None,
             'reason': 'Replace the known upcoming session with the new block'}, addition]
    if mode in ('four_runs', 'move_conflict'):
        entries = [('sat-easy', 1, 'easy_run', '7 km'), ('sun-long', 2, 'long_run', '16 km'),
                   ('tue-easy', 4, 'easy_run', '8 km'), ('wed-intervals', 5, 'interval_run', '9 km')]
        if mode == 'move_conflict':
            entries = [('sun-long', 1, 'long_run', '16 km'), ('wed-intervals', 4, 'interval_run', '9 km')]
        review['plan_changes'] = [
            {'op': 'add' if mode == 'four_runs' else 'update', 'session_id': sid,
             'session': {'id': sid, 'date': (_FixtureDate.today() + _FixtureDelta(days=offset)).isoformat(),
                         'sport': 'running', 'workout_type': kind, 'amount': amount,
                         'target': ('Warm-up 2 km easy; 5 x 1 km at controlled hard effort; 250 m easy jog recovery between reps (4 recoveries); cooldown 1 km easy.'
                                    if kind == 'interval_run' else 'Comfortable conversational effort')},
             'reason': 'Synthetic move to an already occupied running day'}
            for sid, offset, kind, amount in entries]
    return {'candidates': [{'content': {'parts': [{'text': _fixture_json.dumps(review)}]},
                           'finishReason': 'MAX_TOKENS' if mode == 'truncated' else 'STOP'}]}
ProviderClient._post = _fixture_post
''', encoding='utf-8')
        (self.app.workspace / 'provider_fixture.json').write_text(mode, encoding='utf-8')

    def test_actual_isolated_first_plan_succeeds_and_failure_retains_dashboard(self):
        self.fixture_provider('success')
        self.app.save_profile(PROFILE + '**HR Zone Learning:** Enabled\n')
        self.app.enqueue('new_plan')
        log = io.StringIO()
        with redirect_stdout(log):
            self.assertTrue(self.app.tick())
        first = self.app.status()['last_run']
        self.assertEqual(first['status'], 'success', first)
        self.assertEqual(first['request_attempts'], 1)
        dashboard = self.app.dashboard()
        self.assertGreater(len(dashboard), 1000)
        self.assertNotIn(PRIVATE, log.getvalue())
        (self.app.workspace / 'provider_fixture.json').write_text('truncated', encoding='utf-8')
        self.app.enqueue('new_plan')
        with redirect_stdout(log):
            self.assertTrue(self.app.tick())
        failure = self.app.status()['last_run']
        self.assertEqual(failure['code'], 'provider_truncated', failure)
        self.assertEqual(failure['request_attempts'], 1)
        self.assertEqual(self.app.dashboard(), dashboard)
        self.assertIn('remains available', failure['message'])
        self.assertIn('[coaching/provider_truncated]', log.getvalue())
        self.assertNotIn(PRIVATE, json.dumps(failure) + log.getvalue())

    def test_actual_new_plan_accepts_redundant_future_delete_and_fresh_addition(self):
        self.fixture_provider('success')
        self.app.enqueue('new_plan')
        self.assertTrue(self.app.tick())
        self.assertEqual(self.app.status()['last_run']['status'], 'success')
        (self.app.workspace / 'provider_fixture.json').write_text('replace', encoding='utf-8')
        self.app.enqueue('new_plan')
        self.assertTrue(self.app.tick())
        last = self.app.status()['last_run']
        self.assertEqual(last['status'], 'success', last)
        self.assertEqual(last['request_attempts'], 1)
        plan = json.loads((self.app.workspace / 'training_plan.json').read_text(encoding='utf-8'))
        self.assertEqual([item['id'] for item in plan['sessions']], ['synthetic-replacement-run'])
        self.assertIn('synthetic-easy-run', plan['retired_session_ids'])
        self.assertEqual(self.app.status()['request_budget']['used'], 2)
        self.assertEqual(self.app.dashboard(), (self.app.workspace / 'dashboard.html').read_bytes())

    def test_actual_joint_multisport_plan_uses_one_request_and_publishes_all_disciplines(self):
        self.fixture_provider('multisport')
        self.app.save_profile(PROFILE + '**Training Mode:** triathlon\n**Pool Length:** 25 m\n')
        self.app.enqueue('new_plan')
        self.assertTrue(self.app.tick())
        last = self.app.status()['last_run']
        self.assertEqual(last['status'], 'success', last)
        self.assertEqual(last['request_attempts'], 1)
        self.assertEqual(self.app.status()['request_budget']['used'], 1)
        saved = json.loads((self.app.workspace / 'training_plan.json').read_text(encoding='utf-8'))
        self.assertEqual({s['sport'] for s in saved['sessions']}, {'running', 'cycling', 'swimming'})
        self.assertEqual([s['brick']['order'] for s in saved['sessions'] if s.get('brick')], [2, 1])
        self.assertIn(b'"pool_length_metres": 25.0', self.app.dashboard())
        self.assertIn(b'const trainingMode = "triathlon"', self.app.dashboard())

    def test_actual_provider_failure_and_budget_exhaustion_do_not_silently_retry(self):
        self.fixture_provider('transport')
        for expected_code, attempts in [('provider_transport', 1), ('provider_transport', 1), ('daily_budget', 0)]:
            self.app.enqueue('new_plan')
            log = io.StringIO()
            with redirect_stdout(log):
                self.assertTrue(self.app.tick())
            last = self.app.status()['last_run']
            self.assertEqual(last['code'], expected_code, last)
            self.assertEqual(last['request_attempts'], attempts)
            self.assertEqual(last['stage'], 'coaching')
            self.assertIsNone(self.app.dashboard())
            self.assertIn('Request attempts: ' + str(attempts), log.getvalue())
        with closing(sqlite3.connect(self.app.workspace / 'ai_coach_master.sqlite')) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM coach_api_requests').fetchone()[0], 2)

    def test_actual_manual_extra_first_plan_keeps_learning_and_normal_limit(self):
        self.fixture_provider('transport')
        self.app.save_profile(PROFILE + '**HR Zone Learning:** Enabled\n')
        for _ in range(2):
            self.app.enqueue('new_plan')
            self.assertTrue(self.app.tick())
            self.assertEqual(self.app.status()['last_run']['code'], 'provider_transport')
        allowance = self.app.status()['request_budget']
        self.assertEqual(allowance['used'], 2)
        self.assertTrue(allowance['extra_available'])
        (self.app.workspace / 'provider_fixture.json').write_text('success', encoding='utf-8')
        approval = {'date': datetime.now(timezone.utc).date().isoformat(), 'confirmed': True}
        self.app.enqueue('new_plan', manual_extra=approval)
        self.assertTrue(self.app.tick())
        status = self.app.status()
        self.assertEqual(status['last_run']['status'], 'success', status['last_run'])
        self.assertEqual(status['last_run']['request_attempts'], 1)
        self.assertEqual(status['config']['daily_request_limit'], 2)
        self.assertEqual(status['request_budget']['used'], 3)
        self.assertTrue(status['request_budget']['extra_used'])
        self.assertTrue(status['hr_learning']['enabled'])
        self.assertGreater(len(self.app.dashboard()), 1000)
        with closing(sqlite3.connect(self.app.workspace / 'ai_coach_master.sqlite')) as conn:
            kinds = conn.execute('SELECT request_kind FROM coach_api_requests ORDER BY id').fetchall()
            snapshot = json.loads(conn.execute('SELECT input_snapshot_json FROM coach_api_requests ORDER BY id DESC LIMIT 1').fetchone()[0])
        self.assertEqual(kinds, [('daily',), ('daily',), ('manual_override',)])
        self.assertEqual(snapshot['question'], hr_learning.LEARNING_QUESTION)
        self.assertEqual(snapshot['manual_approval']['date'], approval['date'])
        self.assertEqual(snapshot['manual_approval']['normal_daily_limit'], 2)
        with self.assertRaises(ValueError):
            self.app.enqueue('new_plan', manual_extra=approval)
        self.assertFalse(self.app.tick())

    def test_actual_failed_extra_is_one_request_and_keeps_last_good_dashboard(self):
        self.fixture_provider('success')
        self.app.enqueue('new_plan')
        self.assertTrue(self.app.tick())
        dashboard = self.app.dashboard()
        (self.app.workspace / 'provider_fixture.json').write_text('transport', encoding='utf-8')
        self.app.enqueue('new_plan')
        self.assertTrue(self.app.tick())
        self.app.enqueue('new_plan', manual_extra={'date': datetime.now(timezone.utc).date().isoformat(), 'confirmed': True})
        self.assertTrue(self.app.tick())
        last = self.app.status()['last_run']
        self.assertEqual(last['code'], 'provider_transport', last)
        self.assertEqual(last['request_attempts'], 1)
        self.assertEqual(self.app.dashboard(), dashboard)
        self.assertFalse(self.app.tick())
        self.assertEqual(self.app.status()['request_budget']['used'], 3)
        self.assertFalse(self.app.status()['request_budget']['extra_available'])
        self.assertEqual(list(self.app.workspace.rglob('*.pyc')), [])

    def test_actual_manual_extra_reviews_existing_plan_with_learning(self):
        self.fixture_provider('success')
        self.app.save_profile(PROFILE + '**HR Zone Learning:** Enabled\n')
        self.app.enqueue('new_plan')
        self.assertTrue(self.app.tick())
        self.assertEqual(self.app.status()['last_run']['status'], 'success')
        plan_path = self.app.workspace / 'training_plan.json'
        sessions = json.loads(plan_path.read_text(encoding='utf-8'))['sessions']
        self.app.save_profile(self.app.profile() + '**Recent Report:** A synthetic fresh observation.\n')
        (self.app.workspace / 'provider_fixture.json').write_text('transport', encoding='utf-8')
        self.app.enqueue('run_now')
        self.assertTrue(self.app.tick())
        self.assertEqual(self.app.status()['last_run']['code'], 'provider_transport')
        (self.app.workspace / 'provider_fixture.json').write_text('review', encoding='utf-8')
        self.app.enqueue('run_now', manual_extra={'date': datetime.now(timezone.utc).date().isoformat(), 'confirmed': True})
        self.assertTrue(self.app.tick())
        last = self.app.status()['last_run']
        self.assertEqual(last['status'], 'success', last)
        self.assertEqual(last['action'], 'run_now')
        self.assertEqual(last['request_attempts'], 1)
        self.assertEqual(json.loads(plan_path.read_text(encoding='utf-8'))['sessions'], sessions)
        with closing(sqlite3.connect(self.app.workspace / 'ai_coach_master.sqlite')) as conn:
            kinds = conn.execute('SELECT request_kind,status FROM coach_api_requests ORDER BY id').fetchall()
            snapshot = json.loads(conn.execute('SELECT input_snapshot_json FROM coach_api_requests ORDER BY id DESC LIMIT 1').fetchone()[0])
        self.assertEqual(kinds, [('daily', 'complete'), ('daily', 'failed'), ('manual_override', 'complete')])
        self.assertEqual(snapshot['question'], hr_learning.LEARNING_QUESTION)
        self.assertFalse(snapshot['plan'].get('new_plan_requested'))
        self.assertTrue(self.app.status()['request_budget']['extra_used'])
        self.assertFalse(self.app.tick())

    def test_actual_off_day_plan_reports_availability_without_publishing(self):
        self.fixture_provider('success')
        weekdays = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')
        tomorrow = weekdays[(datetime.now(timezone.utc).weekday() + 1) % 7]
        self.app.save_profile(PROFILE.replace('3 days', tomorrow))
        profile = self.app.profile()
        self.app.enqueue('new_plan')
        log = io.StringIO()
        with redirect_stdout(log):
            self.assertTrue(self.app.tick())
        last = self.app.status()['last_run']
        self.assertEqual(last['code'], 'availability_conflict', last)
        self.assertEqual(last['stage'], 'coaching')
        self.assertEqual(last['request_attempts'], 1)
        self.assertIn('selected days', last['message'])
        self.assertIsNone(self.app.dashboard())
        self.assertEqual(self.app.profile(), profile)
        self.assertNotIn(PRIVATE, json.dumps(last) + log.getvalue())
        self.assertIn('[coaching/availability_conflict]', log.getvalue())

    def test_actual_invalid_moves_are_rejected_without_changing_saved_plan(self):
        self.fixture_provider('four_runs')
        self.app.enqueue('new_plan')
        self.assertTrue(self.app.tick())
        initial = self.app.status()['last_run']
        self.assertEqual(initial['status'], 'success', initial)
        paths = [self.app.workspace / name for name in ('athlete.md', 'training_plan.json', 'training_plan.md')]
        before = {path: path.read_bytes() for path in paths}
        dashboard = self.app.dashboard()
        (self.app.workspace / 'provider_fixture.json').write_text('move_conflict', encoding='utf-8')
        self.app.enqueue('run_now')
        self.assertTrue(self.app.tick())
        last = self.app.status()['last_run']
        self.assertEqual(last['code'], 'multiple_runs_conflict', last)
        self.assertEqual(last['stage'], 'coaching')
        self.assertEqual(last['request_attempts'], 1)
        self.assertEqual(before, {path: path.read_bytes() for path in paths})
        self.assertEqual(self.app.dashboard(), dashboard)
        self.assertFalse(self.app.tick())


if __name__ == '__main__':
    unittest.main()
