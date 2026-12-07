"""Normal Supervisor termination unwinds the native owner and restores signals."""
from argparse import Namespace
from pathlib import Path
import signal
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ai_running_coach'))
from app.canonical_host import main

class NativeShutdownTests(unittest.TestCase):
    def test_sigterm_closes_host_and_restores_previous_handler(self):
        previous = signal.getsignal(signal.SIGTERM)
        host = MagicMock()
        server = MagicMock()
        server.__enter__.return_value = server
        server.serve_forever.side_effect = lambda: signal.raise_signal(signal.SIGTERM)
        with patch('app.canonical_host.NativeHost', return_value=host), patch('app.canonical_host.NativeServer', return_value=server):
            main(Namespace(data_dir=Path('synthetic'), dev=True, port=0))
        host.close.assert_called_once_with()
        self.assertIs(signal.getsignal(signal.SIGTERM), previous)

    def test_handler_is_restored_even_if_cleanup_fails(self):
        previous = signal.getsignal(signal.SIGTERM)
        host = MagicMock()
        host.close.side_effect = RuntimeError('synthetic cleanup failure')
        server = MagicMock()
        server.__enter__.return_value = server
        server.serve_forever.side_effect = KeyboardInterrupt
        with patch('app.canonical_host.NativeHost', return_value=host), patch('app.canonical_host.NativeServer', return_value=server):
            with self.assertRaises(RuntimeError): main(Namespace(data_dir=Path('synthetic'), dev=True, port=0))
        self.assertIs(signal.getsignal(signal.SIGTERM), previous)
