"""The input may still be closing when the user tries to start another turn."""

import asyncio
import unittest
from unittest.mock import Mock

from .room import wait_for_microphone_close


class ShutdownTests(unittest.IsolatedAsyncioTestCase):
    async def test_wait_for_real_close_after_several_timeouts(self):
        voice = Mock()
        voice.wait_for_input_stop.side_effect = [False] * 14 + [True]
        await wait_for_microphone_close(voice, asyncio.Event())
        self.assertEqual(voice.wait_for_input_stop.call_count, 15)

    async def test_end_stays_responsive(self):
        closed = asyncio.Event()
        loop = asyncio.get_running_loop()
        voice = Mock()

        def still_closing(timeout):
            loop.call_soon_threadsafe(closed.set)
            return False

        voice.wait_for_input_stop.side_effect = still_closing
        await asyncio.wait_for(wait_for_microphone_close(voice, closed), 2)
        self.assertTrue(closed.is_set())
