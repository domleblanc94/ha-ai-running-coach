"""Native HA ingress and canonical host; legacy workers are never constructed."""
from contextlib import ExitStack
from dataclasses import dataclass
import base64
import hashlib
import hmac
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.client import LineTooLong
import socket
import json
import logging
from pathlib import Path
import re
import secrets
import signal
import sys
import threading
import time
import uuid
import os
from urllib.parse import urlsplit, parse_qs

from .storage import atomic_json, checked, checked_root, check_tree, file_lock, private_directory, atomic_write

INGRESS_PEER = '172.30.32.2'
COOKIE = 'coach_native_session'
WEB = Path(__file__).with_name('web')
MAX_BODY = 5 * 1024 * 1024
REQUEST_SECONDS = 10


def source_action_notice(_notice):
    # This public sink deliberately ignores provider/error fields. Logs contain
    # only actionable fixed guidance, never credentials, URLs or response data.
    logging.getLogger(__name__).warning('Input required: check/update Garmin key in Connections')


def load_core():
    """Import only the immutable, hash-pinned bundled application."""
    core = checked_root(Path(__file__).resolve().parent.parent / 'core')
    manifest_data = checked(core / 'release-manifest.json').read_bytes()
    pin = json.loads(checked(core.parent / 'core-pin.json').read_bytes())
    if hashlib.sha256(manifest_data).hexdigest() != pin['manifest_sha256']:
        raise RuntimeError('Bundled core pin mismatch')
    manifest = json.loads(manifest_data)
    for entry in manifest['files']:
        relative = Path(entry['path'])
        if relative.is_absolute() or '..' in relative.parts:
            raise RuntimeError('Invalid bundled core path')
        path = checked_root(core / relative)
        if not path.is_relative_to(core) or hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
            raise RuntimeError('Bundled core file mismatch')
    sys.path.insert(0, str(core))


