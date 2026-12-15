"""Run an offline event probe with a separate, trusted Freefall source checkout."""

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

REVISION = "98e1c3279f3461b33b78219e845ab64a439cf6e6"


async def check():
    from freefall.live.agent import LiveAgent
    from freefall.live.gemini import GeminiLiveBackend
    from freefall.live.openai import OpenAIRealtimeBackend

    result = {
        "revision": REVISION,
        "mode": "offline scripted provider packets, no devices",
    }
    openai = OpenAIRealtimeBackend(api_key="offline-placeholder")
    openai._ws = SimpleNamespace(
        recv=AsyncMock(
            side_effect=[
                json.dumps({"type": "input_audio_buffer.speech_started"}),
                json.dumps(
                    {"type": "response.done", "response": {"status": "cancelled"}}
                ),
            ]
        )
    )
    gemini = GeminiLiveBackend(api_key="offline-placeholder")
    gemini.session = SimpleNamespace(
        recv_message=AsyncMock(
            side_effect=[
                {"voiceActivity": {"type": "ACTIVITY_START"}},
                {"serverContent": {"interrupted": True}},
            ]
        )
    )
    for name, backend in (("openai", openai), ("gemini", gemini)):
        session = SimpleNamespace(
            emit=AsyncMock(), stop=AsyncMock(), clock=SimpleNamespace(now=lambda: 0)
        )
        agent = LiveAgent(session, backend, None, None)
        task = asyncio.create_task(asyncio.Event().wait())
        agent.tasks.add(task)
        events = backend.events()
        rows = []
        try:
            for expected in ("activity", "interrupted"):
                event = await anext(events)
                assert event.kind == expected
                await agent._on_event(event)
                await asyncio.sleep(0)
                assert not task.done() and not session.stop.called
                call = session.emit.await_args
                assert call.args == ("live.activity",)
                assert call.kwargs.get("interrupted", False) == (
                    expected == "interrupted"
                )
                rows.append(
                    {
                        "event": event.kind,
                        "speaker_flush_flag": call.kwargs.get("interrupted", False),
                        "pending_tool_cancelled": task.cancelled(),
                        "stop_calls": session.stop.await_count,
                    }
                )
            await agent.tool_task(op="stop")
            session.stop.assert_awaited_once()
            agent.cancel_tools()
            await asyncio.sleep(0)
            assert task.cancelled()
            result[name] = {
                "events": rows,
                "explicit_stop_calls": session.stop.await_count,
                "cancel_tools_cancelled_pending": task.cancelled(),
            }
        finally:
            await events.aclose()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    root = parser.parse_args().checkout.resolve()
    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=root, text=True
    ).strip()
    if revision != REVISION or subprocess.check_output(
        ["git", "status", "--porcelain", "--", "src"], cwd=root
    ):
        parser.error("Use the specified revision with a clean source tree.")
    sys.path.insert(0, str(root / "src"))
    print(json.dumps(asyncio.run(check()), indent=2))
