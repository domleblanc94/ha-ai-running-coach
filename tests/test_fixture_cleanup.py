"""The fixture retries sharing violations only and never hides cleanup failures."""
import unittest
from unittest.mock import patch
from fixture_cleanup import SharingRetryTemporaryDirectory


class FixtureCleanupTests(unittest.TestCase):
    def error(self, code):
        error = PermissionError('synthetic sharing error')
        error.winerror = code
        return error

    def run_cleanup(self, outcomes, windows=True):
        # No actual directory is created: exercise only the cleanup override.
        directory = object.__new__(SharingRetryTemporaryDirectory)
        with patch('fixture_cleanup.os.name', 'nt' if windows else 'posix'), \
             patch('tempfile.TemporaryDirectory.cleanup', side_effect=outcomes) as cleanup, \
             patch('fixture_cleanup.time.sleep') as sleep:
            directory.cleanup()
            return cleanup.call_count, [call.args[0] for call in sleep.call_args_list]

    def test_transient_windows_sharing_violation_retries(self):
        self.assertEqual(self.run_cleanup([self.error(32), self.error(32), None]), (3, [0.05, 0.1]))

    def test_persistent_windows_sharing_violation_fails_after_bound(self):
        error = self.error(32)
        with patch('fixture_cleanup.os.name', 'nt'), \
             patch('tempfile.TemporaryDirectory.cleanup', side_effect=error) as cleanup, \
             patch('fixture_cleanup.time.sleep') as sleep:
            with self.assertRaises(PermissionError) as caught:
                object.__new__(SharingRetryTemporaryDirectory).cleanup()
            self.assertIs(caught.exception, error)
            self.assertEqual(cleanup.call_count, 6)
            self.assertEqual(sleep.call_count, 5)
            self.assertAlmostEqual(sum(call.args[0] for call in sleep.call_args_list), 1.55)

    def test_other_errors_and_non_windows_fail_immediately(self):
        for code, windows in ((5, True), (32, False)):
            with self.subTest(code=code, windows=windows):
                error = self.error(code)
                with patch('fixture_cleanup.os.name', 'nt' if windows else 'posix'), \
                     patch('tempfile.TemporaryDirectory.cleanup', side_effect=error) as cleanup, \
                     patch('fixture_cleanup.time.sleep') as sleep:
                    with self.assertRaises(PermissionError) as caught:
                        object.__new__(SharingRetryTemporaryDirectory).cleanup()
                    self.assertIs(caught.exception, error)
                    self.assertEqual(cleanup.call_count, 1)
                    sleep.assert_not_called()