def _json(value, status=200):
    from multisport_coach.host_transport import HTTPResponse
    return HTTPResponse(status, json.dumps(value, allow_nan=False).encode(), {'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


def _error(code, status=403):
    return _json({'ok': False, 'error': {'code': code, 'message': 'Request rejected. Refresh saved state and review setup.'}}, status)


class NativeIdentity:
    """Peer-bound HA identity with HMAC session/CSRF and prefix-scoped cookies."""
    def __init__(self, development=False, secret=None, clock=time.time):
        self.development, self.secret, self.clock = development, secret or secrets.token_bytes(32), clock

    def boundary(self, peer, headers):
        if not (peer == '127.0.0.1' if self.development else peer == INGRESS_PEER):
            raise ValueError('Untrusted ingress')
        host = headers.get('host', '')
        if not 0 < len(host) <= 255 or not re.fullmatch(r'[A-Za-z0-9.\-\[\]:]+', host):
            raise ValueError('Invalid Host')
        parsed = urlsplit('http://' + host)
        if not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('Invalid Host')
        _ = parsed.port
        origin = headers.get('origin')
        if origin:
            parsed_origin = urlsplit(origin)
            if parsed_origin.scheme not in {'http', 'https'} or parsed_origin.netloc != host or parsed_origin.path or parsed_origin.query or parsed_origin.fragment or parsed_origin.username:
                raise ValueError('Invalid Origin')
        prefixes = [headers[name].rstrip('/') for name in ('x-ingress-path', 'x-forwarded-prefix') if headers.get(name)] if not self.development else []
        if len(set(prefixes)) > 1:
            raise ValueError('Inconsistent ingress path')
        prefix = prefixes[0] if prefixes else ''
        if prefix and (len(prefix) > 512 or not re.fullmatch(r'(?:/[A-Za-z0-9_\-]+)+', prefix)):
            raise ValueError('Invalid ingress path')
        user = 'development-human' if self.development else headers.get('x-remote-user-id')
        if not isinstance(user, str) or not re.fullmatch(r'[A-Za-z0-9_\-]{1,128}', user):
            user = None
        return host, origin, prefix, user

    def _mac(self, value):
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest()

    def session(self, headers, prefix, user, *, issue=False):
        if user is None:
            return None, None
        token = None
        try:
            cookie = SimpleCookie()
            cookie.load(headers.get('cookie', ''))
            token = cookie[COOKIE].value
            payload, signature = token.rsplit('.', 1)
            if not hmac.compare_digest(signature, self._mac(payload)):
                raise ValueError()
            data = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
            if data['u'] != user or data['p'] != prefix or not self.clock() < data['exp'] <= self.clock() + 43200:
                raise ValueError()
        except Exception:
            token = None
        published = None
        if token is None and issue:
            data = {'u': user, 'p': prefix, 'exp': int(self.clock()) + 43200, 'n': secrets.token_hex(16)}
            payload = base64.urlsafe_b64encode(json.dumps(data, separators=(',', ':')).encode()).decode().rstrip('=')
            token = payload + '.' + self._mac(payload)
            secure = '; Secure' if headers.get('x-forwarded-proto') == 'https' or headers.get('origin', '').startswith('https://') else ''
            published = COOKIE + '=' + token + '; HttpOnly; SameSite=Strict; Path=' + (prefix + '/' if prefix else '/') + secure
        if token is None:
            return None, None
        from multisport_coach.domain import Principal
        from multisport_coach.host_transport import AuthSession
        return AuthSession(Principal('ha-local', 'ha-user:' + user, 'ha-athlete'), token, self._mac('csrf:' + token)), published


class NativeHost:
    def __init__(self, data_dir, *, development=False, verify_core=True, start_workers=True, bridge_port=8100):
        if verify_core:
            load_core()
        self.data = private_directory(checked_root(data_dir))
        self.workspace = self.data / 'workspace'
        self.target = self.data / 'canonical'
        self.bundle = self.data / 'canonical-preservation'
        self.identity = NativeIdentity(development)
        self.stack = ExitStack()
        self.runtime = self.jobs = self.secrets = None
        self.bridge_server = self.bridge_thread = self.bridge_router = None
        self.bridge_port = bridge_port
        self.bridge_enabled = False
        self.bridge_config = {}
        self.bridge_error = None
        self.worker = None
        self.preparation_thread = None
        self.preparation_file = self.data / 'canonical-preparation.json'
        self.preparation = None
        self.start_workers = start_workers
        self.failure = None
        self.lock = threading.RLock()
        # Keep the old scheduler's exact OS lock for the complete new lifecycle.
        try:
            self.stack.enter_context(file_lock(self.data / '.run.lock', blocking=False))
            if checked(self.preparation_file).is_file():
                self.preparation = json.loads(self.preparation_file.read_bytes())
                if self.preparation.get('state') in {'queued', 'running'}:
                    self._preparation_state('interrupted', message='Preparation was interrupted. Its private attempt remains preserved; confirm source shutdown to start a new attempt.')
            if (self.target / 'database.sqlite').is_file():
                self._open()
            else:
                self._load_bridge()
        except Exception:
            self.failure = 'Workspace ownership or canonical startup failed. Stop the prior owner. After an abrupt stop, wait at least two minutes and restart; private files remain preserved.'

    def close(self):
        self.bridge_enabled = False
        if self.bridge_server is not None:
            self.bridge_server.shutdown()
            self.bridge_server.server_close()
            self.bridge_thread.join(timeout=6)
            self.bridge_server = self.bridge_thread = None
        # Keep legacy ownership until the bounded capture/import finishes.
        if self.preparation_thread is not None and self.preparation_thread.is_alive():
            self.preparation_thread.join()
        if self.runtime is not None:
            self.runtime._stop.set()
        if self.worker is not None:
            self.worker.join(timeout=6)
        self.stack.close()

    def _open(self):
        from multisport_coach.__main__ import requests_transport, _ElevationTransport, provider_token_bound
        from multisport_coach.host_jobs import HostJobs
        from multisport_coach.host_runtime import HostRuntime
        from multisport_coach.host_secrets import PrivateSecretStore
        from multisport_coach.storage import Database
        check_tree(self.target)
        database = Database(self.target / 'database.sqlite', installation_id='ha-local')
        store = PrivateSecretStore(self.target / 'private-secrets', installation_id='ha-local')
        runtime = self.stack.enter_context(HostRuntime(database, secret_resolver=store.resolve))
        jobs = HostJobs(runtime, host_id='home-assistant', transport_factory=requests_transport,
            elevation_transport_factory=_ElevationTransport, provider_token_counter=provider_token_bound,
            evidence_token_counter=lambda value: len(value.encode('utf-8')), estimator_version='utf8_byte_upper_bound_v1',
            status_sink=source_action_notice)
        self.runtime, self.jobs, self.secrets = runtime, jobs, store
        if self.start_workers:
            self.worker = jobs.start_worker()
        self._load_bridge()

    def bridge_status(self):
        return {'ok': True, 'enabled': self.bridge_enabled, 'configured': self.bridge_enabled and self._bridge_token() is not None,
            'port': 8100, 'revision': self.bridge_config.get('revision', 0), 'allowed_origins': self.bridge_config.get('allowed_origins', []),
            'peer_networks': self.bridge_config.get('peer_networks', []), 'code': self.bridge_error or ('enabled' if self.bridge_enabled else 'disabled'),
            'message': 'Review the connector host and private network settings, then enable or rotate the token.' if self.bridge_error else None}

    def _bridge_token(self):
        if not self.bridge_enabled:
            return None
        try:
            path = checked(self.data / 'canonical-bridge.token')
            with path.open('r', encoding='ascii') as stream:
                value = stream.read(257).strip()
            return value if 32 <= len(value) <= 256 and all(33 <= ord(char) <= 126 for char in value) else None
        except Exception:
            return None

    def _bridge_adapter(self, config):
        from multisport_coach.host_transport import PrivateLANBridge
        from multisport_coach.domain import Principal
        if not isinstance(config, dict) or set(config) - {'enabled', 'allowed_origins', 'peer_networks', 'revision'} or not {'enabled', 'allowed_origins', 'peer_networks'} <= set(config) or type(config['enabled']) is not bool:
            raise ValueError('Invalid connector configuration')
        if type(config.get('revision', 0)) is not int or config.get('revision', 0) < 0:
            raise ValueError('Invalid connector revision')
        origins, networks = config['allowed_origins'], config['peer_networks']
        if not isinstance(origins, list) or not 1 <= len(origins) <= 16 or not isinstance(networks, list):
            raise ValueError('Invalid connector scope')
        for origin in origins:
            if not isinstance(origin, str) or len(origin) > 300:
                raise ValueError('Invalid connector Host')
            parsed = urlsplit(origin)
            if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment or parsed.port is None:
                raise ValueError('Invalid connector Host')
        return PrivateLANBridge(self.runtime, origins=set(origins), token_resolver=self._bridge_token,
            principal=Principal('ha-local', 'ha-private-mcp', 'ha-athlete', role='mcp'), peer_networks=networks)

    def _start_bridge(self):
        if self.bridge_server is not None:
            return
        from multisport_coach.host_transport import PrivateLANBridge, make_http_server
        host = self
        class LiveBridge(PrivateLANBridge):
            def __init__(self):
                self.authenticate = None
            def _response(self, value, status=200):
                return _json(value, status)
            def handle(self, *args, **kwargs):
                adapter = host.bridge_router
                if adapter is None:
                    return _error('unauthorized', 401)
                return adapter.handle(*args, **kwargs)
        self.bridge_server = make_http_server(LiveBridge(), host='127.0.0.1' if self.identity.development else '0.0.0.0', port=self.bridge_port)
        self.bridge_thread = threading.Thread(target=self.bridge_server.serve_forever, name='coach-private-mcp', daemon=True)
        self.bridge_thread.start()

    def _load_bridge(self):
        self.bridge_enabled = False
        self.bridge_router = None
        self.bridge_error = None
        try:
            path = checked(self.data / 'canonical-bridge.json')
            if not path.is_file():
                return
            with path.open('rb') as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError('Invalid connector configuration')
            config = json.loads(raw)
            self.bridge_config = config if isinstance(config, dict) else {}
            if config.get('enabled') is not True:
                return
            if self.runtime is None:
                raise ValueError('Canonical setup required')
            adapter = self._bridge_adapter(config)
            self.bridge_enabled = True
            if self._bridge_token() is None:
                raise ValueError('Connector token unavailable')
            self.bridge_router = adapter
            self._start_bridge()
        except Exception:
            self.bridge_enabled = False
            self.bridge_router = None
            self.bridge_error = 'connector_configuration_needs_review'
            # Optional connector failure never prevents authenticated ingress UI.

    def bridge_action(self, action, payload, principal):
        from multisport_coach.storage import StorageError
        from multisport_coach.host_config import HostConfiguration
        self.runtime.check_active()
        HostConfiguration(self.runtime.database).authorize(principal, human=True)
        with self.lock:
            revision = self.bridge_config.get('revision', 0)
            if action == 'settings':
                if set(payload) != {'allowed_origins', 'peer_networks', 'expected_revision'} or type(payload['expected_revision']) is not int:
                    raise StorageError('invalid_input')
                if payload['expected_revision'] != revision:
                    raise StorageError('stale_revision')
                # Policy saving cannot activate a disabled connector or replace a missing key.
                if not self.bridge_enabled or self.bridge_config.get('enabled') is not True or self._bridge_token() is None:
                    raise StorageError('not_ready')
                config = {'enabled': True, 'allowed_origins': payload['allowed_origins'],
                    'peer_networks': payload['peer_networks'], 'revision': revision + 1}
                adapter = self._bridge_adapter(config)
                audit = {'actor': principal.actor_id, 'action': 'settings_save_intent', 'key_preserved': True,
                    'previous_revision': revision, 'revision': revision + 1,
                    'previous_allowed_origins': self.bridge_config['allowed_origins'],
                    'previous_peer_networks': self.bridge_config['peer_networks'],
                    'allowed_origins': config['allowed_origins'], 'peer_networks': config['peer_networks']}
                # Commit the secret-free intent before publishing the policy. A failed
                # file write leaves an audited attempt and the previous live policy.
                with self.runtime.database.transaction(self.runtime.lease) as tx:
                    tx.put('host_bridge_settings_audit', 'bridge-settings-' + uuid.uuid4().hex, principal.athlete_id, audit, 0)
                self.runtime.check_active()
                atomic_json(self.data / 'canonical-bridge.json', config)
                self.bridge_config, self.bridge_router = config, adapter
                self.bridge_error = None
                return self.bridge_status()
            if action == 'revoke' and payload == {}:
                self.bridge_enabled = False
                self.bridge_router = None
                config = dict(self.bridge_config, enabled=False, revision=revision + 1)
                atomic_json(self.data / 'canonical-bridge.json', config)
                atomic_write(self.data / 'canonical-bridge.token', b'')
                self.bridge_config, self.bridge_error = config, None
                return self.bridge_status()
            if action == 'enable' and set(payload) == {'allowed_origins', 'peer_networks'}:
                config = dict(payload, enabled=True, revision=revision + 1)
            elif action == 'rotate' and payload == {} and self.bridge_config.get('allowed_origins'):
                config = dict(self.bridge_config, enabled=True, revision=revision + 1)
            else:
                raise StorageError('invalid_input')
            adapter = self._bridge_adapter(config)  # Validate before persisting.
            token = secrets.token_urlsafe(48)
            self.bridge_enabled = False  # Disable the prior credential first.
            atomic_write(self.data / 'canonical-bridge.token', token.encode('ascii'))
            atomic_json(self.data / 'canonical-bridge.json', config)
            self.bridge_config, self.bridge_router = config, adapter
            self.bridge_enabled, self.bridge_error = True, None
            try:
                self._start_bridge()
            except Exception:
                self.bridge_enabled, self.bridge_router = False, None
                self.bridge_error = 'connector_listener_unavailable'
                raise StorageError('not_ready') from None
            # Only this explicit human mutation can return the new credential.
            return dict(self.bridge_status(), token=token)

    def status(self, principal=None):
        from multisport_coach.production_migration import migration_review
        if self.failure:
            return {'stage': 'failed', 'message': self.failure}
        if self.runtime is not None:
            if self.runtime._failed.is_set():
                return {'stage': 'failed', 'message': 'The workspace stopped safely after an ownership check failed. Restart the app; saved data is preserved.'}
            with self.runtime.database.read() as tx:
                state = tx.get('migration_state', 'migration-state')
                plans = tx.list('plan', 'ha-athlete', limit=1000) if state else []
                budget = tx.get('migration_budget', 'legacy-budget-handoff')
            if state and self.runtime._offline():
                if principal is None:
                    return {'stage': 'review', 'identity': 'unknown', 'message': 'A known Home Assistant administrator must review this migration.'}
                review = migration_review(self.runtime.database, principal)
                review['receipt_hash'] = state['payload'].get('receipt_hash')
                saved_env = self.target / 'private-preservation' / 'files' / '.env'
                if checked(saved_env).is_file() and saved_env.stat().st_size <= 65536:
                    from dotenv import dotenv_values
                    from multisport_coach.host_secrets import ENV_SLOTS
                    selected = dotenv_values(saved_env, interpolate=False)
                    review['credential_import'] = {'available': True, 'allowed_names': sorted(name for name in ENV_SLOTS if selected.get(name))}
                return {'stage': 'review', 'review': review, 'plans': plans,
                    'credentials': self.secrets.status(principal),
                    'activation_recovery_available': state['payload'].get('status') == 'active' and (self.target / '.migration-pending').is_file(),
                    'receipt_hash': state['payload'].get('receipt_hash'), 'message': 'External work stays disabled until reviewed activation completes.'}
            return {'stage': 'ready', 'budget_hold': budget['payload'] if budget and self.identity.clock() < budget['payload'].get('hold_until_epoch', 0) else None}
        if self.preparation and self.preparation['state'] in {'queued', 'running', 'interrupted', 'failed'}:
            state = self.preparation['state']
            return {'stage': 'preparing' if state in {'queued', 'running'} else state, 'preparation': self.preparation, 'message': self.preparation.get('message'), 'retry_available': state in {'interrupted', 'failed'}}
        if (self.workspace / 'ai_coach_master.sqlite').exists():
            return {'stage': 'legacy', 'message': 'Confirm all old writers and schedules are stopped to preserve and prepare a separate candidate.'}
        return {'stage': 'fresh'}

    def _preparation_state(self, state, **details):
        self.preparation = dict(self.preparation or {}, state=state, **details)
        atomic_json(self.preparation_file, self.preparation)

    def _prepare(self, attempt):
        # One admitted worker owns a new fixed private path per attempt. Failed
        # and interrupted attempts are retained rather than trusted or overwritten.
        try:
            from multisport_coach.production_migration import create_preservation, import_preservation
            self._preparation_state('running', message='Preserving originals and preparing a separate offline candidate.')
            check_tree(self.workspace)
            attempt_root = private_directory(self.data / 'migration-attempts' / attempt)
            bundle, candidate = attempt_root / 'preservation', attempt_root / 'candidate'
            selected = [name for name in ('athlete.md', 'training_plan.json', 'training_plan.md', '.env') if (self.workspace / name).is_file()]
            create_preservation(self.workspace / 'ai_coach_master.sqlite', bundle, required_files=selected, source_quiesced=True)
            # import_preservation reads settings from captured .env only.
            import_preservation(bundle, candidate, athlete_id='ha-athlete', installation_id='ha-local')
            if self.target.exists():
                raise RuntimeError('Canonical destination already exists')
            os.rename(candidate, self.target)
            if os.name == 'posix':
                descriptor = os.open(self.data, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            self._open()
            self._preparation_state('completed', message='The private candidate is ready for human review.')
        except Exception:
            self._preparation_state('failed', message='Preparation failed. Originals and the private attempt remain preserved. Confirm old writers are stopped before retrying in a separate attempt.')

    def setup(self, path, payload, principal):
        from multisport_coach.storage import Database, StorageError
        from multisport_coach.production_migration import create_preservation, import_preservation, verify_preservation, activate_migration, complete_activation
        with self.lock:
            if self.failure:
                raise StorageError('not_ready')
            if path == '/api/setup/fresh' and set(payload) == {'timezone'} and self.status(principal)['stage'] == 'fresh':
                from multisport_coach.__main__ import initialize
                from argparse import Namespace
                initialize(Namespace(database=self.target / 'database.sqlite', installation_id='ha-local', athlete_id='ha-athlete', timezone=payload['timezone'], daily_limit=3, run_limit=3))
                self._open()
            elif path == '/api/setup/prepare' and payload == {'source_stopped': True} and self.status(principal)['stage'] in {'legacy', 'preparing', 'interrupted', 'failed'}:
                if self.preparation_thread is not None and self.preparation_thread.is_alive():
                    return self.status(principal)
                attempt = uuid.uuid4().hex
                self.preparation = {'attempt_id': attempt}
                self._preparation_state('queued', message='Private preservation and offline candidate preparation were admitted.')
                self.preparation_thread = threading.Thread(target=self._prepare, args=(attempt,), name='coach-migration-preparation', daemon=True)
                self.preparation_thread.start()
                return {'stage': 'preparing', 'preparation': dict(self.preparation)}
            elif path == '/api/setup/import-credentials' and self.runtime is not None and set(payload) == {'checkpoint', 'allow_names'}:
                from multisport_coach.production_migration import migration_review
                from multisport_coach.host_secrets import ENV_SLOTS
                if not isinstance(payload['allow_names'], list) or not payload['allow_names'] or len(payload['allow_names']) > len(ENV_SLOTS) or not set(payload['allow_names']) <= set(ENV_SLOTS):
                    raise StorageError('invalid_input')
                def import_keys(service):
                    review = migration_review(service.database, principal)
                    if payload['checkpoint'] != review['checkpoint']:
                        raise StorageError('stale_revision')
                    archive_env = checked(self.target / 'private-preservation' / 'files' / '.env')
                    self.secrets.import_env(principal, archive_env, allowed_names=payload['allow_names'])
                self.runtime.command(import_keys)
            elif path == '/api/setup/activate' and self.runtime is not None and {'checkpoint','decisions','old_scheduler_disabled'} <= set(payload) <= {'checkpoint','decisions','old_scheduler_disabled','mode','selected_plan_id'}:
                self.runtime.command(lambda service: activate_migration(service.database, service.lease, principal, **payload))
                self.runtime.refresh_migration()
            elif path == '/api/setup/recover' and self.runtime is not None and set(payload) == {'receipt_hash'}:
                self.runtime.command(lambda service: complete_activation(service.database, service.lease, principal, **payload))
                self.runtime.refresh_migration()
            else:
                raise StorageError('invalid_input')
        return self.status(principal)

    def handle(self, method, target, headers, body=b'', *, peer='127.0.0.1'):
        from multisport_coach.host_transport import HTTPRouter, HTTPResponse, TrustedHAIngress, _json as parse_json
        headers = {key.lower(): value for key, value in headers.items()}
        if method == 'GET' and target == '/healthz' and peer in {'127.0.0.1', INGRESS_PEER}:
            healthy = self.failure is None and (self.runtime is None or not self.runtime._failed.is_set())
            return _json({'ok': healthy, 'canonical': True}, 200 if healthy else 503)
        try:
            if len(target) > 8192 or len(headers) > 64 or sum(len(k) + len(v) for k, v in headers.items()) > 16384:
                return _error('invalid_input', 413)
            host, origin, prefix, user = self.identity.boundary(peer, headers)
            parts = urlsplit(target)
            if parts.scheme or parts.netloc or parts.fragment or '%' in parts.path:
                return _error('invalid_input', 400)
            path = parts.path
            if prefix and path.startswith(prefix + '/'):
                path = path[len(prefix):]
            target = path + ('?' + parts.query if parts.query else '')
            if path == '/coach-chat/v2':
                return _error('not_found', 404)
            session, cookie = self.identity.session(headers, prefix, user, issue=method == 'GET')
            def finish(response):
                if cookie:
                    return HTTPResponse(response.status, response.body, dict(response.headers, **{'Set-Cookie': cookie}))
                return response
            if method == 'GET' and path == '/api/setup/status' and not parts.query:
                value = self.status(session.principal if session else None)
                return finish(_json(dict(value, csrf=session.csrf_token if session else None, identity='known' if session else 'unknown')))
            stage = self.status(session.principal if session else None)['stage']
            if method == 'GET' and path in {'/', '/index.html', '/setup.html', '/setup.js', '/setup.css'} and (stage != 'ready' or session is None or path.startswith('/setup')):
                asset = path[1:] if path in {'/setup.js', '/setup.css'} else 'setup.html'
                kind = 'text/javascript' if asset.endswith('.js') else 'text/css' if asset.endswith('.css') else 'text/html'
                return finish(HTTPResponse(200, (WEB / asset).read_bytes(), {'Content-Type': kind + '; charset=utf-8', 'Cache-Control': 'no-store', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"}))
            if session is None:
                return _error('unauthorized', 401)
            if method == 'GET' and path == '/api/setup/preview':
                from multisport_coach.production_migration import migration_session_preview
                params = parse_qs(parts.query, keep_blank_values=True, max_num_fields=2)
                if self.runtime is None or set(params) != {'plan_id', 'offset'} or any(len(value) != 1 for value in params.values()):
                    return _error('invalid_input', 400)
                return _json(migration_session_preview(self.runtime.database, session.principal, plan_id=params['plan_id'][0], offset=int(params['offset'][0])))
            if path.startswith('/api/native/bridge/'):
                if stage != 'ready':
                    return _error('not_ready', 409)
                if method == 'GET' and path == '/api/native/bridge/status' and not parts.query:
                    return finish(_json(self.bridge_status()))
                if method != 'POST' or parts.query or origin is None or not hmac.compare_digest(headers.get('x-csrf-token', ''), session.csrf_token):
                    return _error('forbidden')
                if headers.get('content-type', '').split(';')[0] != 'application/json' or not 0 < len(body) <= 8192:
                    return _error('invalid_input', 400)
                payload = parse_json(body)
                if not isinstance(payload, dict):
                    return _error('invalid_input', 400)
                action = path.rsplit('/', 1)[-1]
                return _json(self.runtime.command(lambda service: self.bridge_action(action, payload, session.principal)))
            if method == 'POST' and path.startswith('/api/setup/'):
                if parts.query or origin is None or not hmac.compare_digest(headers.get('x-csrf-token', ''), session.csrf_token):
                    return _error('forbidden')
                if headers.get('content-type', '').split(';')[0] != 'application/json' or not 0 < len(body) <= 131072:
                    return _error('invalid_input', 400)
                payload = parse_json(body)
                if not isinstance(payload, dict):
                    return _error('invalid_input', 400)
                value = self.setup(path, payload, session.principal)
                return _json(value, 202 if path == '/api/setup/prepare' and value['stage'] == 'preparing' else 200)
            if stage != 'ready':
                return _error('not_ready', 409)
            class NativeAuth(TrustedHAIngress):
                def allows_peer(self, candidate):
                    return candidate == peer
                def __call__(self, candidate_headers, candidate_peer):
                    if not self.allows_peer(candidate_peer):
                        raise ValueError('Untrusted peer')
                    return session
            # Actual native peer, identity, cookie and Origin were verified above.
            # This adapter never trusts client-supplied x-coach ingress headers.
            auth = NativeAuth.__new__(NativeAuth)
            allowed_origin = origin or ('https://' if headers.get('x-forwarded-proto') == 'https' else 'http://') + host
            router = HTTPRouter(self.runtime, auth, origins={allowed_origin}, jobs=self.jobs, secret_store=self.secrets)
            return finish(router.handle(method, target, headers, body, peer=peer))
        except Exception as error:
            code = getattr(error, 'code', 'invalid_input' if isinstance(error, (ValueError, TypeError, KeyError)) else 'unavailable')
            if code not in {'forbidden', 'unauthorized', 'invalid_input', 'not_ready', 'busy', 'stale_revision'}:
                code = 'unavailable'
            return _error(code, 400 if code == 'invalid_input' else 401 if code == 'unauthorized' else 403 if code == 'forbidden' else 409)


class NativeServer(ThreadingHTTPServer):
    daemon_threads = True
    def service_actions(self):
        # Main serving thread exits through main's finally: close listeners,
        # join bounded workers, and release the prior owner before a new process.
        if self.host.runtime is not None and self.host.runtime._failed.is_set():
            raise SystemExit(2)
    def __init__(self, address, host):
        if host.identity.development and address[0] != '127.0.0.1':
            raise ValueError('Development mode requires loopback')
        self.host = host
        super().__init__(address, NativeHandler)


class NativeHandler(BaseHTTPRequestHandler):
    server_version = 'AI Multisport Coach'
    sys_version = ''
    def log_message(self, *_args):
        pass
    def setup(self):
        super().setup()
        self.connection.settimeout(REQUEST_SECONDS)
        def expire():
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.expiry = threading.Timer(REQUEST_SECONDS, expire)
        self.expiry.daemon = True
        self.expiry.start()
    def finish(self):
        self.expiry.cancel()
        super().finish()
    def send_error(self, code, message=None, explain=None):
        self.respond(_error('invalid_input', code))
    def parse_request(self):
        if len(self.raw_requestline) > 8192 + 32:
            self.send_error(414)
            return False
        original = self.rfile
        class LimitedHeaders:
            total = 0
            count = 0
            def readline(inner, size=-1):
                line = original.readline(min(size if size > 0 else 16385, 16385))
                inner.total += len(line)
                inner.count += 1
                if inner.total > 16384 or inner.count > 65:
                    raise LineTooLong('bounded header')
                return line
        self.rfile = LimitedHeaders()
        try:
            return super().parse_request()
        finally:
            self.rfile = original
    def do_GET(self):
        self.dispatch()
    def do_POST(self):
        self.dispatch()
    def respond(self, response):
        self.expiry.cancel()
        self.close_connection = True
        try:
            self.send_response(response.status)
            for key, value in response.headers.items():
                self.send_header(key, value)
            self.send_header('Content-Length', str(len(response.body)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(response.body)
        except OSError:
            pass
    def dispatch(self):
        try:
            peer = self.client_address[0]
            development = self.server.host.identity.development
            if not (peer == '127.0.0.1' if development else peer == INGRESS_PEER):
                if not (self.command == 'GET' and self.path == '/healthz' and peer == '127.0.0.1'):
                    self.respond(_error('forbidden', 403))
                    return  # Never wait for an unauthorized peer's declared body.
            names = [name.lower() for name in self.headers.keys()]
            lengths = self.headers.get_all('Content-Length', [])
            if len(names) != len(set(names)) or self.headers.get('Transfer-Encoding') or (self.command == 'POST' and len(lengths) != 1):
                raise ValueError()
            if lengths and not re.fullmatch(r'[0-9]{1,8}', lengths[0]):
                raise ValueError()
            length = int(lengths[0]) if lengths else 0
            if length > MAX_BODY or (self.command == 'GET' and length):
                raise ValueError()
            body = self.rfile.read(length) if length else b''
            if len(body) != length:
                raise ValueError()
            self.expiry.cancel()  # Admission/work is separate from the absolute parse/body deadline.
            response = self.server.host.handle(self.command, self.path, dict(self.headers), body, peer=peer)
        except Exception:
            response = _error('invalid_input', 400)
        self.respond(response)


def main(args):
    host = NativeHost(args.data_dir, development=args.dev)
    def terminate(_signal, _frame):
        # Supervisor/container stop must release the renewable writer lease.
        # Abrupt SIGKILL still retains its fence until expiry; never force it.
        raise KeyboardInterrupt
    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        with NativeServer(('127.0.0.1' if args.dev else '0.0.0.0', args.port), host) as server:
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            host.close()
        finally:
            signal.signal(signal.SIGTERM, previous)
