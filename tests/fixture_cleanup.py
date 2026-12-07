"""Test-only bounded cleanup for transient Windows scanner sharing locks."""
import os
import tempfile
import time


class SharingRetryTemporaryDirectory(tempfile.TemporaryDirectory):
    """Retry only WinError 32, at most 1.55 seconds; retain all other failures."""

    def cleanup(self):
        delays = iter((0.05, 0.1, 0.2, 0.4, 0.8))
        while True:
            try:
                return super().cleanup()
            except OSError as error:
                if os.name != 'nt' or getattr(error, 'winerror', None) != 32:
                    raise
                delay = next(delays, None)
                if delay is None:
                    raise
                time.sleep(delay)
