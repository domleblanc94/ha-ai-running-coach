"""Native smoke retries only explicit rejection-before-work, preserving bytes."""
import ast
import importlib.util
import io
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

spec = importlib.util.spec_from_file_location('smoke_container', Path(__file__).resolve().parents[1] / 'scripts' / 'smoke_container.py')
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)

class Response:
    status = 200
    headers = {}
    def __enter__(self): return self
    def __exit__(self, *_args): pass
    def read(self): return b'{"ok":true}'

class SmokeAdmissionTests(unittest.TestCase):
    def helpers(self):
        for source, name, arguments in ((smoke.TRUSTED, 'request', ('POST', '/api/feedback', {'request_id': 'same'})),
                                        (smoke.BRIDGE, 'call', ('upsert', {'request_id': 'same'}, 'command'))):
            node = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == name)
            scope = {'base': 'http://127.0.0.1:8765', 'headers': {}, 'json': json, 'time': time, 'urllib': urllib}
            exec(compile(ast.Module(body=[node], type_ignores=[]), 'native-smoke-helper', 'exec'), scope)
            yield scope[name], arguments

    def error(self, status=409, code='busy'):
        return urllib.error.HTTPError('http://127.0.0.1:8765', status, 'Synthetic rejection', {},
            io.BytesIO(json.dumps({'ok': False, 'error': {'code': code}}).encode()))

    def test_transient_busy_reuses_exact_request_and_body(self):
        for helper, args in self.helpers():
            with patch('urllib.request.urlopen', side_effect=[self.error(), Response()]) as send, patch('time.sleep') as sleep:
                helper(*args)
                self.assertEqual(send.call_count, 2)
                self.assertIs(send.call_args_list[0].args[0], send.call_args_list[1].args[0])
                self.assertEqual(send.call_args_list[0].args[0].data, send.call_args_list[1].args[0].data)
                sleep.assert_called_once_with(.1)

    def test_persistent_busy_fails_after_ten_attempts(self):
        for helper, args in self.helpers():
            with patch('urllib.request.urlopen', side_effect=[self.error() for _ in range(10)]) as send, patch('time.sleep') as sleep:
                with self.assertRaises(urllib.error.HTTPError): helper(*args)
                self.assertEqual(send.call_count, 10)
                self.assertEqual(sleep.call_count, 9)

    def test_other_conflicts_auth_and_uncertain_timeouts_never_retry(self):
        for helper, args in self.helpers():
            for error in (self.error(code='stale_revision'), self.error(401, 'unauthorized'), TimeoutError('synthetic uncertain outcome')):
                with patch('urllib.request.urlopen', side_effect=error) as send, patch('time.sleep') as sleep:
                    with self.assertRaises(type(error)): helper(*args)
                    send.assert_called_once()
                    sleep.assert_not_called()
