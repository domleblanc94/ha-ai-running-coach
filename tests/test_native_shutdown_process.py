"""Real POSIX termination/restart checks with the verified pinned core and worker."""
from contextlib import closing, contextmanager
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest


CHILD = r"""
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from app import canonical_host
native = canonical_host.NativeHost
def host(*args, **kwargs):
    kwargs['bridge_port'] = int(sys.argv[4])
    return native(*args, **kwargs)
canonical_host.NativeHost = host
canonical_host.main(SimpleNamespace(data_dir=Path(sys.argv[2]), dev=True, port=int(sys.argv[3])))
"""


@unittest.skipUnless(os.name == 'posix', 'Real SIGTERM/SIGKILL process semantics require POSIX')
class NativeShutdownProcessTests(unittest.TestCase):
    def port(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            return listener.getsockname()[1]

    def launch(self, directory, port, bridge_port):
        app = str(Path(__file__).resolve().parents[1] / 'ai_running_coach')
        process = subprocess.Popen([sys.executable, '-B', '-u', '-c', CHILD, app, str(directory), str(port), str(bridge_port)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.processes.append(process)
        return process

    @contextmanager
    def running_processes(self):
        self.processes = []
        try:
            yield
        finally:
            for process in reversed(self.processes):
                self.stop(process)

    def stop(self, process):
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)

    def request(self, port, method, path, payload=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
        try:
            connection.request(method, path, json.dumps(payload) if payload is not None else None, headers or {})
            response = connection.getresponse()
            return response.status, json.loads(response.read()), dict(response.getheaders())
        finally:
            connection.close()

    def ready(self, process, port):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.assertIsNone(process.poll(), 'Native process exited before serving setup')
            try:
                result = self.request(port, 'GET', '/api/setup/status')
                if result[0] == 200:
                    return result
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(.05)
        self.fail('Native setup endpoint did not become available')

    def post(self, port, path, payload, headers):
        # Idle worker admission intentionally returns busy without accepting a command.
        for attempt in range(20):
            status, value, _ = self.request(port, 'POST', path, payload, headers)
            if status != 409 or value.get('error', {}).get('code') != 'busy':
                self.assertEqual(status, 200, value)
                return value
            if attempt < 19:
                time.sleep(.05)
        self.fail('Native command remained busy through the bounded startup window')

    def seed(self, process, directory, port, bridge_port):
        _, setup, response = self.ready(process, port)
        self.assertEqual(setup['stage'], 'fresh')
        headers = {'Cookie': response['Set-Cookie'].split(';')[0], 'X-CSRF-Token': setup['csrf'],
                   'Origin': 'http://127.0.0.1:' + str(port), 'Content-Type': 'application/json'}
        self.assertEqual(self.post(port, '/api/setup/fresh', {'timezone': 'UTC'}, headers)['stage'], 'ready')
        enabled = self.post(port, '/api/native/bridge/enable',
                            {'allowed_origins': ['http://127.0.0.1:' + str(bridge_port)], 'peer_networks': ['127.0.0.0/8']}, headers)
        self.assertTrue(enabled['enabled'])
        self.assertGreaterEqual(len(enabled['token']), 32)
        with socket.create_connection(('127.0.0.1', bridge_port), timeout=2):
            pass

    def lease(self, directory):
        with closing(sqlite3.connect(Path(directory) / 'canonical/database.sqlite')) as connection:
            return connection.execute('SELECT token,expires_at FROM workspace_owner WHERE singleton=1').fetchone()

    def test_sigterm_releases_lease_and_restart_restores_private_bridge(self):
        with tempfile.TemporaryDirectory() as directory, self.running_processes():
            port, bridge = self.port(), self.port()
            first = self.launch(directory, port, bridge)
            self.seed(first, directory, port, bridge)
            old_token, _ = self.lease(directory)
            first.send_signal(signal.SIGTERM)
            self.assertEqual(first.wait(timeout=10), 0)
            self.assertEqual(self.lease(directory)[1], 0)
            second = self.launch(directory, port, bridge)
            try:
                _, setup, _ = self.ready(second, port)
                self.assertEqual(setup['stage'], 'ready', setup)
                self.assertGreater(self.lease(directory)[0], old_token)
                with socket.create_connection(('127.0.0.1', bridge), timeout=2):
                    pass
                second.send_signal(signal.SIGTERM)
                self.assertEqual(second.wait(timeout=10), 0)
                self.assertEqual(self.lease(directory)[1], 0)
            finally:
                self.stop(second)

    def test_sigkill_keeps_live_fence_and_restart_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory, self.running_processes():
            port, bridge = self.port(), self.port()
            first = self.launch(directory, port, bridge)
            self.seed(first, directory, port, bridge)
            token, expires = self.lease(directory)
            first.send_signal(signal.SIGKILL)
            self.assertEqual(first.wait(timeout=10), -signal.SIGKILL)
            self.assertGreater(expires, time.time())
            second = self.launch(directory, port, bridge)
            try:
                _, setup, _ = self.ready(second, port)
                self.assertEqual(setup['stage'], 'failed', setup)
                self.assertEqual(self.lease(directory), (token, expires))
                with self.assertRaises(OSError):
                    socket.create_connection(('127.0.0.1', bridge), timeout=1)
            finally:
                self.stop(second)
