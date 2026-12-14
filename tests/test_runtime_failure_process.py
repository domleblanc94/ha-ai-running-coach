"""Real process failure exits after closing listeners and releasing its fence."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

CHILD = r"""
import sys, threading, sqlite3
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from app import canonical_host
from multisport_coach.storage import Database, StorageError
from multisport_coach.host_runtime import initialize_workspace
root = Path(sys.argv[3]); (root / 'canonical').mkdir()
initialize_workspace(Database(root / 'canonical/database.sqlite', 'ha-local'))
native = canonical_host.NativeHost
def host(*args, **kwargs):
    value = native(*args, **kwargs, verify_core=False, bridge_port=0)
    assert value.runtime is not None
    def expire():
        with sqlite3.connect(value.runtime.database.path) as connection:
            connection.execute('UPDATE workspace_owner SET expires_at=0')
        try:
            value.runtime.check_active()
        except StorageError:
            pass
    threading.Timer(.2, expire).start()
    return value
canonical_host.NativeHost = host
canonical_host.main(SimpleNamespace(data_dir=root, dev=True, port=0))
"""

class RuntimeFailureProcessTests(unittest.TestCase):
    def test_failure_exits_nonzero_releases_writer_and_allows_fresh_owner(self):
        app = Path(__file__).resolve().parents[1] / 'ai_running_coach'
        core = Path(os.environ['COACH_TEST_CORE_DIR']) if os.environ.get('COACH_TEST_CORE_DIR') else app / 'core'
        sys.path.insert(0, str(core))
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, '-B', '-c', CHILD, str(app), str(core), directory], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn('lease_check_storage_busy (expired)', result.stderr)
            path = Path(directory) / 'canonical/database.sqlite'
            with closing(sqlite3.connect(path)) as conn:
                old_token, expires = conn.execute('SELECT token,expires_at FROM workspace_owner').fetchone()
            self.assertEqual(expires, 0)
            from multisport_coach.storage import Database
            from multisport_coach.host_runtime import HostRuntime
            with HostRuntime(Database(path, 'ha-local')) as runtime:
                self.assertGreater(runtime.lease.token, old_token)
