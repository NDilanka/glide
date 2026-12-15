"""Check the host's last chance to reject an in-flight controller click."""

import io
import threading
import time
import unittest
from unittest.mock import Mock, patch

import run


class DeliveryTest(unittest.TestCase):
    def test_stop_during_recapture(self):
        process = Mock(stdin=io.BytesIO())
        window = Mock()
        stop = threading.Event()

        def capture():
            stop.set()
            return b"rgb"

        window.pixels.side_effect = capture
        with patch.object(
            run,
            "read",
            side_effect=[
                {"op": "recapture"},
                {"op": "click", "x": 10, "y": 10},
                {"op": "result", "outcome": "stopped"},
            ],
        ):
            run.run_glide(
                process,
                None,
                "Files",
                "paced",
                True,
                time.monotonic() + 10,
                window,
                stop=stop,
            )
        window.click.assert_not_called()
        self.assertTrue(process.stdin.getvalue().endswith(b"rgb\x02"))
        self.assertTrue(stop.is_set())
